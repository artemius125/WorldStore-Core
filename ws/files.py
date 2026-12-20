"""Immutable content-addressed blobs. Access is always via a record."""
import hashlib
import os
import re
import tempfile
from contextlib import contextmanager
from pathlib import Path
from typing import Iterable

import anyio
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import FileResponse

from ws import core
from ws.auth import RESERVED, principal, _authenticate
from ws.db import transaction

router = APIRouter()


def root():
    return Path(os.getenv("WS_FILES") or Path(os.getenv("WS_DATA_DIR", "/data")) / "files")


def path_for(sha256: str) -> Path:
    if not re.fullmatch("[0-9a-f]{64}", sha256):
        raise ValueError("Invalid SHA-256")
    return root() / sha256[:2] / sha256


def matches(path: Path, sha256: str) -> bool:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest() == sha256


def store(chunks: Iterable[bytes]) -> str:
    with staged(chunks) as (digest, publish):
        publish()
        return digest


@contextmanager
def staged(chunks: Iterable[bytes]):
    directory = root()
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    maximum = int(os.getenv("WS_MAX_FILE_BYTES", "1073741824"))
    digest = hashlib.sha256()
    size = 0
    temp = tempfile.NamedTemporaryFile(dir=directory, delete=False)
    try:
        with temp:
            for chunk in chunks:
                size += len(chunk)
                if size > maximum:
                    raise HTTPException(413, "file_too_large")
                digest.update(chunk)
                temp.write(chunk)
            temp.flush()
            os.fsync(temp.fileno())
        target = path_for(digest.hexdigest())

        def verify():
            if target.stat().st_size != size or not matches(target, digest.hexdigest()):
                raise HTTPException(500, "corrupt_blob")

        # Verify immutable duplicates before taking the database write lock.
        existing = target.exists()
        if existing:
            verify()

        def publish():
            if not existing:
                target.parent.mkdir(mode=0o700, exist_ok=True)
                try:
                    os.link(temp.name, target)
                except FileExistsError:
                    verify()
            elif not target.is_file():
                raise HTTPException(500, "file_missing")
            if os.name == "posix":
                for folder in (target.parent, directory):
                    fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY)
                    try:
                        os.fsync(fd)
                    finally:
                        os.close(fd)

        yield digest.hexdigest(), publish
    finally:
        Path(temp.name).unlink(missing_ok=True)


def remove_unreferenced(shas):
    """Delete blobs whose erase commit succeeded and which no version references now."""
    candidates = sorted({s for s in shas if isinstance(s, str) and re.fullmatch("[0-9a-f]{64}", s)})
    if not candidates:
        return []
    from ws import db
    removed = []
    with db.connect() as conn:
        # Serializes with commits: ws_clock is locked while a new version is appended.
        conn.execute("SELECT seq FROM ws_clock FOR UPDATE")
        rows = conn.execute("SELECT unnest(ws_file_orphans(%s::text[])) AS sha",
                            (candidates,)).fetchall()
        for row in rows:
            sha = row["sha"]
            path = path_for(sha)
            try:
                path.unlink()
            except FileNotFoundError:
                pass
            else:
                removed.append(sha)
                if os.name == "posix":
                    fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
                    try:
                        os.fsync(fd)
                    finally:
                        os.close(fd)
    return removed


def download(sha256: str):
    from ws import monitor
    path = path_for(sha256)
    if not path.is_file():
        monitor.record("missing", 404, component="files")
        raise HTTPException(404, "file_missing")
    if not matches(path, sha256):
        monitor.record("corrupt", 500, component="files")
        raise HTTPException(500, "corrupt_blob")
    return verified_response(sha256)


def verified_response(sha256: str):
    path = path_for(sha256)
    return FileResponse(path, filename=sha256, media_type="application/octet-stream",
                        headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "no-store"})


@router.get("/v3/files/{id:path}")
def get_file(id: str, at: int | None = None, user=Depends(principal)):
    with transaction(user) as conn:
        record = core.read(conn, user["actor"], id, at=at)
    if not record or record["deleted"] or not record.get("sha256"):
        raise HTTPException(404, "not_found")
    return download(record["sha256"])


@router.put("/v3/files/{id:path}")
def upload(request: Request, id: str, namespace: str, expected: int = Query(0, ge=0),
           title: str | None = None, key: str | None = None, user=Depends(principal)):
    if (namespace in RESERVED or not (user["owner"] or namespace in user["write"])
            or user["ids"] is not None and id not in user["ids"]):
        raise HTTPException(403, "forbidden")

    def chunks():
        stream = request.stream()
        while True:
            try:
                yield anyio.from_thread.run(stream.__anext__)
            except StopAsyncIteration:
                return

    from ws.tables import validate_commit
    with staged(chunks()) as (digest, publish):
        current = _authenticate(request.headers.get("authorization", ""), False)
        if current != user:
            raise HTTPException(403, "credential_changed")
        ops = [dict(id=id, namespace=namespace, expected=expected, kind="file", title=title, sha256=digest)]
        with transaction(user) as conn:
            validate_commit(conn, user["actor"], ops)
            result = core.commit(conn, user["actor"], ops, key=key, trusted_files=True)
            # A conflict never publishes new bytes. A failed link rolls back the SQL.
            publish()
    return {**result, "sha256": digest}

