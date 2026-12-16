"""Journal wire protocol. All state belongs to the protected journal namespace."""

import hashlib
import hmac
import json
import os
import re
import uuid
from datetime import UTC, datetime
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from starlette.concurrency import run_in_threadpool

from ws import auth

router = APIRouter()
FIELDS = {
    "archive": {
        "entries": 15,
        "categories": 2,
        "category_deletions": 2,
        "category_creations": 2,
        "devices": 8,
        "sync_status": 3,
        "sync_identity": 2,
        "trash": 3,
        "sqlite_sequence": 2,
    },
    "memory": {"notes": 3, "sqlite_sequence": 2},
}


def check(ok, status=400):
    if not ok:
        raise HTTPException(status, "journal")


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def compact(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def record(kind, key, data):
    return {
        "id": "journal." + kind + "." + digest(compact(key)),
        "namespace": "journal",
        "kind": "journal." + kind,
        "data": data,
    }


def row_record(area, kind, ident, row):
    op = record(
        "row",
        [area, kind, ident],
        {"area": area, "kind": kind, "ident": ident, "row": row},
    )
    op["external_ids"] = {"ident": ident}
    if (
        area == "archive"
        and kind == "entries"
        and isinstance(row, list)
        and len(row) > 2
        and isinstance(row[2], str)
    ):
        try:
            event = datetime.fromisoformat(row[2])
            if event.tzinfo is not None:
                op["event_at"] = event.astimezone(UTC).isoformat()
        except (ValueError, OverflowError):
            # Keep the original value even if it cannot be projected onto UTC.
            pass
    return op


def head(area, rev):
    return record("head", area, {"area": area, "rev": rev})


def derived(item, seq, source_hash):
    return {
        "id": item["id"],
        "namespace": "journal",
        "kind": "journal.derived",
        "data": {"item": item, "seq": seq, "digest": source_hash},
    }


def decision(key, value, recorded):
    return record(
        "review", key, {"digest": key, "decision": value, "recorded": recorded}
    )


def safeint(x):
    return type(x) is int and abs(x) < 2**53


def valid(s, n):
    return isinstance(s, str) and s.strip() and len(s.encode("utf-16-le")) <= 2 * n


def changes(area, body, rev, live):
    check(
        isinstance(body, dict)
        and isinstance(body.get("rev"), str)
        and isinstance(body.get("ops"), list)
        and body["ops"]
    )
    check(body["rev"] == rev, 409)
    pending = {}
    for op in body["ops"]:
        check(isinstance(op, list) and len(op) == 3)
        kind, key, row = op
        check(
            isinstance(kind, str)
            and kind in FIELDS[area]
            and isinstance(key, str)
            and len(key.encode("utf-16-le")) <= 1024
        )
        if row is not None:
            check(
                isinstance(row, list)
                and len(row) == FIELDS[area][kind]
                and all(x is None or isinstance(x, str) or safeint(x) for x in row)
            )
            check(key == row[1 if kind in ("entries", "notes") else 0])
        entry = row_record(area, kind, key, row)
        ident = entry["id"]
        if row is None:
            pending.pop(ident, None)
            if ident in live:
                pending[ident] = {"id": ident, "namespace": "journal", "op": "delete"}
        else:
            pending[ident] = entry
    new = str(uuid.uuid4())
    return {"rev": new}, [*pending.values(), head(area, new)]


def sources(rows):
    out = {}
    for kind, _, row in rows:
        if kind != "entries" or row[9]:
            continue
        key, created, text, complete, revision = row[1], row[2], row[4], row[5], row[11]
        out[key] = {
            "id": key,
            "created_at": created,
            "text": text,
            "category": row[8],
            "revision": revision,
            "layer": "source",
            "complete": bool(complete),
            "archived": bool(row[13]),
            "digest": digest(compact([key, revision, created, text, complete])),
        }
    return out


def review(mode, body, src, prior, items, seq):
    current = {}
    for d in sorted(items, key=lambda d: d["seq"]):
        item = d["item"]
        if src.get(item["provenance"][0]["id"], {}).get("digest") == d["digest"]:
            current[item["id"]] = {**item, "seq": d["seq"]}
    if body is None:
        return {
            "items": list(current.values())
            if mode == "derived"
            else [dict(s, reviewed=s["digest"] in prior) for s in src.values()]
        }, []
    check(isinstance(body, dict))
    now = datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    if mode == "derived":
        check(
            set(body) == {"id", "status", "expected"}
            and safeint(body["expected"])
            and isinstance(body["id"], str)
            and body["status"] in ("unknown", "open", "done", "cancelled")
        )
        item = current.get(body["id"])
        check(item and item["layer"] == "operation", 404)
        check(item["seq"] == body["expected"], 409)
        if item["status"] == body["status"]:
            return {"item": item}, []
        item.pop("seq")
        item.update(status=body["status"], updated_at=now)
        key = src[item["provenance"][0]["id"]]["digest"]
        return {"item": dict(item, seq=seq + 1)}, [derived(item, seq + 1, key)]
    batch = body.get("decisions")
    check(isinstance(batch, list) and 0 < len(batch) <= 500)
    ops = []
    skipped = inserted = 0
    for d in batch:
        check(isinstance(d, dict) and isinstance(d.get("id"), str), 409)
        s = src.get(d["id"])
        check(s and s["digest"] == d.get("digest"), 409)
        key = s["digest"]
        values = d.get("items")
        check(
            isinstance(values, list)
            and len(values) <= 12
            and (s["complete"] or not values)
        )
        value = digest(compact(values))
        if key in prior:
            check(prior[key] == value, 409)
            skipped += 1
            continue
        for i, v in enumerate(values):
            check(
                isinstance(v, dict)
                and v.get("layer") in ("fact", "knowledge", "operation")
                and valid(v.get("name"), 200)
                and valid(v.get("description"), 2000)
                and set(v) <= {"layer", "name", "description", "event_at"}
            )
            if "event_at" in v:
                check(valid(v["event_at"], 40) and v["event_at"].endswith("Z"))
                try:
                    datetime.fromisoformat(v["event_at"])
                except ValueError:
                    check(False)
            item = dict(
                id="private." + digest(key + ":" + str(i)),
                **v,
                recorded=now,
                provenance=[
                    {"kind": "journal", "id": s["id"], "revision": s["revision"]}
                ],
            )
            if v["layer"] == "operation":
                item["status"] = "unknown"
            seq += 1
            inserted += 1
            ops.append(derived(item, seq, key))
        prior[key] = value
        ops.append(decision(key, value, now))
    return {
        "reviewed": len(batch) - skipped,
        "skipped": skipped,
        "inserted": inserted,
    }, ops


def serve(area, body, etag):
    from ws.core import Actor, commit
    from ws.db import transaction

    actor = Actor("journal", ("journal",), ("journal",))
    with transaction({"actor": actor, "ids": None, "id": actor.id}) as conn:
        # Serialize snapshots and revision checks across all workers.
        conn.execute("SELECT pg_advisory_xact_lock(1465078866, 2)")
        if conn.execute("SELECT ws_sources_enabled() AS active").fetchone()["active"]:
            from ws.sources import sync
            return sync(conn, actor, area, body)
        check(area != "sources", 409)
        rows = []
        rev = "empty"
        live = set()
        prior = {}
        items = []
        selected = area if area in FIELDS else "archive"
        for r in conn.execute(
            """SELECT id,kind,data FROM ws_records WHERE namespace='journal'
              AND NOT deleted AND (data->>'area'=%s OR (%s AND kind IN ('journal.review','journal.derived')))""",
            (selected, area not in FIELDS),
        ):
            data = r["data"]
            if r["kind"] == "journal.head":
                rev = data["rev"]
            elif r["kind"] == "journal.row":
                live.add(r["id"])
                rows.append([data["kind"], data["ident"], data["row"]])
            elif r["kind"] == "journal.review":
                prior[data["digest"]] = data["decision"]
            elif r["kind"] == "journal.derived":
                items.append(data)
        rows.sort(key=lambda r: r[:2])
        if area in FIELDS:
            if body is None:
                return {"rev": rev} if rev == etag else {"rev": rev, "rows": rows}
            result, ops = changes(area, body, rev, live)
        else:
            result, ops = review(
                area,
                body,
                sources(rows),
                prior,
                items,
                max((d["seq"] for d in items), default=0),
            )
        batch = []
        size = 2
        for op in ops:
            n = len(compact(op).encode()) + 1
            if batch and (len(batch) >= 1000 or size + n > 8 * 1024**2):
                commit(conn, actor, batch)
                batch = []
                size = 2
            batch.append(op)
            size += n
        if batch:
            commit(conn, actor, batch)
        return result


def authorize(request):
    match = re.fullmatch(
        r"Journal ([0-9a-f]{64})", request.headers.get("authorization", "")
    )
    check(match, 403)
    try:
        stored = (
            Path(
                os.getenv("WS_JOURNAL_SHA256_FILE")
                or Path(os.getenv("WS_PRIVATE_DIR", "/private")) / "journal.sha256"
            )
            .read_bytes()
            .strip()
        )
    except OSError:
        check(False, 403)
    check(hmac.compare_digest(digest(match[1]).encode(), stored), 403)


@router.api_route("/private/journal/{area}", methods=["GET", "POST"])
async def journal(area: str, request: Request):
    if (
        request.method == "GET"
        and area in ("review", "derived")
        and request.headers.get("authorization", "").lower().startswith("bearer ")
    ):
        auth.require_owner(await auth.principal(request))
    else:
        authorize(request)
    check(area in FIELDS or area in ("review", "derived", "sources"), 404)
    body = None
    if request.method == "POST":
        buf = bytearray()
        async for part in request.stream():
            check(len(buf) + len(part) <= (16 if area in FIELDS else 4) * 1024**2, 413)
            buf.extend(part)
        try:
            body = json.loads(buf.decode())
            check(isinstance(body, dict) and "\\u0000" not in compact(body))
            compact(body).encode()
        except (ValueError, RecursionError):
            check(False)
        authorize(request)
    return await run_in_threadpool(
        serve, area, body, request.headers.get("if-none-match")
    )
