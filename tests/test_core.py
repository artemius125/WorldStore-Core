"""Integration tests require WS_CORE_TEST_DSN pointing to disposable PG16+ as admin."""
import os
from pathlib import Path
from uuid import uuid4

import psycopg
import pytest
from psycopg.rows import dict_row

from ws import core

DSN = os.getenv("WS_CORE_TEST_DSN")
owner = core.Actor("tester", ("*",), ("*",))


def op(id, **fields):
    return {"id": id, "namespace": "a", **fields}


@pytest.fixture
def db():
    if not DSN:
        pytest.skip("set WS_CORE_TEST_DSN for isolated PostgreSQL tests")
    sql = Path(__file__).parents[1] / "ws/sql"
    schema = (sql / "01_core.sql").read_text(encoding="utf-8-sig")
    erase = (sql / "06_erase.sql").read_text(encoding="utf-8-sig")
    with psycopg.connect(DSN, row_factory=dict_row) as c:
        c.execute(schema)
        c.execute(schema)
        c.execute(erase)
        c.execute(erase)
        c.commit()
        role = "core_" + uuid4().hex
        c.execute(f"CREATE ROLE {role}")
        c.execute(f"GRANT SELECT, INSERT ON ws_commits,ws_versions,ws_requests TO {role}")
        c.execute(f"GRANT SELECT ON ws_records TO {role}")
        c.execute(f"GRANT SELECT, UPDATE ON ws_clock TO {role}")
        c.execute(f"GRANT EXECUTE ON FUNCTION ws_erase_record(text,text,bigint) TO {role}")
        c.execute(f"GRANT EXECUTE ON FUNCTION ws_file_orphans(text[]) TO {role}")
        c.execute(f"SET LOCAL ROLE {role}")
        try:
            yield c
        finally:
            c.rollback()


def test_batch(db):
    first = core.snapshot(db, owner)
    ops = [op("x", expected=0, data=[{"x": None}], event_at="2024-01-03T00:00:00Z"),
           op("y", title="Тест")]
    result = core.commit(db, owner, ops, key="q")
    assert result == core.commit(db, owner, ops, key="q")
    with pytest.raises(core.CoreError, match="key_conflict"):
        core.commit(db, owner, [op("z")], key="q")
    with pytest.raises(core.CoreError, match="conflict"):
        core.commit(db, owner, [op("z"), op("x", expected=0)])
    assert core.read(db, owner, "z") is None
    assert core.snapshot(db, owner) == first + 1
    core.commit(db, owner, [op("x", op="delete", expected=1, provenance={"why": "test"})])
    assert core.read(db, owner, "x", at=first + 1) is None
    tombstone = core.read(db, owner, "x")
    assert tombstone["deleted"] and tombstone["body"] is None and tombstone["title"] is None
    assert tombstone["data"] == {} and tombstone["provenance"] == {}
    assert tombstone["version"] == 2 and tombstone["kind"] == "record"
    assert [r["id"] for r in core.search(db, owner)] == ["y"]
    history = core.history(db, owner, "x")
    assert [r["version"] for r in history] == [2] and history[0]["deleted"]
    assert db.execute("SELECT version,deleted FROM ws_versions WHERE id='x'").fetchall() == [
        {"version": 2, "deleted": True}]
    page = core.sync(db, owner, after=first, limit=1)
    assert page["seq"] == first + 1 and [r["id"] for r in page["items"]] == ["y"]
    tail = core.sync(db, owner, after=page["seq"])
    assert [r["id"] for r in tail["items"]] == ["x"] and tail["items"][0]["deleted"]
    assert tail["items"][0]["title"] is None and tail["items"][0]["data"] == {}
    with pytest.raises(core.CoreError, match="missing"):
        core.commit(db, owner, [op("x", expected=2, title="resurrected")])


def test_permissions(db):
    a = core.Actor("limited", ("a",), ("a",), ("x", "y"))
    core.commit(db, owner, [op("x"), op("z", namespace="b")])
    core.commit(db, owner, [op("x", source_id="x", target_id="z")])
    assert not core.search(db, a)
    assert core.read(db, a, "x") is None
    assert len(core.history(db, a, "x")) == 1
    assert core.sync(db, a, after=1)["items"][0]["revoked"]
    assert db.execute("SELECT id FROM ws_versions").fetchall() == [{"id": "x"}]
    for fields in ({"namespace": "b"}, {"source_id": "z"}, {"target_id": "z"}, {"sha256": "a"*64}):
        with pytest.raises(core.CoreError) as err:
            core.commit(db, a, [op("y", **fields)])
        assert err.value.status == 403
    with pytest.raises(core.CoreError, match="conflict"):
        core.commit(db, a, [op("x")])
    with pytest.raises(psycopg.errors.InsufficientPrivilege), db.transaction():
        db.execute("""INSERT INTO ws_versions(id,version,namespace,seq)
                      SELECT 'y',1,'b',seq FROM ws_clock""")


def test_serialization(db):
    with pytest.raises(psycopg.errors.InsufficientPrivilege), db.transaction():
        db.execute("UPDATE ws_clock SET seq=0")
    before = core.snapshot(db, owner)
    core.commit(db, owner, [op("one")])
    with psycopg.connect(DSN, row_factory=dict_row) as other:
        assert core.snapshot(other, owner) == before
        other.execute("SET LOCAL lock_timeout='150ms'")
        with pytest.raises(psycopg.errors.LockNotAvailable):
            core.commit(other, owner, [op("two")])
        other.rollback()


def test_import(db):
    role = db.execute("SELECT current_user AS name").fetchone()["name"]
    db.execute("RESET ROLE")
    db.execute("""INSERT INTO ws_commits(seq,created_at,actor)
                  VALUES(42,'2005-01-01 11:00:00+00','import')""")
    db.execute("""INSERT INTO ws_versions(id,version,namespace,seq,external_ids)
                  VALUES('old',1,'a',42,'{"source":"example"}')""")
    db.execute(f"SET LOCAL ROLE {role}")
    db.execute("SET LOCAL TIME ZONE 'UTC'")
    assert core.read(db, owner, "old")["created_at"] == "2005-01-01T11:00:00+00:00"
    assert core.commit(db, owner, [op("old", expected=1)])["seq"] == 43


def test_link_namespace(db):
    a = core.Actor("limited", ("a",), ("a",))
    core.commit(db, owner, [op("link", source_id="x", target_id="y"), op("x"), op("y", namespace="b")])
    assert core.read(db, owner, "link")["target_id"] == "y"
    assert core.read(db, a, "link") is None
    assert [r["id"] for r in core.search(db, a)] == ["x"]
    assert not core.history(db, a, "link")
    assert [r["id"] for r in core.sync(db, a)["items"]] == ["x"]
    assert db.execute("SELECT id FROM ws_records").fetchall() == [{"id": "x"}]
    with pytest.raises(core.CoreError, match="forbidden"):
        core.commit(db, a, [op("new", target_id="y")])


def test_link_visibility_transition(db):
    a = core.Actor("limited", ("a",), ("a",))
    start = core.commit(db, owner, [op("x"), op("y", namespace="b"), op("link", target_id="x")])
    hidden = core.commit(db, owner, [op("link", target_id="y", body="hidden")])
    core.commit(db, owner, [op("link", target_id="y", body="hidden again")])
    assert core.read(db, a, "link") is None
    assert core.read(db, a, "link", at=start["seq"])["target_id"] == "x"
    assert [r["id"] for r in core.search(db, a)] == ["x"]
    assert [r["version"] for r in core.history(db, a, "link")] == [1]
    restored = core.commit(db, owner, [op("link", target_id="x")])
    page = core.sync(db, a, namespace="a", after=start["seq"], limit=1)
    assert page == {"seq": hidden["seq"], "items": [
        dict(id="link", namespace="a", seq=hidden["seq"], version=2, deleted=True, revoked=True)]}
    page = core.sync(db, a, after=page["seq"])
    assert page["seq"] == restored["seq"]
    assert [r["version"] for r in page["items"]] == [4]


@pytest.mark.parametrize("ops", [[], [op("x"), op("x")], [op("x", expected=True)],
                                [op("x", valid_from="2025-01-01")], [op("x", seq=3)]])
def test_invalid(db, ops):
    with pytest.raises(core.CoreError):
        core.commit(db, owner, ops)


