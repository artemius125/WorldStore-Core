"""One-time, offline journal handoff. No content in logs."""

import argparse
import os
import sqlite3
from contextlib import closing
from pathlib import Path
from psycopg.types.json import Jsonb
from ws.db import connect
from ws.sources import fingerprint, project, source_op


def require(ok):
    if not ok:
        raise RuntimeError("Handoff verification failed")


def export_intervals(path, rows):
    with closing(sqlite3.connect(path)) as db:
        with db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS intervals(id TEXT,version INTEGER,payload TEXT NOT NULL,PRIMARY KEY(id,version))"
            )
            db.executemany("INSERT OR IGNORE INTO intervals VALUES(?,?,?)", rows)
        require(db.execute("PRAGMA integrity_check").fetchone()[0] == "ok")
    with closing(sqlite3.connect(path)) as db:
        require(sorted(db.execute("SELECT * FROM intervals")) == sorted(rows))
    if os.name == "posix":
        fd = os.open(Path(path).parent, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def migrate(conn, path, expected=None):
    conn.execute("SELECT pg_advisory_xact_lock(1465078866,2)")
    conn.execute("SELECT seq FROM ws_clock FOR UPDATE")
    require(not conn.execute("SELECT ws_sources_enabled() AS n").fetchone()["n"])
    versions = conn.execute("""SELECT id,version,kind,data,deleted FROM ws_versions
        WHERE namespace='journal' ORDER BY version""").fetchall()
    heads = {r["id"]: r for r in versions}
    require(
        all(
            r["kind"]
            in ("journal.row", "journal.head", "journal.review", "journal.derived")
            for r in versions
        )
    )
    keep = {}
    revs = {}
    categories = set()
    for rid, r in heads.items():
        d = r["data"]
        if r["deleted"]:
            continue
        if r["kind"] == "journal.head":
            revs[d["area"]] = d["rev"]
        elif r["kind"] == "journal.row":
            if d["kind"] == "entries" and not d["row"][9]:
                keep[rid] = project(d["row"])
            if d["kind"] == "categories" and not d["row"][1]:
                categories.add(d["row"][0])
    require(keep and set(revs) == {"archive", "memory"})
    stamp = fingerprint([revs, {v["id"]: fingerprint(v) for v in keep.values()}])
    telemetry = [
        (r["id"], r["version"], r["payload"])
        for r in conn.execute("""
        SELECT id,version,to_jsonb(v)::text AS payload FROM ws_versions v
        WHERE namespace='legacy' AND kind='value' AND data->>'property'='telemetry.interval'
        AND sha256 IS NULL""")
    ]
    remove = sorted((heads.keys() - keep.keys()) | {r[0] for r in telemetry})
    require(
        not conn.execute(
            """SELECT 1 FROM ws_versions WHERE
        (id=ANY(%s) AND namespace<>'journal' AND
         (namespace<>'legacy' OR kind<>'value' OR data->>'property' IS DISTINCT FROM 'telemetry.interval' OR sha256 IS NOT NULL))
        OR source_id=ANY(%s) OR target_id=ANY(%s) LIMIT 1""",
            (remove, remove, remove),
        ).fetchone()
    )
    print(
        "sources",
        len(keep),
        "archived",
        sum(d["archived"] for d in keep.values()),
        "categories",
        len(categories),
        "intervals",
        len(telemetry),
        "handoff",
        stamp,
    )
    if expected is not None:
        require(expected == stamp)
        export_intervals(path, telemetry)
    if conn.execute("SELECT to_regclass('ws_embeddings') AS t").fetchone()["t"]:
        conn.execute(
            "DELETE FROM ws_embeddings WHERE id=ANY(%s)", (remove + list(keep),)
        )
    conn.execute("DELETE FROM ws_timeline WHERE id=ANY(%s)", (remove,))
    conn.execute("DELETE FROM ws_versions WHERE id=ANY(%s)", (remove,))
    for r in versions:
        if r["id"] not in keep:
            continue
        require(
            not r["deleted"]
            and r["data"]["kind"] == "entries"
            and not r["data"]["row"][9]
        )
        d = project(r["data"]["row"])
        if d["category"] and d["category"] not in categories:
            d.update(category="", project="")
        op = source_op(d)
        require(op["id"] == r["id"])
        conn.execute(
            """UPDATE ws_versions SET kind='journal.source',data=%s,
            title=%s,body=%s,metadata='{}',provenance='{}'
            WHERE id=%s AND version=%s""",
            (Jsonb(d), d["title"], d["text"], r["id"], r["version"]),
        )
    actual = {
        r["id"]: r["data"]
        for r in conn.execute("""SELECT DISTINCT ON (id) id,data
        FROM ws_versions WHERE namespace='journal' ORDER BY id,version DESC""")
    }
    require(actual == keep)
    conn.execute("INSERT INTO ws_source_mode VALUES(true)")
    if expected is None:
        conn.rollback()
    return stamp


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply")
    parser.add_argument("--telemetry", default="/telemetry/intervals.sqlite3")
    args = parser.parse_args()
    with connect(admin=True) as db:
        migrate(db, args.telemetry, args.apply)
