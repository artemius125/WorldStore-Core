"""Read-only, resumable inspection. Only the local SQLite checkpoint is writable."""
import hashlib
import json
import os
import re
import sqlite3
import stat
import time
from contextlib import closing
from pathlib import Path

from ws import db, files

PAGE = 1024
MAX_BYTES = 1 << 30


def fresh(previous):
    return dict(started=int(time.time()), last_complete=previous.get("last_complete", 0),
                last_failed=previous.get("last_failed", False), complete=False, phase="db",
                missing=0, corrupt=0, checked=0, errors=0, db_errors=0, total=0,
                current_bytes=0, history_bytes=0, unlinked_bytes=0, unlinked=0,
                cursor=[0, ""], shard=0, after="")


def register(cache, state, digest, current):
    added = cache.execute("INSERT OR IGNORE INTO blobs VALUES (?,?)", (digest, current))
    state["total"] += added.rowcount
    if current and not added.rowcount:
        cache.execute("UPDATE blobs SET live=1 WHERE digest=?", (digest,))


def snapshot(conn, cache, state):
    # ws_versions is append-only. Freeze the high-water mark, including for
    # determining whether an old version has a successor.
    if "cut" not in state:
        row = conn.execute("""SELECT (SELECT seq FROM ws_clock) AS clock,
                              coalesce(max(seq),0) AS last FROM ws_commits""").fetchone()
        state["cut"] = row["last"]
        state["db_errors"] += int(row["clock"] != row["last"])
    rows = conn.execute("""
        SELECT v.seq, v.id, v.sha256,
               NOT v.deleted AND n.id IS NULL AS live,
               (t.version,t.namespace,t.source_id,t.target_id)
               IS DISTINCT FROM (v.version,v.namespace,v.source_id,v.target_id)
               OR c.seq IS NULL OR (v.version>1 AND p.id IS NULL) AS broken
          FROM ws_versions v
          LEFT JOIN ws_timeline t ON (t.seq,t.id)=(v.seq,v.id)
          LEFT JOIN ws_commits c ON c.seq=v.seq
          LEFT JOIN ws_versions p ON p.id=v.id AND p.version=v.version-1
               AND p.seq<v.seq AND p.namespace=v.namespace
          LEFT JOIN ws_versions n ON n.id=v.id AND n.version=v.version+1 AND n.seq<=%s
         WHERE (v.seq,v.id)>(%s,%s) AND v.seq<=%s
         ORDER BY v.seq,v.id LIMIT %s
    """, (state["cut"], *state["cursor"], state["cut"], PAGE)).fetchall()
    for row in rows:
        state["db_errors"] += int(row["broken"])
        if row["sha256"]:
            register(cache, state, row["sha256"], row["live"])
        state["cursor"] = [row["seq"], row["id"]]
    if len(rows) < PAGE:
        state["phase"] = "disk"


def inventory(cache, state):
    prefix = f"{state['shard']:02x}"
    directory = files.root() / prefix
    try:
        if not stat.S_ISDIR(directory.lstat().st_mode):
            raise OSError
        with os.scandir(directory) as entries:
            for entry in entries:
                if not re.fullmatch(prefix + "[0-9a-f]{62}", entry.name):
                    state["errors"] += 1
                    continue
                info = entry.stat(follow_symlinks=False)
                if not stat.S_ISREG(info.st_mode):
                    state["errors"] += 1
                    continue
                if not cache.execute("SELECT 1 FROM blobs WHERE digest=?", (entry.name,)).fetchone():
                    state["unlinked_bytes"] += info.st_size
                    state["unlinked"] += 1
    except FileNotFoundError:
        pass
    except OSError:
        state["errors"] += 1
    state["shard"] += 1
    if state["shard"] == 256:
        state["phase"] = "hash"


def inspect_blob(state, digest, live):
    path = files.path_for(digest)
    try:
        if not stat.S_ISDIR(path.parent.lstat().st_mode) or not stat.S_ISREG(path.lstat().st_mode):
            raise OSError
        with path.open("rb") as stream:
            size = os.fstat(stream.fileno()).st_size
            state["current_bytes" if live else "history_bytes"] += size
            if size > int(os.getenv("WS_MAX_FILE_BYTES", MAX_BYTES)):
                state["errors"] += 1
                return 0
            state["corrupt"] += int(hashlib.file_digest(stream, "sha256").hexdigest() != digest)
            return size
    except FileNotFoundError:
        state["missing"] += 1
    except OSError:
        state["errors"] += 1
        return MAX_BYTES
    return 0


def run(conn, checkpoint, max_files=4096, seconds=60, interval=86400):
    deadline = time.monotonic() + seconds
    if conn is not None:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        conn.execute("SET LOCAL row_security=off")
        conn.execute("SET LOCAL statement_timeout='10s'")
        conn.execute("SET LOCAL work_mem='4MB'")
        conn.execute("SET LOCAL max_parallel_workers_per_gather=0")
    with closing(sqlite3.connect(checkpoint)) as cache, cache:
        cache.execute("CREATE TABLE IF NOT EXISTS progress(data TEXT)")
        saved = cache.execute("SELECT data FROM progress").fetchone()
        state = json.loads(saved[0]) if saved else {}
        if not state or (state["complete"] and time.time() - state["last_complete"] >= interval):
            state = fresh(state)
            cache.execute("DROP TABLE IF EXISTS blobs")
            cache.execute("CREATE TABLE blobs(digest TEXT PRIMARY KEY,live INTEGER) WITHOUT ROWID")
        for _ in range(100):
            if state["phase"] != "db" or time.monotonic() >= deadline:
                break
            snapshot(conn, cache, state)
        if conn is not None:
            conn.rollback()  # Release the PostgreSQL snapshot before file I/O.
        while state["phase"] == "disk" and time.monotonic() < deadline:
            inventory(cache, state)
        if state["phase"] == "hash" and not state["complete"]:
            consumed = 0
            for digest, live in cache.execute(
                    "SELECT digest,live FROM blobs WHERE digest>? ORDER BY digest LIMIT ?",
                    (state["after"], max_files)):
                if consumed >= MAX_BYTES or time.monotonic() >= deadline:
                    break
                consumed += inspect_blob(state, digest, live)
                state["checked"] += 1
                state["after"] = digest
            if state["checked"] == state["total"]:
                state.update(complete=True, last_complete=int(time.time()))
                state["last_failed"] = bool(state["errors"] or state["db_errors"]
                                            or state["missing"] or state["corrupt"])
        cache.execute("DELETE FROM progress")
        cache.execute("INSERT INTO progress VALUES (?)", (json.dumps(state),))
        report = {key: value for key, value in state.items()
                  if key not in {"cursor", "after", "cut", "shard", "phase"}}
        report["errors"] += state["db_errors"]
        report["timestamp"] = int(time.time())
        return report


if __name__ == "__main__":
    os.umask(0o077)
    try:
        with db.connect(admin=True) as connection:
            result = run(connection, Path("/integrity/checkpoint.sqlite"))
    except Exception:
        raise SystemExit("Integrity scan failed") from None
    print(json.dumps(result))
