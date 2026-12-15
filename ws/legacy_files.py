"""Local upload sessions, scoped to the credential, with PostgreSQL serialization."""

import base64
import hashlib
import json
import os
import secrets
import shutil
import time
import uuid
from urllib.parse import quote

from . import auth, files
from .legacy_view import View, allow, check


def filename(name):
    check(
        isinstance(name, str)
        and 1 <= len(name) <= 255
        and name.strip()
        and name not in (".", "..")
        and not any(c in "/\\" or ord(c) < 32 or ord(c) == 127 for c in name)
    )
    return name


def spool():
    path = files.root() / ".legacy"
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    return path


def session(view, key):
    check(str(uuid.UUID(key)) == key, 404, "not_found")
    view.db.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))", (key,))
    meta = spool() / (key + ".json")
    path = meta.with_suffix(".part")
    check(meta.is_file() and path.is_file(), 404, "not_found")
    data = json.loads(meta.read_text())
    check(data["owner"] == view.user["digest"], 404, "not_found")
    return meta, path, data, path.stat().st_size


def upload(view, key, method, p, chunk):
    allow(view.scope.writer and view.scope.can("files"))
    if not key:
        name = filename(p["name"])
        size = p["size"]
        check(0 <= size <= int(os.getenv("WS_MAX_FILE_BYTES", "1073741824")), 413, "too_large")
        view.db.execute("SELECT pg_advisory_xact_lock(3018137420)")
        count = 0
        reserve = size
        for item in spool().glob("*.json"):
            path = item.with_suffix(".part")
            if not path.exists():
                continue
            if time.time() - path.stat().st_mtime > 86400:
                if view.db.execute(
                    "SELECT pg_try_advisory_xact_lock(hashtextextended(%s,0)) ok", (item.stem,)
                ).fetchone()["ok"]:
                    item.unlink(missing_ok=True)
                    path.unlink(missing_ok=True)
                continue
            try:
                reserve += json.loads(item.read_text())["size"] - path.stat().st_size
                count += 1
            except FileNotFoundError:
                continue
        check(count < 32, 429, "upload_limit")
        check(
            shutil.disk_usage(spool()).free > reserve + 128 * 1024**2, 507, "insufficient_storage"
        )
        key = str(uuid.uuid4())
        meta = spool() / (key + ".json")
        meta.write_text(json.dumps({"owner": view.user["digest"], "name": name, "size": size}))
        meta.with_suffix(".part").touch(mode=0o600)
        return {"id": key, "offset": 0}
    meta, path, data, offset = session(view, key)
    if method == "DELETE":
        meta.unlink()
        path.unlink()
        return {"cancelled": True}
    if method == "GET":
        return {"size": data["size"], "offset": offset}
    pos = p["offset"]
    check(chunk and pos <= offset and pos + len(chunk) <= data["size"], 409, "offset")
    with path.open("r+b") as f:
        f.seek(pos)
        if pos < offset:
            check(f.read(len(chunk)) == chunk, 409, "offset")
        else:
            f.write(chunk)
            f.flush()
            os.fsync(f.fileno())
            offset += len(chunk)
    return {"offset": offset}


def attach(view, data, used):
    allow(view.scope.can("files"))
    check(isinstance(data, dict))
    if set(data) == {"upload"}:
        meta, path, info, size = session(view, data["upload"])
        check(info["size"] == size, 409, "incomplete")
        name = info["name"]
        with path.open("rb") as f:
            sha = files.store(iter(lambda: f.read(1024**2), b""))
        used.extend([meta, path])
    else:
        check(set(data) == {"name", "base64"})
        name = filename(data["name"])
        raw = base64.b64decode(data["base64"], validate=True)
        size = len(raw)
        check(size <= 8 * 1024**2 and base64.b64encode(raw).decode() == data["base64"])
        sha = files.store([raw])
    return {"value": "sha256:" + sha, "file_name": name, "file_size": size}


def attachment(view, key, at=None, *, verify=True):
    allow(view.scope.can("read", "files") and (at is None or view.scope.can("history")))
    row = view.get(key, view.cutoff(at))
    check(row and row.get("file_name"), 404, "not_found")
    ref = view.db.execute(
        "SELECT sha256 FROM ws_versions WHERE namespace='legacy' AND id=%s AND seq=%s",
        (key, row["seq"]),
    ).fetchone()
    sha = ref["sha256"]
    check(sha and row["value"] == "sha256:" + sha, 404, "not_found")
    if verify:
        path = files.path_for(sha)
        check(path.is_file() and path.stat().st_size == row["file_size"], 500, "corrupt_blob")
        with path.open("rb") as stream:
            check(hashlib.file_digest(stream, "sha256").hexdigest() == sha, 500, "corrupt_blob")
    return row, sha


def download(view, key, at=None):
    row, sha = attachment(view, key, at)
    response = files.download(sha)
    response.headers["Content-Disposition"] = "attachment; filename*=UTF-8''" + quote(
        row["file_name"], safe=""
    )
    response.headers["ETag"] = '"' + row["value"] + '"'
    return response


def issue(view, key):
    attachment(view, key, verify=False)
    token = secrets.token_urlsafe(32)
    path = spool() / (hashlib.sha256(token.encode()).hexdigest() + ".ticket")
    for item in path.parent.glob("*.ticket"):
        try:
            if item.stat().st_mtime < time.time() - 60:
                item.unlink(missing_ok=True)
        except FileNotFoundError:
            continue
    path.write_text(
        json.dumps(
            {
                "id": key,
                "owner": view.user["owner"],
                "digest": view.user["digest"],
                "expires": time.time() + 60,
            }
        )
    )
    return {"url": "/download/" + token}


def redeem(token):
    path = spool() / (hashlib.sha256(token.encode()).hexdigest() + ".ticket")
    try:
        data = json.loads(path.read_text())
        path.unlink()
    except FileNotFoundError:
        check(False, 404, "not_found")
    check(data["expires"] > time.time(), 404, "expired")
    digest = data["digest"]
    if data["owner"]:
        allow(
            hashlib.sha256(auth._secret("WS_OWNER_TOKEN_FILE", "owner.token")).hexdigest() == digest
        )
        user = auth._identity("owner", "owner", ("*",), ("*",), owner=True, digest=digest)
    else:
        user = auth._legacy(digest)
        allow(user)
    from .db import transaction

    with transaction(user) as db:
        return download(View(db, user), data["id"])


def stats(view):
    allow(view.scope.raw is None)
    usage = shutil.disk_usage(spool())
    row = view.db.execute("""WITH blobs AS (
      SELECT sha256,max((data->>'file_size')::bigint) bytes,min(seq) first
      FROM ws_versions WHERE namespace='legacy' AND sha256 IS NOT NULL GROUP BY sha256)
      SELECT count(*) "uniqueFiles",coalesce(sum(bytes),0) "uniqueBytes",
        coalesce(sum(bytes) FILTER(WHERE created_at>now()-interval '30 days'),0) "newBytes"
        FROM blobs JOIN ws_commits ON seq=first""").fetchone()
    live = view.db.execute("""SELECT count(*) files,coalesce(sum((data->>'file_size')::bigint),0) bytes
        FROM ws_records WHERE namespace='legacy' AND sha256 IS NOT NULL AND NOT deleted""").fetchone()
    return dict(
        **row,
        **live,
        **usage._asdict(),
        dbBytes=view.db.execute("SELECT pg_database_size(current_database()) n").fetchone()["n"],
    )
