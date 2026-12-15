import hashlib
import json
import os
import secrets
from uuid import uuid4

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from ws import auth, files


def test_cas(tmp_path, monkeypatch):
    monkeypatch.setenv("WS_FILES", str(tmp_path))
    monkeypatch.setenv("WS_MAX_FILE_BYTES", "5")
    digest = files.store([b"abc", b"de"])
    assert files.store([b"abcde"]) == digest == hashlib.sha256(b"abcde").hexdigest()
    assert files.path_for(digest).read_bytes() == b"abcde"
    with pytest.raises(HTTPException) as exc:
        files.store([b"abcdef"])
    assert exc.value.status_code == 413
    with pytest.raises(ValueError):
        files.path_for("../bad")


def test_legacy_restrictions(tmp_path, monkeypatch):
    clients = tmp_path / "clients.json"
    monkeypatch.setenv("WS_CLIENTS_FILE", str(clients))
    monkeypatch.setenv("WS_OWNER_TOKEN_FILE", str(tmp_path / "none"))
    token = secrets.token_hex(32)
    digest = hashlib.sha256(token.encode()).hexdigest()
    scope = dict(objects=["object"], properties=["property"], actions=["read"])
    for value in (scope, None, {}, {**scope, "actions":["admin"]}):
        clients.write_text(json.dumps({digest: dict(name="test", role="reader", scope=value)}))
        if value == scope:
            u = auth._authenticate("Bearer " + token, True)
            assert u["scope"] == scope and not u["write"] and not u["owner"]
        else:
            with pytest.raises(HTTPException):
                auth._authenticate("Bearer " + token, True)


@pytest.mark.skipif(os.getenv("WS_API_TEST") != "1", reason="needs disposable RLS database")
def test_http(tmp_path, monkeypatch):
    from ws.main import app
    owner = secrets.token_hex(32)
    owner_file = tmp_path / "owner.token"
    owner_file.write_text(owner)
    monkeypatch.setenv("WS_OWNER_TOKEN_FILE", str(owner_file))
    monkeypatch.setenv("WS_FILES", str(tmp_path / "files"))
    monkeypatch.setenv("WS_CLIENTS_FILE", str(tmp_path / "clients.json"))
    namespace, rid, hidden = (uuid4().hex for _ in range(3))
    admin = {"Authorization": "Bearer " + owner}
    with TestClient(app) as c:
        assert c.get("/health").status_code == 200
        assert c.get("/v3/me").status_code == 401
        for ns in ("*", "journal", "legacy"):
            assert c.post("/v3/tokens", headers=admin, json=dict(name="a", read=[ns], write=[ns])).status_code == 422
            assert c.post("/v3/commit", headers=admin, json={"ops":[dict(id=rid,namespace=ns)]}).status_code == 403
            assert c.put("/v3/files/" + rid, headers=admin, params={"namespace":ns}, content=b"a").status_code == 403
        grant = c.post("/v3/tokens", headers=admin, json=dict(
            name="test", read=[namespace], write=[namespace], ids=[rid])).json()
        key = {"Authorization": "Bearer " + grant["token"]}
        assert c.get("/v3/tokens", headers=key).status_code == 403
        assert c.get("/v3/tokens", headers=admin).status_code == 200
        op = dict(id=hidden, namespace=namespace, expected=0)
        assert c.post("/v3/commit", headers=key, json={"ops":[op]}).status_code == 403
        assert c.post("/v3/commit", headers=admin, json={"ops":[op]}).status_code == 200
        assert c.get("/v3/records/"+hidden, headers=key).status_code == 404
        upload = c.put("/v3/files/"+rid, headers=key, params={"namespace":namespace}, content=b"payload")
        assert upload.status_code == 200, upload.text
        assert c.get("/v3/files/"+rid, headers=key).content == b"payload"
        assert c.get("/v3/files/"+rid, headers=admin).content == b"payload"
        assert c.post("/v3/commit", headers=key, json={"ops":[{
            **op, "id":rid, "sha256":upload.json()["sha256"]}]}).status_code == 403
        for path in ("records", "history/"+rid, "sync", "timeline"):
            rows = c.get("/v3/"+path, headers=key).json()["items"]
            assert [r["id"] for r in rows] == [rid]
        assert c.get("/v3/snapshot", headers=key).json()["seq"] >= upload.json()["seq"]
        assert c.delete("/v3/tokens/"+grant["digest"], headers=admin).status_code == 204
        assert c.get("/v3/files/"+rid, headers=key).status_code == 401

        # An explicitly issued MCP token reads v1 data and writes only its own namespace.
        for ns in ("*", "journal"):
            assert c.post("/v3/tokens", headers=admin, json=dict(name="a", read=[ns])).status_code == 422
        grant = c.post("/v3/tokens", headers=admin, json=dict(
            name="mcp", read=["legacy", "main"], write=["main"])).json()
        mcp = {"Authorization": "Bearer " + grant["token"]}
        assert c.get("/v1/describe", headers=mcp).status_code == 401
        v1 = c.post("/v1/commits", headers=admin, json={
            "ops":[dict(kind="type", name="example")], "key":uuid4().hex})
        assert v1.status_code == 200, v1.text
        old_id = v1.json()["records"][0]["id"]
        assert c.get("/v3/records/"+old_id, headers=mcp).json()["namespace"] == "legacy"
        for ns in ("legacy", "journal"):
            assert c.post("/v3/commit", headers=mcp, json={
                "ops":[dict(id=old_id, namespace=ns)]}).status_code == 403
        new_id = uuid4().hex
        assert c.post("/v3/commit", headers=mcp, json={
            "ops":[dict(id=new_id, namespace="main")]}).status_code == 200
        assert c.get("/v3/records/"+new_id, headers=admin).status_code == 200
        assert c.delete("/v3/tokens/"+grant["digest"], headers=admin).status_code == 204



def test_commit_defaults_to_create_only(qa_http):
    rid = uuid4().hex
    record = dict(namespace="main", id=rid)
    path = "/v3/records/" + rid

    def commit(*ops):
        return qa_http.post("/v3/commit", json={"ops": ops})

    assert commit(dict(record, title="first")).status_code == 200
    other = dict(namespace="main", id=uuid4().hex)
    assert commit(other, dict(record, title="overwrite")).status_code == 409
    assert qa_http.get("/v3/records/" + other["id"]).status_code == 404
    assert commit(dict(record, op="delete")).status_code == 409
    assert qa_http.get(path).json()["title"] == "first"
    assert commit(dict(record, title="second", expected=1)).status_code == 200
    assert commit(dict(record, expected=1)).status_code == 409
    assert commit(dict(record, op="delete", expected=1)).status_code == 409
    assert qa_http.get(path).json()["title"] == "second"
    assert commit(dict(record, op="delete", expected=2)).status_code == 200
    assert qa_http.get(path).json()["deleted"] is True
