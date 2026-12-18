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
    assert "/ui/app.js" in index.text and "/ui/app.css" in index.text
    assert "<script>" not in index.text and "style=" not in index.text
    csp = index.headers["content-security-policy"]
    assert "frame-ancestors 'none'" in csp
    assert "script-src 'self'" in csp and "style-src 'self'" in csp
    assert "unsafe-inline" not in csp and "unsafe-eval" not in csp
    assert "img-src 'self' data: blob:" in csp
    for name in ("app.js", "app.css", "favicon.svg", "secrets.js"):
        response = http.get("/ui/" + name)
        assert response.status_code == 200
        assert response.headers["cache-control"] == "no-store"
    assert http.get("/ui/favicon.svg").headers["content-type"].startswith("image/svg+xml")
    assert http.get("/ui/ui.py").status_code == 404
    assert http.get("/ui/%2e%2e%2fauth.py").status_code == 404
    assert http.post("/v3/ui/feed", json={}).status_code == 401
    assert http.get("/v3/ui/catalog").status_code == 401
    assert http.get("/v3/ui/records").status_code == 401
    assert http.get("/v3/ui/record/doc.demo").status_code == 401


def test_human_library_filters_ontology_instances(monkeypatch):
    from contextlib import contextmanager

    http = client()
    actor = {"actor": object()}
    http.app.dependency_overrides[ui.principal] = lambda: actor
    ontology_type = {
        "id": "ontology.type.document", "namespace": "ontology", "kind": "ontology.type",
        "data": {
            "name": "Document", "usage": "active", "storage_kind": "Document",
            "storage_namespace": "documents", "title_ru": "Документ",
        },
    }
    bank_type = {
        "id": "ontology.type.bank_expense_export", "namespace": "ontology", "kind": "ontology.type",
        "data": {
            "name": "BankExpenseExport", "usage": "active", "storage_kind": "BankExpenseExport",
            "storage_namespace": "documents", "title_ru": "Выгрузка банковских расходов",
        },
    }
    document = {
        "id": "doc.demo", "namespace": "documents", "kind": "Document", "seq": 10,
        "title": "Документ", "body": "Описание",
        "data": {
            "title_ru": "Паспорт", "doc_type_label": "Паспорт", "summary": "Краткое описание",
            "page_count": 2, "notes": "Заметка", "source_folder": "private/path",
            "ontology_version": "0.1",
            "fields": {
                "number": "0042", "issued_on": "2022-07-31", "insurer_phone": "8-800-1002-102",
                "sha256": "leaked", "source_folder": "hidden/path", "source_pages": [1, 2],
            },
            "attachments": [{
                "file_id": "doc.demo.scan.01", "title": "scan.png", "bytes": 123,
                "sha256": "a" * 64, "source_relative_path": "private/scan.png", "order": 1,
                "role": "scan",
            }, {
                "file_id": "doc.demo.scan.02", "bytes": 10, "order": 2,
                "role": "scan", "source_relative_path": "private/untitled.png",
            }],
        },
    }
    bank = {
        "id": "expense.demo", "namespace": "documents", "kind": "BankExpenseExport", "seq": 11,
        "title": "Выгрузка", "body": "CSV за год",
        "data": {
            "title_ru": "Выгрузка Сбер 2022", "bank": "Сбер", "year": 2022, "file_count": 1,
            "ontology_version": "0.1",
            "attachments": [{
                "file_id": "expense.demo.09", "title": "September.csv", "bytes": 50,
                "month": 9, "order": 1, "sha256": "b" * 64, "source_relative_path": "private/sep.csv",
            }],
        },
    }
    risky_type = {
        "id": "ontology.type.risky", "namespace": "ontology", "kind": "ontology.type",
        "data": {
            "name": "Risky", "usage": "active", "storage_kind": "link",
            "storage_namespace": "documents",
        },
    }
    other_namespace = {
        "id": "ontology.type.elsewhere", "namespace": "elsewhere", "kind": "ontology.type",
        "data": {
            "name": "Elsewhere", "usage": "active", "storage_kind": "Document",
            "storage_namespace": "documents",
        },
    }
    missing_namespace = {
        "id": "ontology.type.nospace", "namespace": "ontology", "kind": "ontology.type",
        "data": {"name": "NoSpace", "usage": "active", "storage_kind": "Document"},
    }
    duplicate_a = {
        "id": "ontology.type.dup_a", "namespace": "ontology", "kind": "ontology.type",
        "data": {"name": "Duplicate", "usage": "active", "storage_kind": "Foo", "storage_namespace": "documents"},
    }
    duplicate_b = {
        "id": "ontology.type.dup_b", "namespace": "ontology", "kind": "ontology.type",
        "data": {"name": "Duplicate", "usage": "active", "storage_kind": "Bar", "storage_namespace": "documents"},
    }
    hidden = [
        {"id": "link.demo", "namespace": "documents", "kind": "link", "seq": 12, "data": {}},
        {"id": "file.demo", "namespace": "documents", "kind": "file", "seq": 13, "data": {}},
        {"id": "journal.demo", "namespace": "journal", "kind": "journal.source", "seq": 14, "data": {}},
        {"id": "legacy.demo", "namespace": "legacy", "kind": "note", "seq": 15, "data": {}},
    ]

    def fake_search(conn, actor_, *, namespace=None, kind=None, limit=100, after=""):
        rows = {
            "ontology.type": [
                ontology_type, bank_type, risky_type, other_namespace,
                missing_namespace, duplicate_a, duplicate_b,
            ],
            "Document": [document],
            "BankExpenseExport": [bank],
            "link": hidden[:1],
            "file": hidden[1:2],
        }.get(kind, [])
        if namespace is not None:
            rows = [row for row in rows if row["namespace"] == namespace]
        return [row for row in rows if not after or row["id"] > after][:limit]

    @contextmanager
    def transaction(user):
        assert user is actor
        yield object()

    monkeypatch.setattr(ui.core, "search", fake_search)
    monkeypatch.setattr(ui, "transaction", transaction)
    catalog = http.get("/v3/ui/catalog").json()["sections"]
    assert [(item["key"], item["title"], item["count"]) for item in catalog] == [
        ("Document", "Документы", 1), ("BankExpenseExport", "Банковские выгрузки", 1),
    ]
    response = http.get("/v3/ui/records", params={"type": "Document"}).json()
    assert [item["title"] for item in response["items"]] == ["Паспорт"]
    item = response["items"][0]
    assert item["layout"] == "document" and item["fields"]["number"] == "0042"
    assert "sha256" not in item["fields"] and "source_folder" not in item["fields"]
    assert "source_pages" not in item["fields"]
    assert item["attachments"] == [
        {"id": "doc.demo.scan.01", "title": "scan.png", "bytes": 123, "order": 1},
        {"id": "doc.demo.scan.02", "title": "Файл", "bytes": 10, "order": 2},
    ]
    text = str(response)
    for leaked in ("sha256", "private/scan.png", "private/untitled.png", "source_folder", "role", "leaked"):
        assert leaked not in text
    found = http.get("/v3/ui/records", params={"q": "31.07.2022"}).json()["items"]
    assert [item["ref"] for item in found] == ["doc.demo"]
    found_by_phone = http.get("/v3/ui/records", params={"q": "88001002102"}).json()["items"]
    assert [item["ref"] for item in found_by_phone] == ["doc.demo"]
    found_bank = http.get("/v3/ui/records", params={"q": "сбер 2022"}).json()["items"]
    assert [item["ref"] for item in found_bank] == ["expense.demo"]
    assert http.get("/v3/ui/records", params={"q": "leaked"}).json()["items"] == []
    assert http.get("/v3/ui/records", params={"type": "Missing"}).status_code == 404
    assert http.get("/v3/ui/records", params={"type": "Risky"}).status_code == 404
    for hidden_type in ("Elsewhere", "NoSpace", "Duplicate"):
        assert http.get("/v3/ui/records", params={"type": hidden_type}).status_code == 404
        assert all(section["key"] != hidden_type for section in catalog)
    assert all(item["ref"] not in {"link.demo", "file.demo", "journal.demo", "legacy.demo"}
               for item in http.get("/v3/ui/records").json()["items"])
    monkeypatch.setattr(ui, "core", ui.core)
    def fake_read(conn, actor_, ref):
        return {"doc.demo": document, "link.demo": hidden[0]}.get(ref)
    monkeypatch.setattr(ui.core, "read", fake_read)
    assert http.get("/v3/ui/record/link.demo").status_code == 404
    one = http.get("/v3/ui/record/doc.demo")
    assert one.status_code == 200 and one.json()["item"]["title"] == "Паспорт"
    assert http.get("/v3/ui/record/missing").status_code == 404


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
