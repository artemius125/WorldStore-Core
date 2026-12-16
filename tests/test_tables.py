import os
from contextlib import contextmanager
from uuid import uuid4

import psycopg
import pytest
from fastapi import HTTPException
from psycopg.rows import dict_row
from pydantic import ValidationError

from ws import core, search
from ws import tables as t


def test_validation():
    with pytest.raises(ValidationError):
        t.Column(name="x", type="boolean", unit="m")
    with pytest.raises(ValidationError):
        t.Table(
            id="t", namespace="n", title="", columns=[{"name": "x", "type": "text"}] * 2
        )
    for typ, value in [
        ("integer", True),
        ("boolean", 1),
        ("date", "2026-02-29"),
        ("datetime", "2020-01-01"),
        ("number", "1"),
    ]:
        with pytest.raises(HTTPException):
            t.Column(name="x", type=typ).normalize(value)
    assert t.Column(name="x", type="datetime").normalize(
        "2020-01-01T04:00:00+03:00"
    ) == ("2020-01-01T01:00:00.000000+00:00")
    for kind in ("ws.table", "ws.view", "ws.row"):
        with pytest.raises(HTTPException):
            t.validate_commit(None, None, [{"kind": kind}])
    for ns in ("journal", "legacy"):
        with pytest.raises(HTTPException):
            t._writable(ns)


def test_search_inputs():
    for args in [
        {},
        {"vector": [1]},
        {"vector": [0], "model": "x"},
        {"mode": "vector", "q": "x"},
        {"q": "x", "limit": 1001},
        {"model": "x", "vector": [float("inf")]},
    ]:
        with pytest.raises(ValidationError):
            search.Search(**args)


@pytest.fixture()
def db(monkeypatch):
    url = os.getenv("WS_TABLES_TEST_DSN")
    if not url:
        pytest.skip("set WS_TABLES_TEST_DSN to an initialized test database")
    with (
        psycopg.connect(url, row_factory=dict_row) as conn,
        conn.transaction(force_rollback=True),
    ):

        @contextmanager
        def tx(user):
            with conn.transaction():
                core.bind(conn, user["actor"])
                yield conn

        for module in (t, search):
            monkeypatch.setattr(module, "transaction", tx)
        ns = uuid4().hex
        actor = core.Actor(ns, (ns,), (ns,))
        core.bind(conn, actor)
        yield conn, ns, {"actor": actor}


def test_views_and_rights(db):
    conn, ns, user = db
    t.create_table(
        t.Table(
            id=ns,
            namespace=ns,
            title="t",
            columns=[
                {"name": "n", "type": "number", "unit": "kg", "required": True},
                {"name": "tag", "type": "text", "choices": ["a", "b"]},
                {"name": "ref", "type": "ref", "ref_kind": "ws.table"},
            ],
        ),
        user,
    )
    for n in [2, 5, 10]:
        t.save_row(
            ns, t.Row(id=ns + str(n), values={"n": n, "tag": "a", "ref": ns}), user
        )
    for vals in [
        {"ref": ns},
        {"tag": "z", "n": 1},
        {"ref": "missing", "n": 1},
        {"n": 1, "?": 2},
    ]:
        with pytest.raises(HTTPException):
            t.save_row(ns, t.Row(id=ns + "bad", values=vals), user)
    t.save_row(ns, t.Row(id=ns + "2", expected=1, values={"n": 3, "tag": "b"}), user)
    assert len(core.history(conn, user["actor"], ns + "2")) == 2
    with pytest.raises(core.CoreError):
        t.save_row(ns, t.Row(id=ns + "2", expected=1, values={"n": 8}), user)
    query = t.Query(
        group_by=["tag"],
        aggregates=[
            {"op": "sum", "column": "n", "alias": "total"},
            {"op": "avg", "column": "n", "alias": "mean"},
            {"op": "count", "alias": "rows"},
        ],
        sort=[{"column": "total", "desc": True}],
    )
    t.save_view(ns, t.View(id=ns + "v", query=query), user)
    req = t.RequestQuery(view_id=ns + "v")
    assert t.query_table(ns, req, user)["items"] == [
        {"tag": "a", "total": 15, "mean": 7.5, "rows": 2},
        {"tag": "b", "total": 3, "mean": 3, "rows": 1},
    ]
    subset = t.RequestQuery(
        filters=[
            {"column": "tag", "op": "contains", "value": "A"},
            {"column": "n", "op": "gt", "value": 3},
        ],
        sort=[{"column": "n", "desc": True}],
        offset=1,
    )
    assert [r["values"]["n"] for r in t.query_table(ns, subset, user)["items"]] == [5]
    limited = core.Actor("limited", (ns,), (), (ns, ns + "v", ns + "5"))
    assert t.query_table(ns, req, {"actor": limited})["items"] == [
        {"tag": "a", "total": 5, "mean": 5, "rows": 1}
    ]


def test_version_search(db):
    conn, ns, user = db
    actor = user["actor"]
    op = {
        "id": ns,
        "namespace": ns,
        "title": "Машинами running",
        "data": {"value": "alphabetical"},
    }
    core.commit(conn, actor, [op])
    for mode, q in [
        ("fts", "машина"),
        ("fts", "runs"),
        ("trigram", "alphabetica"),
        ("hybrid", "running"),
    ]:
        assert search.search(conn, search.Search(q=q, mode=mode))[0]["id"] == ns
    item = search.Embedding(id=ns, version=1, model="example", vector=[1, 0])
    vec = search.Search(mode="vector", model="example", vector=[1, 0])
    if conn.execute("SELECT to_regclass('ws_embeddings') AS tbl").fetchone()["tbl"]:
        search.store_embedding(item, user)
        assert search.search(conn, vec)[0]["score"] == pytest.approx(1)
        assert not search.search(conn, search.Search(model="example", vector=[1]))
        with pytest.raises(HTTPException) as exc:
            search.store_embedding(item, {"actor": core.Actor("read", (ns,), ())})
        assert exc.value.status_code == 403
    else:
        with pytest.raises(HTTPException) as exc:
            search.search(conn, vec)
        assert exc.value.status_code == 501
    core.commit(
        conn,
        actor,
        [
            {"id": ns + "other", "namespace": ns},
            dict(op, title="replacement", target_id=ns + "other", data={}),
        ],
    )
    if conn.execute("SELECT to_regclass('ws_embeddings') AS tbl").fetchone()["tbl"]:
        assert not search.search(conn, vec)
    assert not search.search(conn, search.Search(q="running"))
    core.bind(conn, core.Actor("limited", (ns,), (), (ns,)))
    assert not search.search(conn, search.Search(q="replacement"))
    assert not search.search(conn, search.Search(q="running"))


def test_search_candidates(db):
    conn, ns, user = db
    actor = user["actor"]
    target, link, gone, stale = [ns + key for key in ("target", "link", "gone", "stale")]
    ops = [dict(id=key, namespace=ns, title="quartzforest") for key in
           (target, link, gone, stale, ns)]
    ops[1]["target_id"] = target
    core.commit(conn, actor, ops)
    core.commit(conn, actor, [dict(id=gone, namespace=ns, op="delete"),
                              dict(id=stale, namespace=ns, title="replaced")])
    for mode in ("fts", "trigram", "hybrid"):
        req = search.Search(q="quartzforest", mode=mode)
        full = search.search(conn, req)
        assert [x["id"] for x in full] == sorted([target, link, ns])
        assert search.search(conn, search.Search(q=req.q, mode=mode, offset=1, limit=1)) == full[1:2]
        assert not search.search(conn, search.Search(q=req.q, mode=mode, kind="absent"))
    core.bind(conn, core.Actor("limited", (ns,), (), (ns, link, gone, stale)))
    for mode in ("fts", "trigram", "hybrid"):
        rows = conn.execute("SELECT * FROM ws_text_candidates(%s,%s)",
                            ("quartzforest", mode)).fetchall()
        assert rows == [{"rid": ns, "rev": 1}]
        assert [x["id"] for x in search.search(conn, search.Search(q="quartzforest", mode=mode))] == [ns]
    core.bind(conn, core.Actor("other", ("another",), ()))
    assert not conn.execute("SELECT * FROM ws_text_candidates('quartzforest','hybrid')").fetchall()


def test_hidden_reference(db):
    conn, ns, user = db
    actor = user["actor"]
    core.commit(conn, actor, [{"id": ns + "target", "namespace": ns}])
    t.create_table(
        t.Table(
            id=ns, namespace=ns, title="t", columns=[{"name": "ref", "type": "ref"}]
        ),
        user,
    )
    prior = t.save_row(ns, t.Row(id=ns + "row", values={}), user)
    t.save_row(
        ns,
        t.Row(
            id=ns + "row", expected=1, title="synthetic", values={"ref": ns + "target"}
        ),
        user,
    )
    with pytest.raises(core.CoreError):
        core.commit(conn, actor, [{"id": ns + "row", "namespace": ns, "kind": "other"}])
    limited = core.Actor("limited", (ns,), (), (ns, ns + "row"))
    assert not t.query_table(ns, t.RequestQuery(), {"actor": limited})["items"]
    delta = core.sync(conn, limited, after=prior["seq"])["items"]
    assert len(delta) == 1 and delta[0]["revoked"] and delta[0]["id"] == ns + "row"
    assert not search.search(conn, search.Search(q="synthetic"))
    assert not search.search(conn, search.Search(q="synthetic", namespace="different"))


def test_http_tables(qa_http):
    client = qa_http
    ns = uuid4().hex
    base = "/v3/tables"
    table = {
        "id": ns,
        "namespace": ns,
        "title": "Example",
        "columns": [{"name": "x", "type": "integer"}],
    }
    assert client.post(base, json=table).status_code == 200
    assert client.get(f"{base}/{ns}").json()["data"]["columns"][0]["name"] == "x"
    assert (
        client.post(
            "/v3/commit",
            json={"ops": [{"id": ns + "bad", "namespace": ns, "kind": "ws.row"}]},
        ).status_code
        == 422
    )
    for reserved in ("journal", "legacy"):
        assert (
            client.post(base, json=dict(table, namespace=reserved)).status_code == 403
        )
    row = {"id": ns + "row", "title": "testvalue", "values": {"x": 1}}
    assert client.post(f"{base}/{ns}/rows", json=row).status_code == 200
    assert client.post(f"{base}/{ns}/rows", json=row).status_code == 409
    assert client.post(f"{base}/{ns}/query", json={}).json()["items"][0]["values"] == {
        "x": 1
    }
    q = {"q": "testvalue", "namespace": ns, "kind": "ws.row"}
    assert client.post("/v3/search", json=q).json()["items"][0]["id"] == row["id"]
