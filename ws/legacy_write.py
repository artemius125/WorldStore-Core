"""Translate partial v1 updates into one full, serialized core transaction."""

import hashlib
import re
import uuid
from decimal import Decimal

from . import core
from .legacy_view import (
    BASE,
    FORMATS,
    KINDS,
    LAYERS,
    STATUSES,
    allow,
    check,
    js,
    record,
    stamp,
)

CONTEXT = " layer status valid_from valid_until confidence provenance event_at"
FIELDS = {
    "type": "name description aliases successors",
    "property": "name description aliases successors format unit",
    "object": "name description aliases type_id" + CONTEXT,
    "value": "subject property value file aggregate" + CONTEXT,
    "link": "subject property target" + CONTEXT,
}


def text(s):
    check(isinstance(s, str) and s.strip() and "\0" not in s)
    return s.strip()


def identifier(s):
    check(
        isinstance(s, str)
        and 1 <= len(s) <= 128
        and s not in (".", "..")
        and all(c.isalpha() or c in "0123456789_:.-" for c in s)
    )
    return s


def canonical(value):
    """Match JS canonical + JSON.stringify, including telemetry floats."""
    if isinstance(value, dict):
        return "{" + ",".join(js(k) + ":" + canonical(value[k]) for k in sorted(value)) + "}"
    if isinstance(value, list):
        return "[" + ",".join(map(canonical, value)) + "]"
    if isinstance(value, float):
        if value == 0:
            return "0"
        if 1e-6 <= abs(value) < 1e21:
            return str(int(value)) if value.is_integer() else format(Decimal(str(value)), "f")
        return js(value).replace("e-0", "e-")
    return js(value)


def digest(ops, scope):
    data = ops
    if scope.raw is not None:
        data = {
            "ops": ops,
            "objects": js(scope.raw["objects"]),
            "properties": js(scope.raw["properties"]),
            "files": scope.can("files"),
        }
    return hashlib.sha256(canonical(data).encode()).hexdigest()


def validate_value(r):
    f = r["format"]
    v = r["value"]
    if f == "text":
        check(isinstance(v, str) and "\0" not in v)
    elif f == "datetime":
        r["value"] = stamp(v)
    elif f == "boolean":
        check(type(v) is bool)
    elif f == "file":
        check(text(v))
    else:
        check(
            type(v) in (float, int)
            and abs(v) <= 9007199254740991
            and (f != "integer" or int(v) == v)
        )
    if "aggregate" in r:
        a = r["aggregate"]
        check(
            f in ("number", "duration", "integer")
            and isinstance(a, dict)
            and set(a) == {"from", "until", "method"}
        )
        a = dict(a)
        a["from"], a["until"], a["method"] = stamp(a["from"]), stamp(a["until"]), text(a["method"])
        check(
            a["from"] < a["until"]
            and len(a["method"]) <= 128
            and r.get("evidence")
            and r.get("event_at", a["from"]) == a["from"]
        )
        r.update(aggregate=a, event_at=a["from"])


def classify(r, op, db):
    for k in ("event_at", "valid_from", "valid_until"):
        if k in r:
            r[k] = stamp(r[k])
    if "valid_from" in r and "valid_until" in r:
        check(r["valid_from"] < r["valid_until"])
    if "layer" in r:
        check(r["layer"] in LAYERS)
    if r.get("layer") == "operation":
        if r["kind"] == "object":
            r.setdefault("status", "unknown")
        check(r.get("status", "unknown") in STATUSES)
    else:
        check("status" not in op)
        r.pop("status", None)
    if "confidence" in r:
        check(type(r["confidence"]) in (int, float) and 0 <= r["confidence"] <= 1)
    refs = r.get("provenance", [])
    check(
        isinstance(refs, list)
        and len(refs) <= 100
        and len({js(x, True) for x in refs}) == len(refs)
    )
    for ref in refs:
        check(
            isinstance(ref, dict)
            and set(ref) == {"id", "kind", "revision"}
            and ref["kind"] in ("record", "journal")
        )
        identifier(ref["id"])
        check(type(ref["revision"]) is int and 0 <= ref["revision"] <= 9007199254740991)
        if ref["kind"] == "record":
            check(
                db.execute(
                    "SELECT FROM ws_versions WHERE namespace='legacy' AND id=%s AND seq=%s AND NOT deleted",
                    (ref["id"], ref["revision"]),
                ).fetchone()
                is not None
            )


def prepare(view, ops, seq, info, attach):
    db = view.db
    staged = {}
    external = set()

    def ref(key, kind):
        identifier(key)
        row = staged[key] if key in staged else view.get(key, seq - 1)
        check(row and not row["deleted"] and row["kind"] == kind)
        return row

    for idx, op in enumerate(ops):
        key = identifier(op.get("id", str(uuid.uuid4())))
        check(key not in staged)
        row = db.execute(BASE + " AND v.id=%s ORDER BY seq DESC LIMIT 1", (key,)).fetchone()
        old = record(row) if row else {}
        check(
            not old.get("deleted")
            and (
                type(op.get("expected")) is int and op["expected"] == old["seq"]
                if old
                else "expected" not in op
            ),
            409,
            "conflict",
        )
        k = op.get("kind", old.get("kind"))
        check(k in KINDS and (not old or k == old["kind"]))
        remove = "remove" in op
        allowed = {"id", "kind", "expected", "remove"}
        if remove:
            check(old and op["remove"] is True)
        else:
            allowed.update(FIELDS[k].split(), ["evidence"])
            if not old:
                allowed.add("external_id")
        check(set(op) <= allowed)
        r = {
            **old,
            **op,
            "id": key,
            "seq": seq,
            "kind": k,
            "deleted": remove,
            "source": info["source"],
        }
        for field in ("file", "expected", "remove", "recorded"):
            r.pop(field, None)
        if "evidence" in op:
            r["evidence"] = text(op["evidence"])
            check(len(r["evidence"]) <= 512)
        else:
            r.pop("evidence", None)
        if "external_id" in op:
            ext = op["external_id"]
            check(len(ext) <= 256 and re.fullmatch(r"[a-z][a-z0-9._-]*:[^\s\x00-\x1f\x7f]+", ext))
            check(
                ext not in external
                and not db.execute(
                    "SELECT 1 FROM ws_versions WHERE namespace='legacy' AND external_ids->>'external_id'=%s LIMIT 1",
                    (ext,),
                ).fetchone(),
                409,
                "conflict",
            )
            external.add(ext)
        meta = {"legacy_commit": info, "legacy_rowid": idx}
        out = {
            "namespace": "legacy",
            "id": key,
            "expected": row["version"] if row else 0,
            "provenance": meta,
        }
        if remove:
            if k in ("type", "object", "property"):

                def references(x, key=key):
                    return not x["deleted"] and (
                        key in x.get("successors", [])
                        or any(
                            x.get(f) == key for f in ("subject", "property", "target", "type_id")
                        )
                    )

                check(not any(map(references, staged.values())))
                check(
                    not db.execute(
                        """SELECT 1 FROM ws_records WHERE namespace='legacy' AND NOT deleted
                  AND NOT (id=ANY(%s)) AND (%s IN (data->>'subject',data->>'property',data->>'target',data->>'type_id')
                  OR (data->'successors') ? %s) LIMIT 1""",
                        (list(staged), key, key),
                    ).fetchone(),
                    409,
                    "referenced",
                )
            out["op"] = "delete"
            meta["legacy_deleted"] = r
        else:
            classify(r, op, db)
            if k in ("object", "property", "type"):
                r["name"] = text(r["name"])
                check(
                    isinstance(r.get("description", ""), str)
                    and isinstance(r.get("aliases", []), list)
                )
                r["aliases"] = list(dict.fromkeys(text(x) for x in r.get("aliases", [])))
                successors = r.get("successors", [])
                check(
                    isinstance(successors, list) and len(set(successors)) == len(successors) <= 100
                )
                todo = list(successors)
                seen = set()
                while todo:
                    candidate = todo.pop()
                    check(candidate != key)
                    if candidate not in seen:
                        seen.add(candidate)
                        todo.extend(ref(candidate, k).get("successors", []))
            if k == "object":
                ref(r["type_id"], "type")
            if k == "property":
                check(r["format"] in FORMATS)
                if "unit" in r:
                    check(r["format"] in ("duration", "integer", "number"))
                    r["unit"] = text(r["unit"])
                check(r["format"] != "duration" or "unit" in r)
                check(not old or all(old.get(f) == r.get(f) for f in ("format", "unit")))
            if k in ("value", "link"):
                ref(r["subject"], "object")
                prop = ref(r["property"], "property")
                check(
                    (prop["format"] == "link") == (k == "link")
                    and (not old or all(old[f] == r[f] for f in ("subject", "property")))
                )
                r.update(format=prop["format"], definition=old.get("definition", prop["seq"]))
                if "unit" in prop:
                    r["unit"] = prop["unit"]
                if k == "link":
                    ref(r["target"], "object")
                    out.update(source_id=r["subject"], target_id=r["target"])
                else:
                    if "file" in op:
                        check(r["format"] == "file" and "value" not in op)
                        r.update(attach(op["file"]))
                        out["sha256"] = r["value"][7:]
                    elif r["format"] == "file":
                        if "value" in op:
                            allow(view.scope.raw is None)
                            check(not text(op["value"]).startswith("sha256:"))
                            r.pop("file_name", None)
                            r.pop("file_size", None)
                        elif row and row["sha256"]:
                            out["sha256"] = row["sha256"]
                    validate_value(r)
            out.update(
                kind=k,
                data=r,
                title=r.get("name"),
                body=r.get("description"),
                metadata=meta,
                event_at=r.get("event_at"),
                valid_from=r.get("valid_from"),
                valid_to=r.get("valid_until"),
                external_ids={"external_id": r["external_id"]} if "external_id" in r else {},
            )
        staged[key] = r
        yield out


def commit(view, body, attach):
    allow(view.scope.writer)
    check(isinstance(body, dict) and set(body) == {"ops", "key"})
    ops = body["ops"]
    key = text(body["key"])
    check(len(key) <= 128 and isinstance(ops, list) and 1 <= len(ops) <= 100)
    for op in ops:
        check(isinstance(op, dict))
        view.scope.validate(op)
    db = view.db
    source = view.user["name"]
    info = {"source": source, "request_key": key, "digest": digest(ops, view.scope)}
    # Serialize read/modify/write, including namespace-wide external IDs.
    seq = db.execute("SELECT seq FROM ws_clock FOR UPDATE").fetchone()["seq"] + 1
    prev = db.execute(
        """SELECT seq, coalesce(provenance->'legacy_commit',metadata->'legacy_commit') AS info
      FROM ws_versions WHERE namespace='legacy'
      AND coalesce(provenance->'legacy_commit',metadata->'legacy_commit') @> %s::jsonb
      ORDER BY seq LIMIT 1""",
        (js({"source": source, "request_key": key}),),
    ).fetchone()
    if prev:
        check(prev["info"]["digest"] == info["digest"], 409, "conflict")
        seq = prev["seq"]
    else:
        batch = list(prepare(view, ops, seq, info, attach))
        result = core.commit(db, view.user["actor"], batch, trusted_files=True)
        check(result["seq"] == seq, 409, "conflict")
    records = []
    for row in view.rows(
        " AND seq=%s ORDER BY coalesce(v.provenance->'legacy_rowid',v.metadata->'legacy_rowid'),v.id",
        (seq,),
    ):
        r = view.scope.trim(record(row))
        allow(r)
        records.append(r)
    check(len(records) == len(ops), 409, "conflict")
    return {"seq": seq, "replayed": bool(prev), "records": records}
