"""Synthetic disk failures in an isolated file store."""
import pytest
from fastapi import HTTPException

from ws import files


@pytest.fixture
def damaged(tmp_path, monkeypatch):
    monkeypatch.setenv("WS_FILES", str(tmp_path))
    digest = files.store([b"abc"])
    files.path_for(digest).write_bytes(b"xyz")
    return digest


def test_duplicate_checks_existing_bytes(damaged):
    with pytest.raises(HTTPException) as error:
        files.store([b"abc"])
    assert error.value.status_code == 500
    assert files.path_for(damaged).read_bytes() == b"xyz"


def test_download_checks_existing_bytes(damaged):
    with pytest.raises(HTTPException) as error:
        files.download(damaged)
    assert error.value.status_code == 500


def test_corrupt_file_does_not_create_new_version(qa_http):
    url = "/v3/files/integrity-example"
    params = {"namespace": "integrity"}
    first = qa_http.put(url, params=params, content=b"v1")
    path = files.path_for(first.json()["sha256"])
    path.write_bytes(b"xx")
    for response in (qa_http.get(url),
                     qa_http.put(url, params=dict(params, expected=1), content=b"v1")):
        assert response.status_code == 500
        assert response.json() == {"detail": "corrupt_blob"}
    assert qa_http.get("/v3/records/integrity-example").json()["version"] == 1


def test_restore_checks_previous_versions(restore_db):
    from infra.verify_files import verify_files
    from ws import core, db

    assert verify_files() == 0
    original = files.store([b"original"])
    path = files.path_for(original)
    replacement = files.store([b"replacement"])
    actor = core.Actor("test", ("demo",), ("demo",))
    with db.connect(admin=True) as conn:
        for version, digest in enumerate((original, replacement, replacement)):
            op = dict(id="sample", namespace="demo", expected=version, kind="file", sha256=digest)
            core.commit(conn, actor, [op], trusted_files=True)
    assert verify_files() == 2
    path.write_bytes(b"modified")
    with pytest.raises(RuntimeError, match="missing=0 corrupt=1"):
        verify_files()
    path.unlink()
    with pytest.raises(RuntimeError, match="missing=1 corrupt=0"):
        verify_files()


def test_rejected_upload_keeps_no_new_blob(qa_http):
    from hashlib import sha256
    url = "/v3/files/staged-upload"
    params = {"namespace": "staging", "key": "accepted-file"}
    first = qa_http.put(url, params=params, content=b"first")
    assert first.status_code == 200
    assert qa_http.put(url, params=params, content=b"first").json() == first.json()
    for key in ("accepted-file", "stale-version"):
        payload = key.encode()
        result = qa_http.put(url, params=dict(params, key=key), content=payload)
        assert result.status_code == 409
        assert not files.path_for(sha256(payload).hexdigest()).exists()
    assert qa_http.get(url).content == b"first"


def test_hard_delete_removes_versions_and_unreferenced_files(qa_http):
    from ws import db
    c = qa_http
    first = c.put("/v3/files/shared-doc", params={"namespace": "staging"}, content=b"alpha")
    assert first.status_code == 200, first.text
    alpha = first.json()["sha256"]
    keep = c.put("/v3/files/shared-keep", params={"namespace": "staging"}, content=b"alpha")
    assert keep.json()["sha256"] == alpha
    second = c.put("/v3/files/shared-doc", params={"namespace": "staging", "expected": 1},
                   content=b"beta")
    assert second.status_code == 200, second.text
    beta = second.json()["sha256"]
    seq = second.json()["seq"]
    deleted = c.post("/v3/commit", json={"ops": [{
        "id": "shared-doc", "namespace": "staging", "op": "delete", "expected": 2}],
        "key": "hard-delete-shared-doc"})
    assert deleted.status_code == 200, deleted.text
    # Idempotent retry returns the same tombstone response.
    assert c.post("/v3/commit", json={"ops": [{
        "id": "shared-doc", "namespace": "staging", "op": "delete", "expected": 2}],
        "key": "hard-delete-shared-doc"}).json() == deleted.json()
    assert files.path_for(beta).exists() is False
    assert files.path_for(alpha).exists() is True
    assert c.get("/v3/files/shared-doc").status_code == 404
    assert c.get("/v3/files/shared-keep").content == b"alpha"
    history = c.get("/v3/history/shared-doc").json()["items"]
    assert len(history) == 1 and history[0]["deleted"] and history[0]["sha256"] is None
    assert c.get("/v3/records/shared-doc", params={"at": seq}).status_code == 404
    with db.connect(admin=True) as conn:
        assert conn.execute("SELECT count(*) AS n FROM ws_versions WHERE id='shared-doc'"
                            ).fetchone()["n"] == 1
        assert conn.execute("SELECT count(*) AS n FROM ws_timeline WHERE id='shared-doc'"
                            ).fetchone()["n"] == 1
        if conn.execute("SELECT to_regclass('ws_embeddings') AS t").fetchone()["t"]:
            assert conn.execute("SELECT count(*) AS n FROM ws_embeddings WHERE id='shared-doc'"
                                ).fetchone()["n"] == 0
    # The shared blob is removed only after the last referencing record is deleted.
    done = c.post("/v3/commit", json={"ops": [{
        "id": "shared-keep", "namespace": "staging", "op": "delete", "expected": 1}]})
    assert done.status_code == 200, done.text
    assert files.path_for(alpha).exists() is False


def test_publication_failure_rolls_back(qa_http, monkeypatch):
    def fail(*args):
        raise OSError("synthetic disk failure")

    with monkeypatch.context() as patch:
        patch.setattr(files.os, "link", fail)
        with pytest.raises(OSError, match="synthetic disk failure"):
            qa_http.put("/v3/files/unpublished", params={"namespace": "staging"},
                        content=b"cannot publish")
    assert qa_http.get("/v3/records/unpublished").status_code == 404
