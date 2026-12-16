import hashlib
import json

from infra import integrity
from ws import db, files


def test_resume(tmp_path, monkeypatch):
    monkeypatch.setenv("WS_FILES", str(tmp_path / "files"))
    good, missing, corrupt, unused = [files.store([bytes([i])]) for i in range(4)]
    files.path_for(missing).unlink()
    files.path_for(corrupt).write_bytes(b"!")

    def snapshot(conn, cache, state):
        for digest in (good, missing, corrupt):
            integrity.register(cache, state, digest, digest == good)
        integrity.register(cache, state, good, False)
        state["phase"] = "disk"

    monkeypatch.setattr(integrity, "snapshot", snapshot)
    checkpoint = tmp_path / "checkpoint.sqlite"
    for i in range(3):
        report = integrity.run(None, checkpoint, max_files=1)
        assert report["checked"] == i + 1
        assert report["complete"] == (i == 2)
        assert all(key not in json.dumps(report) for key in (good, unused, "cursor"))
    assert report["total"] == 3
    assert report["missing"] == report["corrupt"] == 1
    assert report["history_bytes"] == report["current_bytes"] == report["unlinked_bytes"] == 1
    assert files.matches(files.path_for(unused), unused)

    def unexpected(*args):
        raise AssertionError("completed scan ran early")

    monkeypatch.setattr(integrity, "snapshot", unexpected)
    assert integrity.run(None, checkpoint)["last_complete"] == report["last_complete"]
    monkeypatch.setattr(integrity, "snapshot", snapshot)
    resumed = integrity.run(None, checkpoint, max_files=1, interval=0)
    assert resumed["last_failed"] and resumed["checked"] == 1


def test_large_inventory(tmp_path, monkeypatch):
    monkeypatch.setenv("WS_FILES", str(tmp_path / "files"))

    def snapshot(conn, cache, state):
        for i in range(20_001):
            integrity.register(cache, state, f"{i:064x}", False)
        state["phase"] = "disk"

    monkeypatch.setattr(integrity, "snapshot", snapshot)
    monkeypatch.setattr(integrity, "inspect_blob", lambda state, digest, live: 0)
    for step in range(5):
        result = integrity.run(None, tmp_path / "large.sqlite")
        assert result["total"] == 20_001
        assert result["checked"] == min((step + 1) * 4096, 20_001)
        assert result["complete"] == (step == 4)


def test_history(restore_db, tmp_path, monkeypatch):
    monkeypatch.setattr(integrity, "PAGE", 1)
    old, live, unused = [files.store([bytes([i])]) for i in range(3)]
    missing = hashlib.sha256(b"missing").hexdigest()
    with db.connect(admin=True) as conn:
        for i, digest in enumerate((old, missing, live), 1):
            conn.execute("INSERT INTO ws_commits(seq,actor) VALUES(%s,'test')", (i,))
            conn.execute("""INSERT INTO ws_versions(id,version,seq,namespace,kind,sha256)
                            VALUES('doc',%s,%s,'demo','file',%s)""", (i, i, digest))
        conn.execute("DELETE FROM ws_timeline WHERE version=2")
    with db.connect(admin=True) as conn:
        report = integrity.run(conn, tmp_path / "checkpoint.sqlite")
    assert report["complete"] and report["checked"] == 3
    assert report["missing"] == report["db_errors"] == report["errors"] == 1
    assert report["current_bytes"] == report["history_bytes"] == report["unlinked_bytes"] == 1
