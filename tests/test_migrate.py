import os
import sqlite3
from contextlib import nullcontext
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
    rows = [v for _, _, v in stream(src, {"journal_data", "journal_heads"})]
    assert [r["seq"] for r in rows] == [2, 9, 10, 11, 12]
    assert rows[1]["version"] == 2 and rows[1]["deleted"]
    assert rows[0]["metadata"]["legacy_commit"]["request_key"] == "key"
    assert rows[0]["external_ids"] == {"external_id": "ext"}
    assert rows[0]["event_at"].microsecond == 1000
    assert rows[3]["data"]["row"] == [1, "n", "test"]
    src.close()


@pytest.mark.skipif(
    not os.getenv("WS_MIGRATE_TEST_URL"), reason="requires disposable empty PostgreSQL"
)
def test_roundtrip(tmp_path, monkeypatch):
    import psycopg
    from psycopg.rows import dict_row

    from ws import core, db, files

    src, path = sample(tmp_path)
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
        path.write_bytes(b"bad")
        with pytest.raises(ValueError, match="CAS"), conn.transaction():
            migrate(src, conn, tmp_path)
        path.write_bytes(b"abc")
        report = migrate(src, conn, tmp_path)
        assert report["versions"] == 7 and report["journal_data"] == 2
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
