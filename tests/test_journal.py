import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from ws import journal as j


def test_auth(tmp_path, monkeypatch):
    file = tmp_path / "key"
    token = "1" * 64
    file.write_text(j.digest(token))
    monkeypatch.setenv("WS_JOURNAL_SHA256_FILE", str(file))
    app = FastAPI()
    app.include_router(j.router)
    monkeypatch.setattr(j, "serve", lambda area, body, etag: {"rev": etag})
    with TestClient(app) as c:
        url = "/private/journal/archive"
        assert (
            c.get(url, headers={"Authorization": "Bearer " + token}).status_code == 403
        )
        c.headers.update({"Authorization": "Journal " + token})
        assert c.get(url, headers={"If-None-Match": "x"}).json() == {"rev": "x"}
        assert c.post(url, content=b"null").status_code == 400
        file.unlink()
        assert c.get(url).status_code == 403


@pytest.mark.parametrize("area", ["archive", "memory", "review", "derived"])
def test_owner_read_only(tmp_path, monkeypatch, area):
    owner = tmp_path / "owner.token"
    owner.write_text("a" * 64)
    monkeypatch.setenv("WS_OWNER_TOKEN_FILE", str(owner))
    key = tmp_path / "journal.sha256"
    key.write_text(j.digest("b" * 64))
    monkeypatch.setenv("WS_JOURNAL_SHA256_FILE", str(key))
    app = FastAPI()
    app.include_router(j.router)
    monkeypatch.setattr(j, "serve", lambda area, body, etag: {"items": []})
    url = "/private/journal/" + area

    async def non_owner(request):
        return {"owner": False}

    with TestClient(app) as c:
        c.headers.update({"Authorization": "Bearer " + "a" * 64})
        assert c.get(url).status_code == (200 if area in ("review", "derived") else 403)
        assert c.post(url, json={}).status_code == 403
        monkeypatch.setattr(j.auth, "principal", non_owner)
        assert c.get(url).status_code == 403
        c.headers.update({"Authorization": "Journal " + "b" * 64})
        assert c.get(url).status_code == 200
        assert c.post(url, json={}).status_code == 200


def test_revision():
    op = ["notes", "x", [1, "x", "text"]]
    result, ops = j.changes("memory", {"rev": "empty", "ops": [op, op]}, "empty", set())
    assert len(ops) == 2
    with pytest.raises(HTTPException) as e:
        j.changes("memory", {"rev": "empty", "ops": [op]}, result["rev"], set())
    assert e.value.status_code == 409
    for invalid in [True, 2**53, {}, 1.5]:
        with pytest.raises(HTTPException):
            j.changes(
                "memory",
                {"rev": "r", "ops": [["notes", "x", [invalid, "x", "text"]]]},
                "r",
                set(),
            )


def test_derived_visibility():
    row = [1, "x", "2020", "", "text", 1, None, None, "C", 0, 0, 1, "", 0, ""]
    src = j.sources([["entries", "x", row]])
    d = {
        "id": "x",
        "digest": src["x"]["digest"],
        "items": [{"layer": "operation", "name": "a", "description": "b"}],
    }
    prior = {}
    r, ops = j.review("review", {"decisions": [d, d]}, src, prior, [], 0)
    assert r == {"inserted": 1, "skipped": 1, "reviewed": 1}
    item = ops[0]["data"]
    assert item["item"]["status"] == "unknown"
    update = {"id": item["item"]["id"], "status": "done", "expected": 1}
    r, _ = j.review("derived", update, src, prior, [item], 1)
    assert r["item"]["seq"] == 2
    row[9] = 1
    hidden = j.sources([["entries", "x", row]])
    assert j.review("derived", None, hidden, prior, [item], 1)[0] == {"items": []}
    with pytest.raises(HTTPException) as e:
        j.review("derived", update, hidden, prior, [item], 1)
    assert e.value.status_code == 404
