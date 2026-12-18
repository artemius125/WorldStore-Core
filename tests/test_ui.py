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
    panel = http.get("/admin", follow_redirects=False)
    assert panel.status_code == 303
    assert panel.headers["location"] == "/?page=state"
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


def test_summary_scope(tmp_path, monkeypatch):
    from ws import admin
    import json
    monkeypatch.setenv("WS_PRIVATE_DIR", str(tmp_path))
    monkeypatch.setenv("WS_FILES", str(tmp_path / "files"))
    app = FastAPI()
    app.include_router(admin.router)
    http = TestClient(app, base_url="https://testserver", headers={"X-WorldStore": "admin"},
                      client=("127.0.0.1", 42000))
    url = "/v3/admin/summary"
    assert not http.get(url).json()["enabled"]
    (tmp_path / "monitor.network").write_text("127.0.0.0/8")
    (tmp_path / "monitor.json").write_text(json.dumps({"timestamp": 1, "secret": "hidden"}))
    result = http.get(url).json()
    assert result["enabled"] and result["product"] is None and "secret" not in str(result)
    assert not http.get(url, headers={"Sec-Fetch-Site":"cross-site"}).json()["enabled"]
    (tmp_path / "monitor.network").write_text("127.0.0.2/32")
    assert not http.get(url, headers={"X-Forwarded-For":"127.0.0.2"}).json()["enabled"]

    import time
    (tmp_path / "monitor.network").write_text("127.0.0.0/8")
    (tmp_path / "monitor.json").write_text(json.dumps({"timestamp": int(time.time()), "ram": 123, "secret": "hidden"}))
    result = http.get(url).json()
    assert result["product"]["ram"] == 123 and "secret" not in str(result)
    assert "events" not in result and "seq" not in result
    assert 0 <= result["disk_used"] <= result["disk_total"] - result["disk_free"]


def test_event_rotation(tmp_path, monkeypatch):
    from ws import monitor
    monkeypatch.setenv("WS_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(monitor, "MAX_LOG", 128)
    for i in range(50):
        assert monitor.record("slow", 200, i)
    assert not monitor.record("unknown")
    assert len(list(tmp_path.iterdir())) == 2
    assert monitor.recent_events()[0][1:] == ["slow", 200, 49]
    assert all(x.stat().st_size <= 132 for x in tmp_path.iterdir())


def test_monitor_cpu_and_peak(monkeypatch):
    from infra import monitor
    monkeypatch.setattr(monitor.os, "sysconf", lambda _: 100, raising=False)
    history = [dict(timestamp=1, ram=130, ticks=100, idle=50, usage=1000, groups=[1, 2])]
    now = dict(timestamp=61, api_ram=70, db_ram=30, ticks=12100, idle=9050, usage=12001000, groups=[1, 2])
    monitor.summarize(now, history)
    assert (now["cpu"], now["host_cpu"], now["peak"], now["ram"]) == (10, 25, 130, 100)
