"""Indexed lexical search and optional version-specific external embeddings."""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from ws import core
from ws.auth import principal
from ws.db import transaction

router = APIRouter()
Label = Annotated[str, Field(min_length=1, max_length=256, pattern=r"\S")]
Vector = Annotated[list[float], Field(min_length=1, max_length=16000)]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)

    @field_validator("model", "namespace", "kind", "q", check_fields=False)
    @classmethod
    def validate_text(cls, value):
        if value is not None and "\x00" in value:
            raise ValueError("invalid text")
        return value

    @field_validator("vector", check_fields=False)
    @classmethod
    def validate_vector(cls, v):
        # pgvector stores float32, including the products used in cosine distance.
        if v is not None and not 1e-18 <= max(map(abs, v), default=0) <= 1e16:
            raise ValueError("invalid vector magnitude")
        return v


class Embedding(Input):
    id: str = Field(min_length=1, max_length=512)
    version: int = Field(ge=1, le=2**63 - 1)
    model: Label
    vector: Vector


class Search(Input):
    q: str | None = Field(default=None, max_length=512)
    namespace: Label | None = None
    kind: Label | None = None
    mode: Literal["fts", "trigram", "vector", "hybrid"] = "hybrid"
    model: Label | None = None
    vector: Vector | None = None
    limit: int = Field(default=100, ge=1, le=1000)
    offset: int = Field(default=0, ge=0, le=10_000_000)

    @model_validator(mode="after")
    def check_mode(self):
        lexical = bool(self.q and self.q.strip())
        semantic = self.vector is not None
        if semantic != bool(self.model) or not (lexical or semantic):
            raise ValueError("supply q or both model and vector")
        if (self.mode == "vector" and lexical) or (
            self.mode in ("fts", "trigram") and semantic
        ):
            raise ValueError("incompatible search mode")
        return self


def _check_extension(conn):
    if not conn.execute(
        "SELECT to_regclass('ws_embeddings') IS NOT NULL AS ok"
    ).fetchone()["ok"]:
        raise HTTPException(501, "vector extension unavailable")


@router.put("/v3/search/vectors")
def store_embedding(item: Embedding, user: Annotated[dict, Depends(principal)]):
    with transaction(user) as conn:
        record = core.read(conn, user["actor"], item.id)
        if not record or record["deleted"]:
            raise HTTPException(404, "record unavailable")
        ns = record["namespace"]
        if (
            ns in ("journal", "legacy")
            or not conn.execute(
                "SELECT ws_can_write(%s) AND ws_can_id(%s) AS ok", (ns, item.id)
            ).fetchone()["ok"]
        ):
            raise HTTPException(403, "write denied")
        if item.version != record["version"]:
            raise HTTPException(409, "version changed")
        _check_extension(conn)
        conn.execute(
            """
            INSERT INTO ws_embeddings(id,version,model,embedding) VALUES (%s,%s,%s,%s::vector)
            ON CONFLICT(id,version,model) DO UPDATE SET embedding=excluded.embedding
        """,
            (item.id, item.version, item.model, str(item.vector)),
        )
    return {"id": item.id, "version": item.version, "model": item.model}


def search(conn, req: Search):
    params = req.model_dump()
    where = [
        "NOT v.deleted",
        "ws_can_read(v.namespace)",
        "ws_can_id(v.id)",
        "ws_can_reference(v.source_id)",
        "ws_can_reference(v.target_id)",
    ]
    if req.namespace:
        where.append("v.namespace=%(namespace)s")
    if req.kind:
        where.append("v.kind=%(kind)s")
    matches, scores = [], []
    join = ""
    doc = "ws_search_text(v.title,v.body,v.data)"
    if req.q and req.q.strip():
        if req.mode != "trigram":
            for lang in ("russian", "english"):
                tsv = f"to_tsvector('{lang}'::regconfig,{doc})"
                query = (
                    f"websearch_to_tsquery('{lang}'::regconfig,ws_search_fold(%(q)s))"
                )
                matches.append(f"{tsv} @@ {query}")
                scores.append(f"ts_rank_cd({tsv},{query},32)")
        if req.mode != "fts":
            matches.append(f"ws_search_fold(%(q)s) <%% {doc}")
            scores.append(f"word_similarity(ws_search_fold(%(q)s),{doc})")
    if req.vector is not None:
        _check_extension(conn)
        params.update(vector=str(req.vector), dims=len(req.vector))
        join = """LEFT JOIN ws_embeddings e ON e.id=v.id AND e.version=v.version
                  AND e.model=%(model)s AND vector_dims(e.embedding)=%(dims)s"""
        matches.append("e.id IS NOT NULL")
        scores.append("1 - (e.embedding <=> %(vector)s::vector)")
    return conn.execute(
        f"""
        SELECT v.id,v.version,v.namespace,v.kind,v.title,greatest({",".join(scores)}) AS score
        FROM ws_records v {join}
        WHERE {" AND ".join(where)} AND ({" OR ".join(matches)})
        ORDER BY score DESC, v.id LIMIT %(limit)s OFFSET %(offset)s
    """,
        params,
    ).fetchall()


@router.post("/v3/search")
def search_records(req: Search, user: Annotated[dict, Depends(principal)]):
    with transaction(user) as conn:
        return {"items": search(conn, req)}
