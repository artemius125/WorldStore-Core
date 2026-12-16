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
