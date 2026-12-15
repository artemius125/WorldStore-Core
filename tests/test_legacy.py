"""All credentials, payloads and IDs here are synthetic."""

import hashlib
import json
import os
import secrets
import uuid

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from ws.legacy import router
from ws.legacy_view import Invalid, Scope, matches
from ws.legacy_write import canonical, digest


def test_scope_is_closed():
    with pytest.raises(Invalid):
        Scope({"scope": {}, "role": "writer"})
    scope = Scope(
        {"scope": {"objects": ["o"], "properties": ["p"], "actions": ["commit"]}, "role": "writer"}
    )
    value = {"kind": "value", "subject": "o", "property": "p", "value": 0}
    scope.validate(value)
    for extra in (
        {"id": "o"},
        {"file": {}},
        {"expected": 2},
        {"provenance": []},
        {"subject": "other"},
        {"kind": "link", "target": "hidden"},
    ):
        with pytest.raises(Invalid):
            scope.validate({**value, **extra})
    assert scope.trim({"id": "o", "type_id": "t", "kind": "object", "provenance": [{}]}) == {
        "id": "o",
        "kind": "object",
    }
    assert scope.trim({"id": "p", "kind": "property", "successors": ["hidden"]})["successors"] == []
    assert digest([value], scope) != digest([value], Scope({"scope": None, "role": "writer"}))


def test_names():
    assert canonical([0.0, -0.0, 1.0, 1e-6, 1e-7]) == "[0,0,1,0.000001,1e-7]"
    r = {"name": "Ёж", "aliases": ["Два   слова"]}
    assert matches(r, {"nameAny": ["еж"]})
    assert matches(r, {"nameQuery": "два слова"})
    assert not matches(r, {"q": "еж"})


@pytest.fixture
def api(tmp_path, monkeypatch):
    prefix = uuid.uuid4().hex
    accounts = {}
    keys = {}
    for role in ["writer", "limited", "reader", "owner", "quiet"]:
        token = secrets.token_hex(32)
        keys[role] = {"Authorization": "Bearer " + token}
        if role == "owner":
            owner = tmp_path / "owner"
            owner.write_text(token)
            monkeypatch.setenv("WS_OWNER_TOKEN_FILE", str(owner))
            continue
        account = {"name": role + prefix, "role": "reader" if role == "reader" else "writer"}
        if role in ("limited", "quiet"):
            account["scope"] = {
                "objects": [prefix + "a", prefix + "b"],
                "properties": [prefix + "p", prefix + "l", prefix + "f"],
                "actions": ["search", "read", "commit", "history", "changes"]
                if role == "limited"
                else ["search", "read"],
            }
        accounts[hashlib.sha256(token.encode()).hexdigest()] = account
    source = tmp_path / "clients.json"
    source.write_text(json.dumps(accounts))
    monkeypatch.setenv("WS_CLIENTS_FILE", str(source))
    monkeypatch.setenv("WS_FILES", str(tmp_path / "files"))
    if os.getenv("WS_LEGACY_TEST_URL"):
        monkeypatch.setenv("DATABASE_URL", os.environ["WS_LEGACY_TEST_URL"])
    app = FastAPI()
    app.include_router(router)
    with TestClient(app) as client:
        client.headers.update(keys["writer"])
        yield client, keys, prefix


def test_auth(api):
    c, h, _ = api
    assert c.get("/v1/describe?guide=rules", headers=h["owner"]).json()["writable"]
    assert c.get("/v1/describe", headers=h["limited"]).json()["scope"]
    assert c.post("/v1/commits", headers=h["reader"], json={}).status_code == 403
    assert c.get("/v1/records", headers={"Authorization": "Bearer invalid"}).status_code == 401
    assert c.get("/v1/records/a/history", headers=h["quiet"]).status_code == 403
    assert c.get("/v1/records?type_id=t", headers=h["limited"]).status_code == 403


pg = pytest.mark.skipif(
    not os.getenv("WS_LEGACY_TEST_URL"), reason="needs disposable PostgreSQL + 01_core.sql"
)


@pytest.fixture
def seeded(api):
    c, h, x = api
    ops = [{"id": x + "t", "kind": "type", "name": "T"}]
    ops += [{"id": x + k, "kind": "object", "type_id": x + "t", "name": x + k} for k in "abc"]
    ops += [
        {"id": x + k, "kind": "property", "name": k, "format": f}
        for k, f in zip("plf", ["number", "link", "file"])
    ]
    ops += [
        {
            "id": x + "v",
            "kind": "value",
            "property": x + "p",
            "subject": x + "a",
            "value": 1.5,
            "layer": "fact",
            "external_id": "test:" + x,
        },
        {"id": x + "z", "kind": "link", "property": x + "l", "subject": x + "a", "target": x + "b"},
    ]
    body = {"key": x, "ops": ops}
    res = c.post("/v1/commits", json=body)
    assert res.status_code == 200, res.text
    result = res.json()
    assert [r["id"] for r in result["records"]] == [op["id"] for op in ops]
    assert result["records"][-1]["definition"] == result["seq"]
    assert c.post("/v1/commits", json=body).json() == {**result, "replayed": True}
    return c, h, x, result["seq"]


@pg
def test_scope_history_sync(seeded):
    c, h, x, n = seeded
    limited = h["limited"]
    url = "/v1/records/"
    assert c.get(url + x + "t", headers=limited).status_code == 404
    assert "type_id" not in c.get(url + x + "a", headers=limited).json()
    assert c.get(url + x + "a", params={"at": n}, headers=h["quiet"]).status_code == 403
    assert c.get("/v1/records?at=0", headers=h["quiet"]).status_code == 403
    page = c.get("/v1/records", params={"limit": 1, "view": "table"}, headers=limited).json()
    assert page["continueWith"]["afterId"] == page["next"]
    assert c.get("/v1/records", params=page["continueWith"], headers=limited).json()["items"]
    cursor = c.get("/v1/sync", headers=limited).json()["cursor"]
    op = {"id": x + "z", "expected": n, "target": x + "c"}
    assert c.post("/v1/commits", json={"key": "move", "ops": [op]}).status_code == 200
    assert c.post("/v1/commits", json={"key": "other", "ops": [op]}).status_code == 409
    assert c.get(url + x + "z", headers=limited).status_code == 404
    assert len(c.get(url + x + "z/history", headers=limited).json()["items"]) == 1
    assert (
        c.get("/v1/records", params={"relatedTo": x + "c"}, headers=limited).json()["items"] == []
    )
    assert (
        c.get(
            "/v1/records", params={"relatedTo": x + "b", "via": x + "l", "at": n}, headers=limited
        ).json()["items"][0]["id"]
        == x + "v"
    )
    for path in ["/v1/changes?after=" + str(n), "/v1/sync?cursor=" + cursor]:
        item = c.get(path, headers=limited).json()["items"][0]["records"][0]
        assert item["deleted"] and "target" not in item
    assert c.get("/v1/sync?cursor=" + cursor + "&layer=fact", headers=limited).status_code == 409
    delete = {"key": "del", "ops": [{"id": x + "v", "expected": n, "remove": True}]}
    assert c.post("/v1/commits", json=delete).json()["records"][0]["deleted"]
    assert c.post("/v1/commits", json=delete).json()["replayed"]
    assert c.get(url + x + "v", headers=limited).status_code == 404
    assert c.get(url + x + "v/history", headers=limited).json()["items"][-1]["deleted"]


@pg
def test_telemetry_and_upload(seeded):
    c, h, x, _ = seeded
    op = {"subject": x + "a", "property": x + "p", "kind": "value", "value": 42}
    body = {"key": x, "ops": [op]}
    assert c.post("/v1/commits", headers=h["limited"], json=body).status_code == 200
    assert c.post("/v1/commits", headers=h["limited"], json=body).json()["replayed"]
    up = "/v1/uploads"
    key = c.post(up + "?name=a.txt&size=3").json()["id"]
    path = up + "/" + key
    assert c.get(path, headers=h["owner"]).status_code == 404
    for _ in range(2):
        assert c.put(path + "?offset=0", content=b"abc").json()["offset"] == 3
    assert c.put(path + "?offset=0", content=b"bad").status_code == 409
    payload = {
        "key": "file",
        "ops": [
            {"kind": "value", "subject": x + "a", "property": x + "f", "file": {"upload": key}}
        ],
    }
    res = c.post("/v1/commits", json=payload).json()
    rid = res["records"][0]["id"]
    assert c.post("/v1/commits", json=payload).json()["replayed"]
    url = "/v1/records/" + rid
    assert c.get(url + "/file", headers=h["limited"]).status_code == 403
    assert c.get(url + "?includeFile=1").json()["file"]["base64"] == "YWJj"
    assert c.get(url + "/file", headers=h["owner"]).content == b"abc"
    ticket = c.post("/v1/download/" + rid).json()["url"]
    assert c.get(ticket).content == b"abc"
    assert c.get(ticket).status_code == 404
    assert c.get("/v1/stats").json()["files"] >= 1


@pg
def test_migrated_replay_and_journal_isolation(api):
    from ws import auth, core, db, migrate

    c, h, x = api
    writer = auth._authenticate(h["writer"]["Authorization"], True)
    owner = auth._authenticate(h["owner"]["Authorization"], True)
    assert writer["read"] == writer["write"] == ("legacy",)
    with db.transaction(owner) as conn:
        core.commit(
            conn,
            owner["actor"],
            [{"id": x + "private", "namespace": "journal", "kind": "object", "data": {"name": x}}],
        )
        seq = conn.execute("SELECT seq FROM ws_clock FOR UPDATE").fetchone()["seq"] + 1
        op = {"id": x, "kind": "type", "name": "Demo"}
        original = dict(
            **op,
            deleted=0,
            aliases="[]",
            source=writer["name"],
            seq=seq,
            recorded="2025-01-01T00:00:00.000Z",
        )
        hashed = hashlib.sha256(
            json.dumps([op], sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        info = {"source": writer["name"], "seq": seq, "request_key": "retry", "digest": hashed}
        migrated = migrate.legacy(original, info, 1)
        assert not migrated.pop("deleted")
        core.commit(conn, owner["actor"], [migrated])
    for role in ["writer", "owner"]:
        assert c.get("/v1/records/" + x + "private", headers=h[role]).status_code == 404
        assert not c.get("/v1/records", params={"nameQuery": x}, headers=h[role]).json()["items"]
    result = c.post("/v1/commits", json={"key": "retry", "ops": [op]}).json()
    assert result["seq"] == seq and result["replayed"]
    assert result["records"][0]["recorded"] == original["recorded"]
    assert (
        c.post(
            "/v1/commits", json={"key": "retry", "ops": [{**op, "name": "different"}]}
        ).status_code
        == 409
    )
    edit = {"key": "update-" + x, "ops": [{"id": x, "expected": seq, "name": "Updated"}]}
    assert c.post("/v1/commits", json=edit, headers=h["owner"]).status_code == 200
    assert c.get("/v1/records/" + x).json()["name"] == "Updated"
