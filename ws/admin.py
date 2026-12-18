"""On-demand, owner-only diagnostics. Never return records or filesystem paths."""
from collections import deque
import hashlib
import secrets
from pathlib import Path
import re
from . import monitor
import stat
from threading import Lock
from time import monotonic, process_time
import time

import psycopg
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from starlette.concurrency import run_in_threadpool

from . import auth, core, db, files
from .auth import require_owner

router = APIRouter(prefix="/v3/admin")
started = monotonic()
samples = deque(maxlen=200)
sample_lock = Lock()
metric_history = deque(maxlen=720)
metric_lock = Lock()
metric_last = None
METRIC_SECONDS = 5
records_cache = {"at": 0.0, "value": None, "truncated": False}
records_lock = Lock()
RECORDS_TTL = 30
scan_lock = Lock()
LIMIT = 20000
COOKIE = "__Secure-ws-panel"
COOKIE_PATH = "/v3/admin/"
SESSION_SECONDS = 12 * 3600
sessions = {}
session_lock = Lock()


def _browser(request: Request):
    return (request.url.scheme == "https"
            and request.headers.get("x-worldstore") == "admin"
            and request.headers.get("sec-fetch-site", "same-origin") == "same-origin")


def _drop(request):
    with session_lock:
        sessions.pop(request.cookies.get(COOKIE), None)


@router.post("/session", status_code=204)
def login(request: Request, response: Response, user=Depends(require_owner)):
    if not _browser(request):
        raise HTTPException(403, "https_required")
    token = secrets.token_urlsafe(32)
    _drop(request)
    with session_lock:
        if len(sessions) >= 64:
            sessions.pop(next(iter(sessions)))
        sessions[token] = (monotonic() + SESSION_SECONDS, user["digest"])
    response.set_cookie(COOKIE, token, max_age=SESSION_SECONDS, path=COOKIE_PATH,
                        secure=True, httponly=True, samesite="strict")


@router.delete("/session", status_code=204)
def logout(request: Request, response: Response):
    if not _browser(request):
        raise HTTPException(403, "https_required")
    _drop(request)
    response.delete_cookie(COOKIE, path=COOKIE_PATH, secure=True, httponly=True, samesite="strict")


def _session_valid(request):
    if not _browser(request):
        return False
    with session_lock:
        entry = sessions.get(request.cookies.get(COOKIE))
    if not entry:
        return False
    expires, digest = entry
    key = auth._secret("WS_OWNER_TOKEN_FILE", "owner.token")
    if expires <= monotonic() or not key or not secrets.compare_digest(hashlib.sha256(key).hexdigest(), digest):
        _drop(request)
        return False
    return True


@router.get("/session")
def session_status(request: Request):
    return {"active": _session_valid(request)}


async def diagnostics(request: Request):
    if "authorization" in request.headers:
        return require_owner(await auth.principal(request))
    if not await run_in_threadpool(_session_valid, request):
        raise HTTPException(401, "unauthorized")
    return {"actor": core.Actor("dashboard", ("*",), ())}


def observe(duration, status_code):
    with sample_lock:
        samples.append((duration, status_code >= 500))


def recent():
    with sample_lock:
        rows = list(samples)
    durations = sorted(round(ms) for ms, _ in rows)
    return dict(requests=len(rows), errors=sum(error for _, error in rows),
                p95_ms=durations[(95 * len(rows) - 1) // 100] if rows else None)


def rss():
    try:
        for line in Path("/proc/self/status").read_text().splitlines():
            if line.startswith("VmRSS:"):
                return int(line.split()[1]) * 1024
    except (OSError, ValueError, IndexError):
        pass
    return None


def host():
    try:
        mem = {key: int(value.split()[0]) * 1024
               for key, value in (line.split(":", 1) for line in Path("/proc/meminfo").read_text().splitlines())
               if key in ("MemTotal", "MemAvailable", "SwapTotal", "SwapFree")}
        with Path("/proc/stat").open() as stream:
            ticks = list(map(int, stream.readline().split()[1:9]))
        return dict(total=mem["MemTotal"], available=mem["MemAvailable"],
                    swap=mem["SwapTotal"] - mem["SwapFree"], ticks=sum(ticks),
                    idle=ticks[3] + ticks[4])
    except (OSError, ValueError, IndexError, KeyError):
        return None


def _numeric(value):
    return value if type(value) in (int, float) else None


def record_metrics(data):
    """Keep a short in-memory trend for the open dashboard; never returns secrets."""
    global metric_last
    now = time.time()
    product = data.get("product") or {}
    sample = {
        "timestamp": int(now),
        "cpu": _numeric(product.get("cpu")),
        "host_cpu": _numeric(product.get("host_cpu")),
        "ram": _numeric(product.get("ram")),
        "api_ram": _numeric(product.get("api_ram")),
        "db_ram": _numeric(product.get("db_ram")),
        "pg_disk": _numeric(product.get("pg_disk")),
        "data_disk": _numeric(product.get("data_disk")),
        "disk_used": _numeric(data.get("disk_used")),
        "disk_free": _numeric(data.get("disk_free")),
        "disk_total": _numeric(data.get("disk_total")),
        "db_ms": _numeric(data.get("db_ms")),
        "p95_ms": _numeric(data.get("p95_ms")),
        "errors": _numeric(data.get("errors")),
        "requests": _numeric(data.get("requests")),
    }
    with metric_lock:
        if metric_last is None or now - metric_last >= METRIC_SECONDS:
            metric_history.append(sample)
            metric_last = now
        return list(metric_history)


def records_summary(user):
    """Cached namespace/kind counts; only aggregate numbers leave this function."""
    now = monotonic()
    with records_lock:
        if records_cache["value"] is not None and now - records_cache["at"] < RECORDS_TTL:
            return records_cache["value"], records_cache["truncated"]
        try:
            with db.transaction(user) as conn:
                conn.execute("SET LOCAL statement_timeout = '2s'")
                rows = conn.execute("""
                    SELECT namespace, kind, count(*) AS count FROM ws_records
                    WHERE NOT deleted GROUP BY namespace, kind
                    ORDER BY namespace, kind LIMIT 201
                """).fetchall()
            truncated = len(rows) > 200
            value = [dict(namespace=item["namespace"], kind=item["kind"], count=int(item["count"]))
                     for item in rows[:200]]
            records_cache.update(at=now, value=value, truncated=truncated)
            return value, truncated
        except psycopg.Error:
            if records_cache["value"] is not None:
                return records_cache["value"], records_cache["truncated"]
            return None, False


@router.get("/summary")
def summary(request: Request):
    if not (_browser(request) and request.client and monitor.allowed(request.client.host)):
        return {"enabled": False}
    memory = host()
    if memory:
        memory = {k: memory[k] for k in ("total", "available", "swap")}
    return dict(enabled=True, host=memory, product=monitor.product(), **monitor.volume())


@router.get("/status")
def status(user=Depends(diagnostics)):
    before = monotonic()
    try:
        with db.transaction(user) as conn:
            conn.execute("SET LOCAL statement_timeout = '2s'")
            row = conn.execute("""
                SELECT seq, row_security_active('ws_versions') AS rls,
                       pg_database_size(current_database()) AS db_bytes,
                       pg_stat_get_db_numbackends(oid) AS connections
                FROM ws_clock CROSS JOIN pg_database WHERE datname=current_database()
            """).fetchone()
    except psycopg.Error:
        row = dict(seq=None, rls=None, db_bytes=None, connections=None)
    db_ms = round((monotonic() - before) * 1000)
    records, truncated = records_summary(user)
    result = dict(**row, **recent(), db_ms=db_ms, rss_bytes=rss(), host=host(),
                  **monitor.volume(), product=monitor.product(), events=monitor.recent_events(),
                  watchdog=monitor.report("watchdog"), growth=monitor.report("growth"),
                  integrity=monitor.report("integrity"), records_by_kind=records,
                  records_truncated=truncated,
                  uptime_s=round(monotonic() - started, 3), cpu_s=process_time())
    result["metrics_history"] = record_metrics(result)
    return result


def inventory(user):
    with db.transaction(user) as conn:
        conn.execute("SET LOCAL statement_timeout = '5s'")
        rows = conn.execute("""
            SELECT sha256, bool_or(NOT deleted AND
                seq=ws_head_at(id,namespace,9223372036854775807)) AS current
            FROM ws_versions WHERE sha256 IS NOT NULL GROUP BY sha256 LIMIT %s
        """, (LIMIT + 1,)).fetchall()
    if len(rows) > LIMIT:
        raise HTTPException(503, "inventory_limit")
    refs = {row["sha256"]: row["current"] for row in rows}
    sizes = dict(current_bytes=0, history_bytes=0, unlinked_bytes=0)
    count = 0
    root = files.root()
    deadline = monotonic() + 5
    for i in range(256):
        folder = root / f"{i:02x}"
        if not folder.exists():
            continue
        if folder.is_symlink() or not folder.is_dir():
            raise HTTPException(503, "inventory_unavailable")
        for path in folder.iterdir():
            if count >= LIMIT or monotonic() > deadline:
                raise HTTPException(503, "inventory_limit")
            if not path.name.startswith(folder.name) or not re.fullmatch("[0-9a-f]{64}", path.name):
                continue
            info = path.lstat()
            if not stat.S_ISREG(info.st_mode):
                raise HTTPException(503, "inventory_unavailable")
            current = refs.pop(path.name, None)
            category = "unlinked" if current is None else "current" if current else "history"
            sizes[category + "_bytes"] += info.st_size
            count += 1
    return dict(**sizes, files=count, missing=len(refs))


@router.get("/storage")
def storage(user=Depends(diagnostics)):
    if not scan_lock.acquire(blocking=False):
        raise HTTPException(409, "inventory_busy")
    try:
        return inventory(user)
    except (OSError, psycopg.Error):
        raise HTTPException(503, "inventory_unavailable") from None
    finally:
        scan_lock.release()
