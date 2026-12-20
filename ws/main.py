"""WorldStore HTTP entrypoint."""
import os
from time import monotonic
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

from ws import auth, core, db, files, journal, legacy, search, tables, timeline, ui, vault
from ws.auth import principal
from ws import admin, monitor


@asynccontextmanager
async def lifespan(app):
    if os.getenv("WS_INIT_SQL", "1") == "1":
        await run_in_threadpool(db.init_sql)
    await run_in_threadpool(db.check_runtime)
    await run_in_threadpool(monitor.record, "start")
    yield


app = FastAPI(title="WorldStore", version="3", lifespan=lifespan,
              docs_url=None, redoc_url=None, openapi_url=None)


@app.middleware("http")
async def privacy(request: Request, call_next):
    begin = monotonic()
    code = 500
    try:
        response = await call_next(request)
        code = response.status_code
    finally:
        path = request.scope["path"]
        if path.startswith(("/v1/", "/v3/", "/private/")) and not path.startswith("/v3/admin/"):
            admin.observe((monotonic() - begin) * 1000, code)
        duration = (monotonic() - begin) * 1000
        kind = None
        if code >= 500:
            kind = "health" if path == "/health" else "failure"
        elif code in (401, 403):
            kind = "denied"
        elif code == 409:
            kind = "conflict"
        elif path == "/v3/tokens" and code == 201:
            kind = "issued"
        elif path.startswith("/v3/tokens/") and code == 204:
            kind = "revoked"
        elif path == "/v3/admin/session" and code == 204:
            kind = "login" if request.method == "POST" else "logout"
        elif path == "/v3/admin/storage" and code == 200:
            kind = "inventory"
        elif duration >= 1000:
            kind = "slow"
        if kind:
            route = getattr(request.scope.get("route"), "path", "")
            component = route.split("/")[2] if route.startswith("/v3/") else (
                "legacy" if route.startswith("/v1/") else "journal" if route.startswith("/private/") else "api")
            await run_in_threadpool(monitor.record, kind, code, duration,
                                    component if component in monitor.COMPONENTS else "api")
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


@app.exception_handler(core.CoreError)
async def core_error(request, exc):
    return JSONResponse({"code": exc.code}, status_code=exc.status)


@app.exception_handler(RequestValidationError)
async def invalid(request, exc):
    return JSONResponse({"code": "invalid_request"}, status_code=422)


@app.get("/health")
def health():
    db.check_runtime()
    return {"ok": True}


class Batch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ops: list[dict] = Field(min_length=1, max_length=1000)
    key: str | None = None


@app.post("/v3/commit")
def commit(batch: Batch, user=Depends(principal)):
    if any(op.get("namespace") in auth.RESERVED or "sha256" in op for op in batch.ops):
        raise HTTPException(403, "reserved_write")
    for op in batch.ops:
        op.setdefault("expected", 0)
    removed = []
    with db.transaction(user) as conn:
        tables.validate_commit(conn, user["actor"], batch.ops)
        result = core.commit(conn, user["actor"], batch.ops, key=batch.key,
                             removed_blobs=removed)
    files.remove_unreferenced(removed)
    return result


@app.get("/v3/records/{id:path}")
def read(id: str, at: int | None = None, user=Depends(principal)):
    with db.transaction(user) as conn:
        item = core.read(conn, user["actor"], id, at=at)
        if item is None:
            raise HTTPException(404, "not_found")
        return item


@app.get("/v3/history/{id:path}")
def history(id: str, after: int = 0, limit: int = 100, user=Depends(principal)):
    with db.transaction(user) as conn:
        return {"items": core.history(conn, user["actor"], id, after=after, limit=limit)}


@app.get("/v3/sync")
def sync(after: int = 0, limit: int = 100, namespace: str | None = None,
         at: int | None = None, user=Depends(principal)):
    with db.transaction(user) as conn:
        return core.sync(conn, user["actor"], after=after, limit=limit, namespace=namespace, at=at)


@app.get("/v3/snapshot")
def snapshot(user=Depends(principal)):
    with db.transaction(user) as conn:
        return {"seq": core.snapshot(conn, user["actor"])}


@app.get("/v3/records")
def records(namespace: str | None = None, kind: str | None = None, at: int | None = None,
            limit: int = 100, after: str = "", user=Depends(principal)):
    with db.transaction(user) as conn:
        return {"items": core.search(conn, user["actor"], namespace=namespace,
                                     kind=kind, at=at, limit=limit, after=after)}


for module in (auth, files, legacy, journal, tables, search, timeline, ui, vault, admin):
    app.include_router(module.router)

