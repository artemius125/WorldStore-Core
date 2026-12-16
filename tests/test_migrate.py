import os
import sqlite3
from contextlib import nullcontext
from datetime import UTC, datetime
from pathlib import Path

import pytest

from ws import journal as j
from ws.migrate import migrate, stream


def sample(tmp_path):
    src = sqlite3.connect(":memory:")
    src.row_factory = sqlite3.Row
    src.executescript("""
    PRAGMA application_id=1465078866;
    PRAGMA user_version=1;
    CREATE TABLE commits(seq INTEGER PRIMARY KEY,recorded,source,request_key,digest);
    INSERT INTO commits VALUES(2,'2020-01-01T04:05:06.789Z','demo','key','hash'),
        (9,'2021-01-01T00:00:00Z','demo',NULL,NULL);
    CREATE TABLE identities(id PRIMARY KEY,head,external_id);
    INSERT INTO identities VALUES('v',9,'ext');
    CREATE TABLE versions(id,seq,kind,deleted,value,file_name,file_size,event_at);
    CREATE TABLE journal_data(area,kind,ident,payload);
    INSERT INTO journal_data VALUES('memory','notes','n','[1,"n","test"]'),
       ('archive','sqlite_sequence','entries','["entries",3]');
    CREATE TABLE journal_heads(area,rev);
    INSERT INTO journal_heads VALUES('memory','r');
    CREATE TABLE ws_reviews(digest,decision,recorded);
    INSERT INTO ws_reviews VALUES('d','a','2020-01-01T00:00:00Z');
    CREATE TABLE ws_private_versions(seq,id,digest,payload);
    INSERT INTO ws_private_versions VALUES(8,'private.x','d','{"id":"private.x","provenance":[{"id":"x"}]}');
    """)
    sha = j.digest("abc")
    path = tmp_path / sha[:2] / sha[2:4] / sha
    path.parent.mkdir(parents=True)
    path.write_bytes(b"abc")
    src.execute(
        "INSERT INTO versions VALUES('v',2,'value',0,?,'demo',3,'2019-01-01T00:00:00.001Z')",
        ("sha256:" + sha,),
    )
    src.execute("INSERT INTO versions VALUES('v',9,'value',1,NULL,NULL,NULL,NULL)")
    return src, path


def test_mapping(tmp_path):
    src, _ = sample(tmp_path)
    rows = [
        v
        for _, _, v in stream(src, {"journal_data", "journal_heads"}, datetime.now(UTC))
    ]
    assert [r["seq"] for r in rows] == [2, 9, 10, 11, 12]
    assert rows[1]["version"] == 2 and rows[1]["deleted"]
    assert rows[0]["metadata"]["legacy_commit"]["request_key"] == "key"
    assert rows[0]["external_ids"] == {"external_id": "ext"}
    assert rows[0]["event_at"].microsecond == 1000
    assert rows[3]["data"]["row"] == [1, "n", "test"]
    src.close()


def add_entry(src):
    row = [
        1,
        "x",
        "2018-02-01T01:00:00.123+03:00",
        "",
        "text",
        1,
        None,
        None,
        "C",
        0,
        0,
        1,
        "",
        0,
        "",
    ]
    src.execute(
        "INSERT INTO journal_data VALUES('archive','entries','x',?)", (j.compact(row),)
    )
    return row


def test_journal_times(tmp_path):
    src, _ = sample(tmp_path)
    row = add_entry(src)
    imported_at = datetime(2026, 12, 15, tzinfo=UTC)
    tables = {"journal_data", "journal_heads", "ws_reviews", "ws_private_versions"}
    rows = list(stream(src, tables, imported_at))
    assert rows[1][0] == datetime(2021, 1, 1, tzinfo=UTC)
    assert {date for date, _, _ in rows[2:]} == {imported_at}
    entry = rows[2][2]
    assert entry["event_at"] == datetime(2018, 1, 31, 22, 0, 0, 123000, tzinfo=UTC)
    assert entry["data"]["row"] == row
    assert all(v["event_at"] is None for _, _, v in rows[3:])
    _, ops = j.changes(
        "archive", {"rev": "r", "ops": [["entries", "x", row]]}, "r", set()
    )
    assert ops[0]["event_at"] == entry["event_at"].isoformat()
    assert ops[0]["data"]["row"][2] == "2018-02-01T01:00:00.123+03:00"
    row[2] = "2018-01-31T22:00:00.123Z"
    assert (
        j.row_record("archive", "entries", "x", row)["event_at"]
        == entry["event_at"].isoformat()
    )
    for invalid in ("2024-01-02T03:04:05", "2024-02-31T12:00:00Z", None, 123):
        row[2] = invalid
        assert "event_at" not in j.row_record("archive", "entries", "x", row)
    src.close()


@pytest.mark.skipif(
    not os.getenv("WS_MIGRATE_TEST_URL"), reason="requires disposable empty PostgreSQL"
)
def test_roundtrip(tmp_path, monkeypatch):
    import psycopg
    from psycopg.rows import dict_row

    from ws import core, db, files

    src, path = sample(tmp_path)
    add_entry(src)
    monkeypatch.setenv("WS_FILES", str(tmp_path / "out"))
    with (
        psycopg.connect(
            os.environ["WS_MIGRATE_TEST_URL"], row_factory=dict_row
        ) as conn,
        conn.transaction(force_rollback=True),
    ):
        conn.execute(
            (Path(db.__file__).parent / "sql/01_core.sql").read_text(
                encoding="utf-8-sig"
            )
        )
        conn.execute(
            (Path(db.__file__).parent / "sql/05_sources.sql").read_text(
                encoding="utf-8-sig"
            )
        )
        path.write_bytes(b"bad")
        with pytest.raises(ValueError, match="CAS"), conn.transaction():
            migrate(src, conn, tmp_path)
        path.write_bytes(b"abc")
        start = conn.execute("SELECT clock_timestamp() AS ts").fetchone()["ts"]
        report = migrate(src, conn, tmp_path)
        assert report["versions"] == 8 and report["journal_data"] == 3
        times = conn.execute("""SELECT DISTINCT created_at FROM ws_commits
              WHERE actor='migration.journal'""").fetchall()
        assert len(times) == 1 and times[0]["created_at"] >= start
        assert conn.execute("""SELECT event_at FROM ws_versions
              WHERE namespace='journal' AND data->>'kind'='entries'""").fetchone()[
            "event_at"
        ] == datetime(2018, 1, 31, 22, 0, 0, 123000, tzinfo=UTC)
        assert report == migrate(src, conn, tmp_path, True)
        files.path_for(path.name).write_bytes(b"bad")
        with pytest.raises(ValueError, match="CAS"):
            migrate(src, conn, tmp_path, True)
        conn.execute("""CREATE ROLE ws_migrate_rls_test NOLOGIN NOBYPASSRLS;
            GRANT SELECT, INSERT ON ws_commits,ws_versions TO ws_migrate_rls_test;
            GRANT SELECT ON ws_records TO ws_migrate_rls_test;
            GRANT SELECT, UPDATE ON ws_clock TO ws_migrate_rls_test;
            SET LOCAL row_security=on;
            SET LOCAL ROLE ws_migrate_rls_test""")
        key = j.row_record("memory", "notes", "n", None)["id"]
        assert core.read(conn, core.Actor("demo", ("legacy",), ()), key) is None
        assert not conn.execute(
            "SELECT id FROM ws_versions WHERE namespace='journal'"
        ).fetchall()
        owner = core.Actor("owner", ("*",), ("*",))
        assert core.read(conn, owner, key)["data"]["ident"] == "n"

        def transaction(user):
            core.bind(conn, user["actor"])
            return nullcontext(conn)

        monkeypatch.setattr(db, "transaction", transaction)
        assert j.serve("memory", None, "r") == {"rev": "r"}
        rev = j.serve("memory", {"rev": "r", "ops": [["notes", "n", None]]}, None)[
            "rev"
        ]
        assert j.serve("memory", None, None) == {"rev": rev, "rows": []}
        assert core.read(conn, owner, key)["deleted"]
    src.close()
