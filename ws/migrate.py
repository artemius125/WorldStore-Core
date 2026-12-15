"""Offline SQLite 2.0.1 backup importer. No implicit schema changes."""

import argparse
import hashlib
import json
import re
import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

from psycopg.types.json import Jsonb

from ws import journal
from ws.db import connect

COLUMNS = [
    "id",
    "version",
    "seq",
    "namespace",
    "kind",
    "title",
    "body",
    "data",
    "metadata",
    "external_ids",
    "provenance",
    "event_at",
    "valid_from",
    "valid_to",
    "deleted",
    "source_id",
    "target_id",
    "sha256",
]
JSON_FIELDS = {"data", "metadata", "external_ids", "provenance"}


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def stamp(s):
    if not s:
        return None
    d = datetime.fromisoformat(s)
    require(d.tzinfo, "missing timezone")
    return d.astimezone(UTC)


def legacy(raw, commit, rowid):
    d = {k: v for k, v in raw.items() if v is not None and k != "layer_hint"}
    for k in ("aliases", "aggregate", "successors", "provenance"):
        if k in d:
            d[k] = json.loads(d[k])
    d["deleted"] = bool(d["deleted"])
    if d["kind"] == "value" and d.get("format") == "boolean":
        d["value"] = bool(d["value"])
    sha = None
    if "file_name" in d:
        require(
            re.fullmatch("sha256:[0-9a-f]{64}", d["value"]) and d["file_size"] >= 0,
            "invalid attachment",
        )
        sha = d["value"][7:]
    link = d["kind"] == "link"
    return {
        "id": d["id"],
        "namespace": "legacy",
        "kind": d["kind"],
        "title": d.get("name"),
        "body": d.get("description"),
        "data": d,
        "deleted": d["deleted"],
        "sha256": sha,
        "metadata": {"legacy_raw": raw, "legacy_commit": commit, "legacy_rowid": rowid},
        "external_ids": {"external_id": d["external_id"]} if "external_id" in d else {},
        "event_at": stamp(d.get("event_at")),
        "valid_from": stamp(d.get("valid_from")),
        "valid_to": stamp(d.get("valid_until")),
        "source_id": d.get("subject") if link else None,
        "target_id": d.get("target") if link else None,
    }


def journal_ops(src, tables):
    for table, order in [
        ("journal_data", "area,kind,ident"),
        ("journal_heads", "area"),
        ("ws_reviews", "digest"),
        ("ws_private_versions", "seq"),
    ]:
        if table not in tables:
            continue
        for row in src.execute(f"SELECT * FROM {table} ORDER BY {order}"):
            r = dict(row)
            if table == "journal_data":
                op = journal.row_record(
                    r["area"], r["kind"], r["ident"], json.loads(r["payload"])
                )
            elif table == "journal_heads":
                op = journal.head(r["area"], r["rev"])
            elif table == "ws_reviews":
                op = journal.decision(r["digest"], r["decision"], r["recorded"])
            else:
                op = journal.derived(json.loads(r["payload"]), r["seq"], r["digest"])
                require(op["id"] == r["id"], "derived id mismatch")
            op["metadata"] = {"legacy_raw": r}
            yield op


def stream(src, tables, imported_at):
    versions = {}

    def version(op):
        key = op["id"]
        versions[key] = versions.get(key, 0) + 1
        return {
            **dict.fromkeys(COLUMNS),
            "metadata": {},
            "external_ids": {},
            "provenance": {},
            "deleted": False,
            **op,
            "seq": seq,
            "version": versions[key],
        }

    seq = 0
    for c in src.execute("SELECT * FROM commits ORDER BY seq"):
        seq = c["seq"]
        date = stamp(c["recorded"])
        count = 0
        for v in src.execute(
            """SELECT v.rowid AS rid,v.*,i.external_id FROM versions v
                    JOIN identities i ON i.id=v.id WHERE v.seq=? ORDER BY v.id COLLATE BINARY""",
            (seq,),
        ):
            raw = dict(v)
            rid = raw.pop("rid")
            raw.update(recorded=c["recorded"], source=c["source"])
            yield date, c["source"], version(legacy(raw, dict(c), rid))
            count += 1
        require(count, "empty legacy commit")
    for op in journal_ops(src, tables):
        require(
            op["id"] not in versions
            or (
                op["kind"] == "journal.derived"
                and not src.execute(
                    "SELECT 1 FROM identities WHERE id=?", (op["id"],)
                ).fetchone()
            ),
            "id collision",
        )
        seq += 1
        require(imported_at is not None, "missing journal import timestamp")
        if "event_at" in op:
            op["event_at"] = stamp(op["event_at"])
        yield imported_at, "migration.journal", version(op)


def attachment(root, sha, size, write):
    from ws.files import path_for, store

    old = root / sha[:2] / sha[2:4] / sha

    def verify(path):
        with path.open("rb") as f:
            require(
                path.stat().st_size == size
                and hashlib.file_digest(f, "sha256").hexdigest() == sha,
                "CAS mismatch",
            )

    verify(old)
    if write and not path_for(sha).exists():
        with old.open("rb") as f:
            require(
                store(iter(lambda: f.read(1024**2), b"")) == sha, "CAS write mismatch"
            )
    verify(path_for(sha))


def fingerprint(row):
    return json.dumps(
        row,
        ensure_ascii=False,
        sort_keys=True,
        allow_nan=False,
        default=datetime.isoformat,
        separators=(",", ":"),
    ).encode()


def migrate(src, conn, files, verify_only=False):
    src.row_factory = sqlite3.Row
    require(
        src.execute("PRAGMA application_id").fetchone()[0] == 1465078866
        and src.execute("PRAGMA user_version").fetchone()[0] == 1,
        "unsupported format",
    )
    require(
        src.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        and not src.execute("PRAGMA foreign_key_check").fetchone(),
        "damaged SQLite",
    )
    require(
        not src.execute("""SELECT 1 FROM identities i WHERE head IS NOT
             (SELECT max(seq) FROM versions v WHERE v.id=i.id) LIMIT 1""").fetchone(),
        "invalid head",
    )
    tables = {
        r[0] for r in src.execute("SELECT name FROM sqlite_master WHERE type='table'")
    }
    conn.execute("SET LOCAL TIME ZONE 'UTC'")
    conn.execute("SET LOCAL row_security=off")
    conn.execute(
        "LOCK TABLE ws_clock,ws_commits,ws_versions IN SHARE ROW EXCLUSIVE MODE"
    )
    if verify_only:
        first = conn.execute("""SELECT c.created_at FROM ws_commits c
            JOIN ws_versions v USING(seq)
            WHERE v.namespace='journal' AND c.actor='migration.journal'
            ORDER BY c.seq LIMIT 1""").fetchone()
        imported_at = first["created_at"] if first else None
    else:
        require(
            not conn.execute("SELECT 1 FROM ws_commits LIMIT 1").fetchone(),
            "target not empty",
        )
        imported_at = conn.execute("SELECT clock_timestamp() AS ts").fetchone()["ts"]
        last = None
        insert = f"INSERT INTO ws_versions ({','.join(COLUMNS)}) VALUES ({','.join(['%s'] * len(COLUMNS))})"
        with conn.pipeline() as pipeline:
            for index, (date, actor, v) in enumerate(stream(src, tables, imported_at)):
                if index and index % 256 == 0:
                    pipeline.sync()
                if last != v["seq"]:
                    last = v["seq"]
                    conn.execute(
                        "INSERT INTO ws_commits(seq,created_at,actor) VALUES(%s,%s,%s)",
                        (last, date, actor),
                    )
                conn.execute(
                    insert, [Jsonb(v[k]) if k in JSON_FIELDS else v[k] for k in COLUMNS]
                )
    report = {"versions": 0, "commits": 0, "seq": 0, "journal_data": 0, "records": 0}
    checked = set()
    h = hashlib.sha256()
    with conn.cursor(name="verify_backup") as cur:
        cur.execute(f"""SELECT {",".join(COLUMNS)},created_at,actor FROM ws_versions
                        JOIN ws_commits USING(seq) ORDER BY seq,id COLLATE "C" """)
        cur.itersize = 128
        rows = iter(cur)
        for date, actor, v in stream(src, tables, imported_at):
            expected = fingerprint(dict(v, created_at=date, actor=actor))
            require(expected == fingerprint(next(rows, None)), "version mismatch")
            h.update(expected + b"\n")
            report["versions"] += 1
            report["records"] += int(v["version"] == 1)
            report["journal_data"] += int(v["kind"] == "journal.row")
            report["commits"] += int(report["seq"] != v["seq"])
            report["seq"] = v["seq"]
            if v["sha256"]:
                ref = (v["sha256"], v["data"]["file_size"])
                if ref not in checked:
                    attachment(files, *ref, not verify_only)
                    checked.add(ref)
        require(next(rows, None) is None, "extra versions")
    require(
        conn.execute("SELECT count(*) n FROM ws_commits").fetchone()["n"]
        == report["commits"]
        and conn.execute("SELECT seq FROM ws_clock").fetchone()["seq"] == report["seq"],
        "clock mismatch",
    )
    counts = {
        name: src.execute(f"SELECT count(*) FROM {name}").fetchone()[0]
        if name in tables
        else 0
        for name in (
            "versions",
            "commits",
            "journal_data",
            "journal_heads",
            "ws_reviews",
            "ws_private_versions",
        )
    }
    extra = sum(counts.values()) - counts["versions"] - counts["commits"]
    require(
        report["versions"] == counts["versions"] + extra
        and report["journal_data"] == counts["journal_data"]
        and report["commits"] == counts["commits"] + extra,
        "source count mismatch",
    )
    return dict(report, source=counts, files=len(checked), sha256=h.hexdigest())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("backup", type=Path)
    parser.add_argument("--files", type=Path)
    parser.add_argument("--verify-only", action="store_true")
    args = parser.parse_args()
    try:
        uri = args.backup.resolve().as_uri() + "?mode=ro&immutable=1"
        require(not Path(str(args.backup) + "-wal").exists(), "not standalone")
        with (
            closing(sqlite3.connect(uri, uri=True)) as src,
            connect(admin=True) as conn,
        ):
            report = migrate(
                src,
                conn,
                args.files or Path(str(args.backup) + ".files"),
                args.verify_only,
            )
    except Exception as exc:  # noqa: BLE001 - drivers may include private row values in errors
        parser.exit(1, f"Migration failed ({type(exc).__name__}). No success report.\n")
    print(json.dumps(report))


if __name__ == "__main__":
    main()
