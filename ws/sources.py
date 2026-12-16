"""Only original journal material is accepted after the handoff."""

import json
from ws.journal import check, digest, row_record, safeint, sources

FIELDS = "id created_at title text complete category favorite revision archived project".split()


def fingerprint(value):
    return digest(
        json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    )


def project(row):
    return dict(
        zip(FIELDS, (row[i] for i in (1, 2, 3, 4, 5, 8, 10, 11, 13, 14)), strict=True)
    )


def as_row(data):
    d = data
    return [
        0,
        d["id"],
        d["created_at"],
        d["title"],
        d["text"],
        d["complete"],
        "",
        "",
        d["category"],
        0,
        d["favorite"],
        d["revision"],
        "",
        d["archived"],
        d["project"],
    ]


def source_op(data):
    check(isinstance(data, dict) and set(data) == set(FIELDS))
    for k in FIELDS:
        if k in ("complete", "favorite", "archived"):
            check(safeint(data[k]) and data[k] in (0, 1))
        elif k == "revision":
            check(safeint(data[k]) and data[k] >= 0)
        else:
            check(isinstance(data[k], str))
    key = data["id"]
    check(0 < len(key) <= 512)
    op = row_record("archive", "entries", key, as_row(data))
    op.update(kind="journal.source", data=data, title=data["title"], body=data["text"])
    return op


def sync(conn, actor, area, body):
    from ws.core import commit

    current = {
        r["data"]["id"]: r["data"]
        for r in conn.execute(
            "SELECT data FROM ws_records WHERE namespace='journal' AND kind='journal.source'"
        )
    }
    if area != "sources":
        check(body is None and area in ("review", "derived"), 410)
        if area == "derived":
            return {"items": []}
        rows = [("entries", k, as_row(d)) for k, d in current.items()]
        return {"items": [dict(s, reviewed=False) for s in sources(rows).values()]}
    hashes = {k: fingerprint(d) for k, d in current.items()}
    if body is not None:
        ops = body.get("ops")
        check(isinstance(ops, list) and 0 < len(ops) <= 500)
        seen = set()
        writes = []
        for item in ops:
            check(isinstance(item, list) and len(item) == 3)
            key, previous, data = item
            check(isinstance(key, str) and key not in seen)
            seen.add(key)
            check(previous == hashes.get(key), 409)
            if data is None:
                check(key in current)
                conn.execute(
                    "SELECT ws_erase_source(%s)", (source_op(current[key])["id"],)
                )
                del hashes[key]
            else:
                op = source_op(data)
                check(data["id"] == key)
                if key in current:
                    check(
                        data["revision"] >= current[key]["revision"]
                        and data["created_at"] == current[key]["created_at"],
                        409,
                    )
                if hashes.get(key) != fingerprint(data):
                    writes.append(op)
                    hashes[key] = fingerprint(data)
        if writes:
            commit(conn, actor, writes)
    return {"hashes": hashes}
