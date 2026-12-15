"""Run against an empty disposable PG16+ database with WS_TIMELINE_TEST_DSN."""
import os
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

import psycopg
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from psycopg.rows import dict_row

from ws import core, timeline


def client_for(actor):
    app = FastAPI()
    app.include_router(timeline.router)
    app.dependency_overrides[timeline.principal] = lambda: {"actor": actor}
    return TestClient(app)


@pytest.mark.parametrize("params", [
    {"at": 0, "known_at": "2025-01-01T00:00:00Z"},
    {"known_at": "2025-01-01T00:00:00"}, {"event_from": "1234567890"},
    {"valid_at": "2025-01-01"}, {"at": -1}, {"limit": 1001},
    {"event_from": "2025-03-01T00:00:00Z", "event_until": "2025-02-01T00:00:00Z"},
    {"kind": "x\0"}, {"after": "я" * 257},
])
def test_bad_query(params):
    with client_for(core.Actor("empty", (), ())) as client:
        assert client.get("/v3/timeline", params=params).status_code == 422


@pytest.fixture
def request_page(monkeypatch):
    dsn = os.getenv("WS_TIMELINE_TEST_DSN")
    if not dsn:
        pytest.skip("set WS_TIMELINE_TEST_DSN to an empty disposable PG16 database")
    with psycopg.connect(dsn, row_factory=dict_row) as conn:
        try:
            schema = Path(__file__).parents[1] / "ws/sql/01_core.sql"
            conn.execute(schema.read_text(encoding="utf-8-sig"))
            role = "timeline_" + uuid4().hex
            conn.execute(f"CREATE ROLE {role}")
            conn.execute(f"GRANT SELECT ON ws_commits,ws_versions,ws_clock TO {role}")
            for seq in range(1, 5):
                conn.execute("INSERT INTO ws_commits(seq,created_at,actor) VALUES (%s,%s,'seed')",
                             (seq, f"2025-01-0{seq}T00:00:00Z"))
            conn.execute("""
                INSERT INTO ws_versions(id,version,seq,namespace,kind,source_id,target_id,
                                        event_at,valid_from,valid_to,deleted) VALUES
                ('a',1,1,'n','entry',NULL,NULL,'2024-01-01Z','2024-01-01Z','2024-02-01Z',false),
                ('b',1,1,'n','entry',NULL,NULL,'2024-02-01Z',NULL,NULL,false),
                ('c',1,1,'n','link','a','b',NULL,NULL,NULL,false),
                ('d',1,2,'other','entry',NULL,NULL,NULL,NULL,NULL,false),
                ('a',2,3,'n','new',NULL,NULL,NULL,NULL,NULL,false),
                ('b',2,3,'n','entry',NULL,NULL,NULL,NULL,NULL,true),
                ('c',2,3,'n','link','a','d',NULL,NULL,NULL,false),
                ('e',1,4,'other','entry',NULL,NULL,NULL,NULL,NULL,false)
            """)
            conn.execute(f"SET LOCAL ROLE {role}")
            assert conn.execute("SELECT row_security_active('ws_versions') AS ok").fetchone()["ok"]

            @contextmanager
            def transaction(user):
                conn.execute("SELECT set_config('ws.ids','null',true)")
                core.bind(conn, user["actor"])
                yield conn

            monkeypatch.setattr(timeline, "transaction", transaction)

            def page(actor=core.Actor("reader", ("n",), ()), **params):
                with client_for(actor) as client:
                    result = client.get("/v3/timeline", params=params)
                    assert result.status_code == 200, result.text
                    return result.json()

            yield page
        finally:
            conn.rollback()


def ids(page):
    return [row["id"] for row in page["items"]]


def test_time_and_cursor(request_page):
    page = request_page
    assert page(known_at="2024-12-31T23:59:59Z") == {"snapshot": 0, "items": [], "next": None}
    first = page(known_at="2025-01-01T03:00:00+03:00", limit=1)
    assert first["snapshot"] == 1 and first["next"] == "a" and ids(first) == ["a"]
    rest = page(at=first["snapshot"], after=first["next"], limit=2)
    assert ids(rest) == ["b", "c"] and rest["next"] is None
    start, end = "2024-01-01T00:00:00Z", "2024-02-01T00:00:00Z"
    assert ids(page(at=1, event_from=start, event_until=end, valid_at=start)) == ["a"]
    assert ids(page(at=1, valid_at=end)) == ["b", "c"]
    assert ids(page(at=1, kind="link", source_id="a", target_id="b", namespace="n")) == ["c"]
    assert ids(page(at=1, namespace="n' OR true --")) == []


def test_rls_and_no_resurrection(request_page):
    page = request_page
    assert page(known_at="2025-01-02T00:00:00Z")["snapshot"] == 1
    assert page(known_at="2025-01-04T00:00:00Z")["snapshot"] == 3
    assert ids(page(at=999)) == ["a"]
    assert ids(page(kind="entry")) == []
    assert ids(page(event_from="2024-01-01T00:00:00Z")) == []
    assert ids(page(target_id="b")) == []
    assert ids(page(namespace="other")) == []
    limited = core.Actor("limited", ("*",), (), ("a", "c"))
    assert ids(page(limited, at=1)) == ["a"]
    assert ids(page(limited)) == ["a"]
    assert ids(page(core.Actor("all", ("*",), ()))) == ["a", "c", "d", "e"]
    assert page(core.Actor("none", (), ()), known_at="2026-01-01T00:00:00Z")["snapshot"] == 0
