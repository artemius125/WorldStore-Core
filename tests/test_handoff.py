import pytest
from fastapi import HTTPException
from ws import db, journal, handoff
from ws.sources import fingerprint, project


def test_source_cutover(restore_db, tmp_path, monkeypatch):
    import os

    monkeypatch.setenv("DATABASE_URL", os.environ["WS_ADMIN_DATABASE_URL"])
    row = [
        1,
        "alpha",
        "2026-01-01T10:00:00Z",
        "title",
        "original",
        1,
        "ts",
        "hash",
        "",
        0,
        1,
        1,
        "AI",
        1,
        "",
    ]
    other = [2, "beta", *row[2:]]

    def send(area, rev, ops):
        return journal.serve(area, dict(rev=rev, ops=ops), None).get("rev")

    rev = send("archive", "empty", [["entries", r[1], r] for r in (row, other)])
    other[9] = 1
    send("archive", rev, [["entries", "beta", other]])
    send("memory", "empty", [["notes", "alpha", [1, "alpha", "generated"]]])
    path = tmp_path / "out.sqlite3"
    with db.connect(admin=True) as conn:
        from ws.core import Actor, commit

        commit(
            conn,
            Actor("test", ("legacy",), ("legacy",)),
            [
                dict(
                    namespace="legacy",
                    id="sample",
                    kind="value",
                    data={"property": "telemetry.interval", "value": "sample"},
                )
            ],
        )
    with db.connect(admin=True) as conn:
        stamp = handoff.migrate(conn, path)
        assert not path.exists()
        handoff.migrate(conn, path, stamp)
    import sqlite3

    with sqlite3.connect(path) as output:
        assert output.execute("SELECT id FROM intervals").fetchall() == [("sample",)]
    with pytest.raises(HTTPException):
        journal.serve("archive", None, None)
    assert journal.serve("review", None, None)["items"][0]["archived"]
    before = fingerprint(project(row))
    assert journal.serve("sources", None, None) == {"hashes": {"alpha": before}}
    updated = dict(project(row), revision=2, text="new")
    send("sources", None, [["alpha", before, updated]])
    with pytest.raises(HTTPException):
        send("sources", None, [["alpha", before, None]])
    send("sources", None, [["alpha", fingerprint(updated), None]])
    with db.connect(admin=True) as conn:
        for table in ("ws_versions", "ws_timeline"):
            assert not conn.execute("SELECT 1 FROM " + table).fetchone()
