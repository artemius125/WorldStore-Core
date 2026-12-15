"""Only explicit server-side credentials confer privileges."""
import hashlib
import hmac
import json
import os
import re
import secrets
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

from ws.core import Actor
from ws.db import connect

router = APIRouter()
RESERVED = ("legacy", "journal", "*")


def _secret(variable, filename):
    path = Path(os.getenv(variable) or Path(os.getenv("WS_PRIVATE_DIR", "/private")) / filename)
    try:
        return path.read_bytes().strip()
    except FileNotFoundError:
        return b""


def _valid_namespaces(read, write):
    return (bool(read) and not {"*", "journal"}.intersection(read)
            and "legacy" not in write and set(write).issubset(read))


def _identity(uid, name, read, write, ids=None, *, owner=False, scope=None, digest=None):
    actor = Actor(uid, tuple(read), tuple(write), None if ids is None else tuple(ids))
    return dict(id=uid, name=name, role="writer" if write else "reader", owner=owner,
                actor=actor, read=actor.read, write=actor.write, ids=actor.ids,
                scope=scope, digest=digest)


def _legacy(digest):
    raw = _secret("WS_CLIENTS_FILE", "clients.json")
    account = json.loads(raw or b"{}").get(digest)
    if not isinstance(account, dict) or account.get("role") not in ("reader", "writer"):
        return None
    scope = account.get("scope")
    if "scope" in account:
        if (not isinstance(scope, dict) or set(scope) != {"actions", "objects", "properties"}
                or any(not isinstance(v, list) or not all(isinstance(s, str) and s for s in v)
                       for v in scope.values())
                or set(scope["actions"]) - {"search","read","history","changes","files","commit"}):
            raise HTTPException(403, "invalid_scope")
    return _identity("legacy-" + digest[:32], account["name"], ("legacy",),
                     ("legacy",) if account["role"] == "writer" else (),
                     scope=scope, digest=digest)


def _authenticate(header, legacy):
    match = re.fullmatch(r"(?i:Bearer) ([!-~]{32,512})", header)
    if match:
        token = match[1].encode("ascii")
        digest = hashlib.sha256(token).hexdigest()
        if hmac.compare_digest(token, _secret("WS_OWNER_TOKEN_FILE", "owner.token")):
            return _identity("owner", "owner", ("*",), ("*",), owner=True, digest=digest)
        if legacy:
            if re.fullmatch(rb"[0-9a-fA-F]{64}", token):
                user = _legacy(digest)
                if user:
                    return user
        else:
            with connect() as conn:
                row = conn.execute("""
                    SELECT name,read_ns,write_ns,ids FROM ws_tokens
                    WHERE digest=%s AND revoked_at IS NULL
                    AND (expires_at IS NULL OR expires_at>now())
                """, (digest,)).fetchone()
            if row and _valid_namespaces(row["read_ns"], row["write_ns"]):
                return _identity("token-" + digest[:32], row["name"], row["read_ns"],
                                 row["write_ns"], row["ids"], digest=digest)
    raise HTTPException(401, "unauthorized", headers={"WWW-Authenticate": "Bearer"})


async def principal(request: Request) -> dict:
    return await run_in_threadpool(_authenticate, request.headers.get("authorization", ""), False)


async def legacy_principal(request: Request) -> dict:
    return await run_in_threadpool(_authenticate, request.headers.get("authorization", ""), True)


def require_owner(user=Depends(principal)):
    if not user["owner"]:
        raise HTTPException(403, "owner_required")
    return user


class Grant(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=128)
    read: list[str] = Field(min_length=1, max_length=1000)
    write: list[str] = Field(default_factory=list, max_length=1000)
    ids: list[str] | None = Field(default=None, min_length=1, max_length=1000)
    expires_at: AwareDatetime | None = None


@router.get("/v3/me")
def me(user=Depends(principal)):
    return {k: user[k] for k in ("id","name","role","owner","read","write","ids")}


@router.post("/v3/tokens", status_code=201)
def issue(grant: Grant, user=Depends(require_owner)):
    if (not _valid_namespaces(grant.read, grant.write)
            or any(not s.strip() or "\x00" in s or len(s.encode()) > size
                   for values, size in [(grant.read,256), (grant.ids or [],512), ([grant.name],256)]
                   for s in values)):
        raise HTTPException(422, "invalid_grant")
    token = secrets.token_hex(32)
    digest = hashlib.sha256(token.encode()).hexdigest()
    with connect() as conn:
        conn.execute("""INSERT INTO ws_tokens(digest,name,read_ns,write_ns,ids,expires_at)
                        VALUES (%s,%s,%s,%s,%s,%s)""",
                     (digest, grant.name, grant.read, grant.write, grant.ids, grant.expires_at))
    return {"token": token, "digest": digest}


@router.get("/v3/tokens")
def tokens(user=Depends(require_owner)):
    with connect() as conn:
        return conn.execute("""SELECT digest,name,read_ns AS read,write_ns AS write,ids,
                              created_at,expires_at,revoked_at FROM ws_tokens
                              ORDER BY created_at DESC""").fetchall()


@router.delete("/v3/tokens/{digest}", status_code=204)
def revoke(digest: str, user=Depends(require_owner)):
    with connect() as conn:
        if not conn.execute("""UPDATE ws_tokens SET revoked_at=coalesce(revoked_at,now())
                            WHERE digest=%s""", (digest,)).rowcount:
            raise HTTPException(404, "unknown_token")

