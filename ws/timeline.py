"""Read-only time filters over core snapshots, in the caller's RLS transaction."""
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator, model_validator

from ws import core
from ws.auth import principal
from ws.db import transaction

router = APIRouter()


class TimelineQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")

    at: int | None = Field(None, ge=0, le=2**63 - 1)
    known_at: AwareDatetime | None = None
    event_from: AwareDatetime | None = None
    event_until: AwareDatetime | None = None
    valid_at: AwareDatetime | None = None
    source_id: str | None = None
    target_id: str | None = None
    namespace: str | None = None
    kind: str | None = None
    after: str = ""
    limit: int = Field(100, ge=1, le=1000)

    @field_validator("known_at", "event_from", "event_until", "valid_at", mode="before")
    @classmethod
    def iso_only(cls, value):
        # AwareDatetime alone also accepts Unix timestamps.
        if isinstance(value, str) and value[4:5] != "-":
            raise ValueError("expected ISO date and time with timezone")
        return value

    @field_validator("namespace", "kind", "source_id", "target_id", "after")
    @classmethod
    def valid_name(cls, value, info):
        if value is None or (info.field_name == "after" and value == ""):
            return value
        size = 256 if info.field_name in ("namespace", "kind") else 512
        if not value.strip() or "\0" in value or len(value.encode()) > size:
            raise ValueError("invalid name or cursor")
        return value

    @model_validator(mode="after")
    def check_range(self):
        if self.at is not None and self.known_at is not None:
            raise ValueError("at and known_at are mutually exclusive")
        if self.event_from and self.event_until and self.event_from > self.event_until:
            raise ValueError("reversed event interval")
        return self


@router.get("/v3/timeline")
def timeline(q: Annotated[TimelineQuery, Query()], user=Depends(principal)):
    with transaction(user) as conn:
        if q.known_at is None:
            cutoff = core._cutoff(conn, q.at)
        else:
            # ws_commit_visible requires at least one RLS-visible revision.
            cutoff = conn.execute(
                "SELECT coalesce(max(seq), 0) AS seq FROM ws_commits WHERE created_at <= %s",
                (q.known_at,),
            ).fetchone()["seq"]

        # Resolve against the private version index, even if RLS hides the head.
        clauses = ["v.seq=ws_head_at(v.id,v.namespace,%s)", "NOT v.deleted", "v.id>%s"]
        params = [cutoff, q.after]
        for expression, value in (
            ("v.namespace=%s", q.namespace),
            ("v.kind=%s", q.kind),
            ("v.source_id=%s", q.source_id),
            ("v.target_id=%s", q.target_id),
            ("v.event_at >= %s", q.event_from),
            ("v.event_at < %s", q.event_until),
            ("(v.valid_from IS NULL OR v.valid_from <= %s)", q.valid_at),
            ("(v.valid_to IS NULL OR v.valid_to > %s)", q.valid_at),
        ):
            if value is not None:
                clauses.append(expression)
                params.append(value)
        rows = core._rows(conn, "AND " + " AND ".join(clauses) + " ORDER BY v.id LIMIT %s",
                          params + [q.limit + 1])
        return {"snapshot": cutoff, "items": rows[:q.limit],
                "next": rows[q.limit - 1]["id"] if len(rows) > q.limit else None}
