"""Exercise the external Journal client against the real ASGI app using synthetic data."""
import importlib.util
import json
import os
import secrets
from contextlib import closing
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest


def load_module(source):
    spec = importlib.util.spec_from_file_location(source.stem, source)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_bridge_round_trip(qa_http, tmp_path, monkeypatch):
    directory = os.getenv("WS_QA_JOURNAL_DIR")
    if not directory:
        pytest.skip("set WS_QA_JOURNAL_DIR to the trusted Journal server source directory")
    root = Path(directory)
    bridge = load_module(root / "worldstore_bridge.py")
    key = secrets.token_hex(32)
    config = tmp_path / "worldstore.json"
    config.write_text(json.dumps(dict(host="test.invalid", port=443, key=key)))
    digest_file = tmp_path / "journal.sha256"
    digest_file.write_text(sha256(key.encode()).hexdigest())
    monkeypatch.setenv("WS_JOURNAL_SHA256_FILE", str(digest_file))
    path = tmp_path / "journal.sqlite3"
    failure = None

    class Connection:
        """Only replace the wire. Keep Remote's methods, body, headers and status handling."""

        def __init__(self, host, port, **kwargs):
            assert (host, port) == ("test.invalid", 443)

        def request(self, method, url, body, headers):
            nonlocal failure
            assert url.startswith("/private/journal/")
            if method == "POST" and failure == "before":
                failure = None
                raise ConnectionResetError("before send")
            self.response = qa_http.request(method, url, content=body, headers=headers)
            if method == "POST" and failure == "after":
                assert self.response.status_code == 200
                failure = None
                raise ConnectionResetError("lost reply")

        def getresponse(self):
            return SimpleNamespace(status=self.response.status_code, read=self.response.read)

        def close(self):
            pass

    bridge.http = SimpleNamespace(client=SimpleNamespace(HTTPSConnection=Connection))
    bridge.ssl = SimpleNamespace(create_default_context=lambda cafile: None)

    def device():
        journal = load_module(root / "journal_server.py")
        remote = bridge.install(vars(journal), config)
        return journal, remote

    a, first = device()
    b, second = device()
    # The bridge expects restored areas. Bootstrap only through the HTTP protocol.
    identity = [str(uuid4()), str(uuid4())]
    for area, rows in [
        ("archive", {("sync_identity", identity[0]): identity}),
        ("memory", {("sqlite_sequence", "notes"): ["notes", 0]}),
    ]:
        assert first.request(area)["rev"] == "empty"
        rev = first.publish(area, "empty", {}, rows)
        assert first.request(area, rev) == {"rev": rev}
    assert b.archive_identity(path)["archive_id"] == identity[0]

    rid = str(uuid4())
    entry = dict(id=rid, created_at="2025-02-01T10:00:00Z", title="Тест", text="Набросок")
    failure = "before"
    with pytest.raises(ConnectionResetError, match="before send"):
        a.save_entry(path, entry)
    assert b.list_entries(path, 0) == []
    status, saved = a.save_entry(path, entry)
    assert status == 201 and saved["revision"] == 1
    assert b.list_entries(path, 0)[0]["text"] == entry["text"]
    old_rev, old_rows = second.load("archive")

    edited = dict(entry, base_revision=1, text="Уточнение")
    failure = "after"
    with pytest.raises(ConnectionResetError, match="lost reply"):
        a.save_entry(path, edited)
    with pytest.raises(OSError, match="status 409"):
        second.publish("archive", old_rev, old_rows, {**old_rows, ("categories", "x"): ["x", 0]})
    status, replay = a.save_entry(path, edited)
    assert status == 200 and replay["revision"] == 2
    assert replay["sequence"] == saved["sequence"] + 1
    status, conflict = b.save_entry(path, dict(edited, text="Устаревшая версия"))
    assert status == 409 and conflict["revision"] == 2
    delta = b.list_entries(path, saved["sequence"])
    assert [(r["id"], r["text"], r["revision"]) for r in delta] == [(rid, edited["text"], 2)]
    assert b.list_entries(path, replay["sequence"]) == []
    sync = b.complete_sync(path, dict(client="android", device="qa"))
    assert first.load("archive")[1][("sync_status", "android")] == [
        "android", "qa", sync["completed_at"]]
    assert ("categories", "x") not in first.load("archive")[1]

    memory = dict(title="Тест", summary="Сводка", model="qa", processed_at=entry["created_at"],
                  source_hash=sha256(edited["text"].encode()).hexdigest())
    assert a.save_memory(path, dict(id=rid, memory=memory))[0] == 200
    assert json.loads(second.load("memory")[1][("notes", rid)][2]) == memory
    assert first.derived() == (200, {"items": []})
    assert b.delete_entry(path, rid, expected=1)["revision"] == 2
    deleted = b.delete_entry(path, rid, expected=2)
    fresh, remote = device()
    tombstone, = fresh.list_entries(path, replay["sequence"])
    assert tombstone["deleted"] and tombstone["text"] == ""
    assert tombstone["sequence"] == deleted["sequence"]
    assert fresh.save_entry(path, edited)[0] == 410
    assert remote.load("memory")[1][("notes", rid)][2] == ""
    with closing(fresh.agent_connect(path)) as db, db:
        db.execute("DELETE FROM notes WHERE id=?", (rid,))
    assert ("notes", rid) not in first.load("memory")[1]
    assert not path.exists()
