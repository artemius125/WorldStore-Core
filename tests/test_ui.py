"""UI smoke tests. No network, server credentials or database needed."""
from contextlib import contextmanager

from fastapi import FastAPI
from fastapi.testclient import TestClient

from ws import ui


def client():
    app = FastAPI()
    app.include_router(ui.router)
    return TestClient(app)


def test_ui_static():
    http = client()
    panel = http.get("/admin")
    assert panel.status_code == 200 and 'data-admin' in panel.text
    assert "secrets.js" not in panel.text
    assert panel.headers["cache-control"] == "no-store"
    assert "frame-ancestors 'none'" in panel.headers["content-security-policy"]
    index = http.get("/")
    assert index.status_code == 200 and 'lang="ru"' in index.text
    assert "frame-ancestors 'none'" in index.headers["content-security-policy"]
    for name in ("app.js", "app.css", "secrets.js"):
        response = http.get("/ui/" + name)
        assert response.status_code == 200
        assert response.headers["cache-control"] == "no-store"
    assert http.get("/ui/ui.py").status_code == 404
    assert http.get("/ui/%2e%2e%2fauth.py").status_code == 404
    assert http.post("/v3/ui/feed", json={}).status_code == 401


def test_ui_feed(monkeypatch):
    http = client()
    actor = object()
    http.app.dependency_overrides[ui.principal] = lambda: actor
    calls = []

    class Connection:
        def execute(self, query, args):
            calls.append((query, args))
            return self

        def fetchall(self):
            return [{"id": "test"}]

    @contextmanager
    def transaction(user):
        assert user is actor
        yield Connection()

    monkeypatch.setattr(ui, "transaction", transaction)
    assert http.post("/v3/ui/feed", json={"offset": -1}).status_code == 422
    response = http.post("/v3/ui/feed", json={
        "namespace": "x'y", "related": "abc", "kind": "note", "offset": 40,
    })
    assert response.json() == {"items": [{"id": "test"}]}
    [(query, args)] = calls
    assert "x'y" not in query and "namespace <> 'journal'" in query
    assert args == ["x'y", "note", "abc", "abc", 40]
