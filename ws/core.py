"""Passive record store. Call inside a READ COMMITTED transaction, one actor per request."""
import hashlib
import json
import re
from dataclasses import dataclass
from datetime import datetime

import psycopg
from psycopg.types.json import Jsonb


@dataclass(frozen=True)
class Actor:
    id: str
    read: tuple[str, ...]
    write: tuple[str, ...]
    ids: tuple[str, ...] | None = None


class CoreError(ValueError):
    def __init__(self, code, status=400):
        self.code = code
        self.status = status
        super().__init__(code)


def _require(ok, code="invalid_request", status=400):
    if not ok:
        raise CoreError(code, status)


def _name(value, size=512):
    _require(isinstance(value, str) and value.strip() and "\0" not in value
             and len(value.encode()) <= size)
    return value


def _number(value, low=0, high=2**63 - 1):
    _require(type(value) is int and low <= value <= high)
    return value


def bind(conn, actor):
    _name(actor.id, 256)
    for scope in (actor.read, actor.write):
        _require(isinstance(scope, (tuple, list)))
        for ns in scope:
            _name(ns, 256)
    ids = actor.ids
    if ids is not None:
        _require(isinstance(ids, (tuple, list)))
        for rid in ids:
            _name(rid)
    prior = conn.execute("SELECT nullif(current_setting('ws.ids',true),'')::jsonb AS ids").fetchone()["ids"]
    if prior is not None:
        ids = prior if ids is None else sorted(set(ids).intersection(prior))
    conn.execute("""SELECT set_config('ws.actor',%s,true), set_config('ws.read',%s,true),
                    set_config('ws.write',%s,true), set_config('ws.ids',%s,true)""",
                 (actor.id, json.dumps(actor.read), json.dumps(actor.write), json.dumps(ids)))
    return ids


_DATES = ("event_at", "valid_from", "valid_to")
_JSON = ("data", "metadata", "external_ids", "provenance")
_BASE = {"id", "namespace", "op", "expected", "provenance"}
_FIELDS = _BASE.union(_DATES, _JSON, ("kind", "title", "body", "source_id", "target_id", "sha256"))


def _validate(op, actor, ids, trusted_files):
    _require(isinstance(op, dict))
    delete = op.get("op") == "delete"
    _require(op.get("op", "put") in ("put", "delete") and op.keys() <= (_BASE if delete else _FIELDS))
    _name(op.get("id"))
    ns = _name(op.get("namespace"), 256)
    _require(ns != "*" and all(ns in s or "*" in s for s in (actor.read, actor.write)), "forbidden", 403)
    _name(op.get("kind", "record"), 256)
    if "expected" in op:
        _number(op["expected"])
    for k in ("id", "source_id", "target_id"):
        if op.get(k) is not None:
            _name(op[k])
            _require(ids is None or op[k] in ids, "forbidden", 403)
    for k in ("title", "body"):
        _require(op.get(k) is None or (isinstance(op[k], str) and "\0" not in op[k]))
    for k in _JSON[1:]:
        _require(isinstance(op.get(k, {}), dict))
    if op.get("sha256") is not None:
        _require(trusted_files, "upload_required", 403)
        _require(isinstance(op["sha256"], str) and re.fullmatch("[a-f0-9]{64}", op["sha256"]))
    dates = {}
    for k in _DATES:
        if op.get(k) is not None:
            try:
                dates[k] = datetime.fromisoformat(op[k])
            except (TypeError, ValueError):
                raise CoreError("invalid_time") from None
            _require(dates[k].tzinfo is not None, "invalid_time")
    if "valid_from" in dates and "valid_to" in dates:
        _require(dates["valid_from"] <= dates["valid_to"], "invalid_interval")
    return {**op, **dates}


_VISIBLE = """ws_can_read(v.namespace) AND ws_can_id(v.id)
              AND ws_can_reference(v.source_id) AND ws_can_reference(v.target_id)"""
_SELECT = f"""SELECT v.*,c.created_at,c.actor FROM ws_versions v JOIN ws_commits c USING(seq)
              WHERE {_VISIBLE} """


def _rows(conn, query, params):
    rows = conn.execute(_SELECT + query, params).fetchall()
    for row in rows:
        for field in (*_DATES, "created_at"):
            if row[field] is not None:
                row[field] = row[field].isoformat()
    return rows


def _clock(conn, lock=False):
    return conn.execute("SELECT seq FROM ws_clock" + (" FOR UPDATE" if lock else "")).fetchone()["seq"]


def snapshot(conn, actor):
    bind(conn, actor)
    return _clock(conn)


def _cutoff(conn, at):
    current = _clock(conn)
    return current if at is None else min(current, _number(at))


def read(conn, actor, id, *, at=None):
    bind(conn, actor)
    rows = _rows(conn, "AND v.id=%s AND v.seq=ws_head_at(v.id,v.namespace,%s)",
                 (_name(id), _cutoff(conn, at)))
    return rows[0] if rows else None


def history(conn, actor, id, *, after=0, limit=100):
    bind(conn, actor)
    return _rows(conn, "AND v.id=%s AND v.seq>%s ORDER BY v.seq LIMIT %s",
                 (_name(id), _number(after), _number(limit, 1, 1000)))


def search(conn, actor, *, namespace=None, kind=None, at=None, limit=100, after=""):
    bind(conn, actor)
    _require(isinstance(after, str))
    where = "AND NOT v.deleted AND v.id>%s AND v.seq=ws_head_at(v.id,v.namespace,%s)"
    params = [after, _cutoff(conn, at)]
    if namespace is not None:
        where += " AND v.namespace=%s"
        params.append(_name(namespace, 256))
    if kind is not None:
        where += " AND v.kind=%s"
        params.append(_name(kind, 256))
    return _rows(conn, where + " ORDER BY v.id LIMIT %s", params + [_number(limit, 1, 1000)])


def sync(conn, actor, *, after=0, limit=100, namespace=None, at=None):
    bind(conn, actor)
    end = _cutoff(conn, at)
    _number(after, 0, end)
    _number(limit, 1, 1000)
    filt = "AND v.seq>%s AND v.seq<=%s"
    args = [after, end]
    if namespace is not None:
        filt += " AND v.namespace=%s"
        args.append(_name(namespace, 256))
    pages = conn.execute(f"""SELECT v.seq FROM ws_versions v WHERE {_VISIBLE} {filt}
                             UNION SELECT seq FROM ws_revocations(%s,%s,%s)
                             ORDER BY seq LIMIT %s""",
                         args + [after, end, namespace, limit + 1]).fetchall()
    if len(pages) > limit:
        args[1] = pages[limit - 1]["seq"]
    items = _rows(conn, filt, args)
    removed = conn.execute("SELECT *,true AS deleted,true AS revoked FROM ws_revocations(%s,%s,%s)",
                           (after, args[1], namespace)).fetchall()
    items.extend(removed)
    items.sort(key=lambda r: (r["seq"], r["id"]))
    return {"seq": args[1], "items": items}


def _append(conn, op, seq, removed=None):
    rid, ns = op["id"], op["namespace"]
    old = conn.execute(f"""SELECT version,kind,deleted,source_id,target_id FROM ws_records v
                           WHERE id=%s AND namespace=%s AND {_VISIBLE}""", (rid, ns)).fetchone()
    version = old["version"] if old else 0
    _require(op.get("expected", version) == version, "conflict", 409)
    delete = op.get("op") == "delete"
    if delete:
        _require(old and not old["deleted"], "missing", 404)
    elif ns not in ("legacy", "journal"):
        _require(not old or not old["deleted"], "missing", 404)
    if delete and ns not in ("legacy", "journal"):
        # Tombstone keeps only the fact: id, namespace, kind, seq/actor, version, deleted.
        conn.execute("""INSERT INTO ws_versions
            (id,namespace,version,seq,deleted,kind,title,body,source_id,target_id,sha256,
             event_at,valid_from,valid_to,data,metadata,external_ids,provenance)
            VALUES (%s,%s,%s,%s,true,%s,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,
                    '{}','{}','{}','{}')""",
            (rid, ns, version + 1, seq, old["kind"]))
        orphans = conn.execute("SELECT ws_erase_record(%s::text,%s::text,%s::bigint) AS shas",
                               (rid, ns, seq)).fetchone()["shas"]
        if removed is not None and orphans:
            removed.extend(orphans)
        return {"id": rid, "version": version + 1}
    fields = old if delete else op
    conn.execute("""INSERT INTO ws_versions
        (id,namespace,version,seq,deleted,kind,title,body,source_id,target_id,sha256,
         event_at,valid_from,valid_to,data,metadata,external_ids,provenance)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
        (rid, ns, version+1, seq, delete, fields.get("kind", "record"), op.get("title"),
         op.get("body"), fields.get("source_id"), fields.get("target_id"), op.get("sha256"),
         *(op.get(k) for k in _DATES), *(Jsonb(op.get(k, {})) for k in _JSON)))
    return {"id": rid, "version": version + 1}


def commit(conn, actor, ops, *, key=None, trusted_files=False, removed_blobs=None):
    _require(isinstance(ops, list) and 1 <= len(ops) <= 1000)
    if key is not None:
        _name(key)
    try:
        payload = json.dumps(ops, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
                             allow_nan=False).encode()
    except (ValueError, TypeError, RecursionError):
        raise CoreError("invalid_json") from None
    _require(len(payload) <= 8 * 1024**2, "too_large", 413)
    digest = hashlib.sha256(payload).hexdigest()
    ids = bind(conn, actor)
    batch = [_validate(op, actor, ids, trusted_files) for op in ops]
    _require(len({op["id"] for op in batch}) == len(batch), "duplicate_id")
    try:
        with conn.transaction():
            # Held through the caller's outer commit, including idempotent retries.
            seq = _clock(conn, lock=True) + 1
            endpoints = {op.get(field) for op in batch for field in ("source_id", "target_id")}
            external = endpoints - {None} - {op["id"] for op in batch}
            if external:
                allowed = conn.execute("""SELECT bool_and(ws_can_reference(rid)) AS ok
                                          FROM unnest(%s::text[]) AS refs(rid)""",
                                       (sorted(external),)).fetchone()["ok"]
                _require(allowed, "forbidden", 403)
            if key is not None:
                prior = conn.execute("""SELECT seq,digest FROM ws_requests
                    WHERE actor=%s AND request_key=%s""", (actor.id, key)).fetchone()
                if prior:
                    _require(prior["digest"] == digest, "key_conflict", 409)
                    rows = conn.execute(f"""SELECT id,version FROM ws_versions v
                                            WHERE seq=%s AND {_VISIBLE}""", (prior["seq"],)).fetchall()
                    versions = {r["id"]: r for r in rows}
                    _require(len(rows) == len(batch), "forbidden", 403)
                    return {"seq": prior["seq"], "items": [versions[o["id"]] for o in batch]}
            conn.execute("INSERT INTO ws_commits(seq,actor) VALUES(%s,%s)", (seq, actor.id))
            items = [_append(conn, op, seq, removed_blobs) for op in batch]
            if key is not None:
                conn.execute("INSERT INTO ws_requests(actor,request_key,digest,seq) VALUES(%s,%s,%s,%s)",
                             (actor.id, key, digest, seq))
            return {"seq": seq, "items": items}
    except psycopg.errors.UniqueViolation:
        raise CoreError("conflict", 409) from None
    except (psycopg.DataError, psycopg.errors.CheckViolation):
        raise CoreError("invalid_record") from None

