"""Same-origin UI. All data routes use the regular principal and RLS."""
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from .auth import principal
from .db import transaction

router = APIRouter()
STATIC = Path(__file__).parent / "static"
HEADERS = {
    "Cache-Control": "no-store",
    "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
}


@router.get("/", include_in_schema=False)
def index():
    return FileResponse(STATIC / "index.html", headers=HEADERS)


@router.get("/ui/{name}", include_in_schema=False)
def asset(name: str):
    if name == "secrets.js":
        path = STATIC.parents[1] / "client/vault/secrets.js"
    elif name in {"app.js", "app.css"}:
        path = STATIC / name
    else:
        raise HTTPException(404)
    if not path.is_file():
        raise HTTPException(404)
    return FileResponse(path, headers=HEADERS, media_type="text/css" if name.endswith(".css") else "text/javascript")


class Feed(BaseModel):
    namespace: str | None = None
    kind: str | None = None
    related: str | None = None
    offset: int = Field(default=0, ge=0)


@router.post("/v3/ui/feed")
def feed(query: Feed, user=Depends(principal)):
    clauses = ["NOT deleted", "namespace <> 'journal'"]
    args = []
    for key in ("namespace", "kind"):
        value = getattr(query, key)
        if value:
            clauses.append(key + " = %s")
            args.append(value)
    if query.related:
        clauses.append("(source_id = %s OR target_id = %s)")
        args.extend([query.related, query.related])
    with transaction(user) as conn:
        rows = conn.execute(
            "SELECT id, namespace, kind, title, "
            "left(CASE WHEN namespace='legacy' THEN coalesce(nullif(body,''), "
            "data->>'text', CASE WHEN jsonb_typeof(data->'value')='object' "
            "THEN data->'value'->>'text' ELSE data->>'value' END) "
            "ELSE body END, 180) AS body, "
            "CASE WHEN namespace='legacy' THEN data->>'recorded' END AS recorded, version, "
            "seq, source_id, target_id FROM ws_records WHERE "
            + " AND ".join(clauses)
            + " ORDER BY seq DESC, id LIMIT 40 OFFSET %s",
            [*args, query.offset],
        ).fetchall()
    return {"items": rows}
