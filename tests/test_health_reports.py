"""Owner-only reports and bounded trend estimates on synthetic inputs."""
import json
import time

from infra.monitor import DAY, growth
from ws import monitor


def test_volume_and_project_trends_are_independent():
    rows = []
    for day in range(40):
        now = dict(disk_at=(100 + day) * DAY, pg_disk=1000 + day, data_disk=500, cpu=2.1, ram=20)
        result = growth(now, rows, 1000 - 10 * day)
        if day < 6:
            assert result["days_left"] is None
        rows = result["history"]
    assert len(rows) == 31
    assert result["daily"] == 1 and result["monthly"] == 30
    assert result["days_left"] == 61
    now["disk_at"] += 900
    assert len(growth(now, rows, 610)["history"]) == 31
    assert growth(now, [], 0)["days_left"] is None
    assert growth(now, [{"bad": True}], 1)["daily"] is None
    assert growth(now, rows, 100000)["days_left"] is None


def test_sanitized_reports_and_events(tmp_path, monkeypatch):
    monkeypatch.setenv("WS_PRIVATE_DIR", str(tmp_path))
    monkeypatch.setenv("WS_DATA_DIR", str(tmp_path))
    data = dict(timestamp=int(time.time()) - 200, state="warning", secret="private",
                issues=["api_down", "private"], events=[[1, "private"], [2, "restart_done"]])
    file = tmp_path / "watchdog.json"
    file.write_text(json.dumps(data))
    result = monitor.report("watchdog")
    assert result["stale"] and result["issues"] == ["api_down"]
    assert "private" not in str(result) and result["events"] == [[2, "restart_done"]]
    file.write_text("{")
    assert monitor.report("watchdog") is None
    for component in ("private", "tokens"):
        monitor.record("issued", 201, 4, component)
    rows = monitor.recent_events()
    assert rows[0][1:] == ["issued", 201, 4, "tokens"]
    assert rows[1][1:] == ["issued", 201, 4]


def test_admin_health(qa_http, tmp_path, monkeypatch):
    monkeypatch.setenv("WS_DATA_DIR", str(tmp_path))
    ts = int(time.time())
    monkeypatch.setattr(monitor, "private", lambda key: tmp_path / key)
    for name, payload in {
        "integrity": dict(checked=1, total=2, errors=0, missing=1, corrupt=0, complete=False),
        "growth": dict(history=[], days_left=9),
        "watchdog": dict(issues=["integrity_failed"], state="critical", events=[]),
    }.items():
        (tmp_path / (name + ".json")).write_text(json.dumps(dict(timestamp=ts, **payload)))
    token = qa_http.post("/v3/tokens", json={"name": "synthetic", "read": ["demo"]}).json()
    assert qa_http.delete("/v3/tokens/" + token["digest"]).status_code == 204
    result = qa_http.get("/v3/admin/status").json()
    assert result["integrity"]["missing"] == 1 and result["growth"]["days_left"] == 9
    assert result["watchdog"]["state"] == "critical"
    assert [r[1] for r in result["events"]][:2] == ["revoked", "issued"]
    assert token["digest"] not in str(result)
    assert "watchdog" not in qa_http.get("/v3/admin/summary").json()
