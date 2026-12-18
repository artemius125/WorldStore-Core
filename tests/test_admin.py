def test_admin_browser_session(qa_http, monkeypatch):
    from ws import admin
    from fastapi.testclient import TestClient

    url = "/v3/admin/session"
    headers = {"X-WorldStore": "admin"}
    reader = qa_http.post("/v3/tokens", json={"name": "reader", "read": ["demo"]}).json()
    browser = TestClient(qa_http.app, base_url="https://testserver", headers=headers)
    owner = {"Authorization": qa_http.headers["Authorization"]}
    assert qa_http.post(url, headers=headers).status_code == 403
    assert browser.post(url, headers={"Authorization": "Bearer " + reader["token"]}).status_code == 403
    result = browser.post(url, headers=owner)
    assert result.status_code == 204
    cookie = result.headers["set-cookie"].lower()
    assert all(x in cookie for x in ("secure", "httponly", "samesite=strict", "path=/v3/admin/"))
    assert owner["Authorization"].split()[1] not in result.headers["set-cookie"]
    assert browser.get("/v3/admin/status").status_code == 200
    assert browser.get("/v3/admin/storage").status_code == 200
    assert browser.get("/v3/me").status_code == 401
    assert browser.get("/v3/records").status_code == 401
    assert browser.get("/v3/admin/status", headers={"X-WorldStore": "ui"}).status_code == 401
    assert browser.get("/v3/admin/status", headers={"Authorization": "Bearer " + reader["token"]}).status_code == 403
    saved = browser.cookies.get(admin.COOKIE)
    assert browser.delete(url).status_code == 204
    assert browser.get("/v3/admin/status", headers={"cookie": admin.COOKIE+"="+saved}).status_code == 401
    assert browser.post(url, headers=owner).status_code == 204
    with monkeypatch.context() as m:
        m.setattr(admin, "monotonic", lambda: 10**12)
        assert browser.get("/v3/admin/status").status_code == 401
    assert browser.post(url, headers=owner).status_code == 204
    monkeypatch.setenv("WS_OWNER_TOKEN_FILE", "missing-test-key")
    assert browser.get("/v3/admin/status").status_code == 401


def test_owner_status(qa_http):
    client = qa_http
    reader = client.post("/v3/tokens", json={"name": "reader", "read": ["demo"]}).json()
    for url in ("/v3/admin/status", "/v3/admin/storage"):
        assert client.get(url, headers={"Authorization": ""}).status_code == 401
        headers = {"Authorization": "Bearer " + reader["token"]}
        assert client.get(url, headers=headers).status_code == 403
    response = client.get("/v3/admin/status")
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    data = response.json()
    assert data["db_bytes"] > 0 and data["rls"]
    assert data["disk_total"] >= data["disk_free"] > 0
    assert data["seq"] == client.get("/v3/snapshot").json()["seq"]
    assert isinstance(data["metrics_history"], list) and len(data["metrics_history"]) >= 1
    assert "timestamp" in data["metrics_history"][0]
    assert isinstance(data["records_by_kind"], list) and isinstance(data["records_truncated"], bool)


def test_storage_history(qa_http):
    from ws import files

    url = "/v3/files/admin-demo"
    for version, payload in enumerate((b"old-demo", b"new-demo", b"new-demo")):
        response = qa_http.put(url, params={"namespace": "demo", "expected": version}, content=payload)
        assert response.status_code == 200
    files.store([b"unlinked"])
    result = qa_http.get("/v3/admin/storage")
    assert result.status_code == 200
    assert "admin-demo" not in result.text and response.json()["sha256"] not in result.text
    data = result.json()
    assert data["history_bytes"] == 8
    assert data["current_bytes"] == 8
    assert data["unlinked_bytes"] == 8
    assert data["files"] == 3
    files.path_for(response.json()["sha256"]).unlink()
    assert qa_http.get("/v3/admin/storage").json()["missing"] >= 1


def test_metric_history_is_bounded_throttled_and_sanitized(monkeypatch):
    from collections import deque
    from ws import admin

    monkeypatch.setattr(admin, "metric_history", deque(maxlen=2))
    monkeypatch.setattr(admin, "metric_last", None)
    monkeypatch.setattr(admin.time, "time", lambda: 1000.0)
    sample = dict(product=dict(cpu=12.5, host_cpu=20, ram=300, api_ram=100, db_ram=200,
                               pg_disk=10, data_disk=20), disk_used=50, disk_free=950, disk_total=1000,
                  db_ms=4, p95_ms=8, errors=0, requests=7, secret="hidden")
    first = admin.record_metrics(sample)
    assert len(first) == 1 and first[0]["cpu"] == 12.5 and first[0]["disk_used"] == 50
    assert first[0]["timestamp"] == 1000 and first[0]["pg_disk"] == 10
    assert "secret" not in str(first)
    monkeypatch.setattr(admin.time, "time", lambda: 1004.9)
    assert len(admin.record_metrics(sample)) == 1
    monkeypatch.setattr(admin.time, "time", lambda: 1005.1)
    admin.record_metrics({**sample, "errors": 2})
    monkeypatch.setattr(admin.time, "time", lambda: 1011.0)
    last = admin.record_metrics({**sample, "errors": 3})
    assert len(last) == 2 and last[-1]["errors"] == 3 and last[0]["errors"] == 2
    assert [row["errors"] for row in last] == [2, 3]


def test_recent_timer_window(monkeypatch):
    from collections import deque
    from ws import admin

    monkeypatch.setattr(admin, "samples", deque(maxlen=200))
    assert admin.recent()["p95_ms"] is None
    admin.observe(999, 500)
    for ms in range(1, 201):
        admin.observe(ms, 503 if ms == 10 else 200)
    assert admin.recent() == dict(requests=200, errors=1, p95_ms=190)


def test_feed_boundary_and_sparse_history(qa_http):
    c = qa_http
    ops = [dict(id=f"recent-{n:03}", namespace="recent") for n in range(90)]
    assert c.post("/v3/commit", json={"ops": ops}).status_code == 200
    token = c.post("/v3/tokens", json={"name": "reader", "read": ["recent"]}).json()["token"]
    headers = {"Authorization": "Bearer " + token}

    def page(offset):
        result = c.post("/v3/ui/feed", json={"offset": offset}, headers=headers)
        return [r["id"] for r in result.json()["items"]]

    ids = [op["id"] for op in ops]
    assert page(0) + page(40) == ids[:80]
    deletes = [dict(op, op="delete", expected=1) for op in ops[:65]]
    assert c.post("/v3/commit", json={"ops": deletes}).status_code == 200
    assert page(0) == ids[65:]
