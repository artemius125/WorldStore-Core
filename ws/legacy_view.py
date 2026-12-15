"""Projection of legacy versions. Apply the credential to each version, before paging."""

import hashlib
import hmac
import json
import re
import unicodedata
from base64 import urlsafe_b64encode
from datetime import UTC, datetime

KINDS = {
    "type": ["name"],
    "object": ["name", "type_id"],
    "property": ["name", "format"],
    "value": ["subject", "property", "value"],
    "link": ["subject", "property", "target"],
}
FORMATS = ["text", "integer", "number", "boolean", "datetime", "duration", "file", "link"]
LAYERS = ["source", "fact", "knowledge", "operation"]
STATUSES = ["open", "done", "cancelled", "unknown"]
ACTIONS = {"search", "read", "history", "changes", "files", "commit"}


class Invalid(Exception):
    def __init__(self, status, code):
        self.status = status
        self.code = code


def check(ok, status=422, code="invalid"):
    if not ok:
        raise Invalid(status, code)


def allow(ok):
    check(ok, 403, "forbidden")


def stamp(s):
    check(
        isinstance(s, str) and re.fullmatch(r"[0-9]{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,3})?Z", s)
    )
    return datetime.fromisoformat(s).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def js(x, sort=False):
    return json.dumps(x, ensure_ascii=False, sort_keys=sort, separators=(",", ":"), allow_nan=False)


def fold(x):
    return " ".join(unicodedata.normalize("NFC", x).lower().replace("ё", "е").split())


def matches(r, p):
    if "nameAny" in p or "nameQuery" in p:
        names = [fold(x) for x in [r.get("name", ""), *r.get("aliases", [])]]
        for group in (p.get("nameAny"), [p["nameQuery"]] if "nameQuery" in p else None):
            if group and not any(fold(x) in n for x in group for n in names):
                return False
    if "q" in p:
        needle = unicodedata.normalize("NFC", p["q"].strip()).lower()
        return any(
            needle in unicodedata.normalize("NFC", str(r[k])).lower()
            for k in ("id", "name", "description", "aliases", "evidence", "value")
            if k in r
        )
    return True


def record(row):
    d = dict(row["provenance"].get("legacy_deleted", row["data"]))
    d.update(id=row["id"], kind=row["kind"], seq=row["seq"], deleted=row["deleted"])
    if "recorded" not in d:
        d["recorded"] = (
            row["created_at"]
            .astimezone(UTC)
            .isoformat(timespec="milliseconds")
            .replace("+00:00", "Z")
        )
        d.setdefault("source", row["actor"])
    if d["deleted"]:
        d.pop("evidence", None)
    return d


class Scope:
    def __init__(self, user):
        self.raw = s = user["scope"]
        if s is not None:
            allow(
                isinstance(s, dict)
                and set(s) == {"actions", "objects", "properties"}
                and all(
                    isinstance(a, list) and all(isinstance(v, str) and v for v in a)
                    for a in s.values()
                )
                and set(s["actions"]) <= ACTIONS
            )
            self.objects = set(s["objects"])
            self.properties = set(s["properties"])
        self.writer = user["role"] in ("writer", "owner") and self.can("commit")

    def can(self, *actions):
        return self.raw is None or all(x in self.raw["actions"] for x in actions)

    def trim(self, r):
        if not r or self.raw is None:
            return r
        k = r.get("kind")
        if not (
            k == "object"
            and r.get("id") in self.objects
            or k == "property"
            and r.get("id") in self.properties
            or k in ("value", "link")
            and r.get("subject") in self.objects
            and r.get("property") in self.properties
            and (k == "value" or r.get("target") in self.objects)
        ):
            return None
        out = {k: v for k, v in r.items() if k not in ("type_id", "provenance")}
        if "successors" in out:
            out["successors"] = [x for x in out["successors"] if x in self.properties]
        return out

    def validate(self, op):
        if self.raw is not None:
            allow(
                op.get("kind") in ("value", "link")
                and self.trim(op)
                and not set(op).intersection(
                    ("id", "expected", "external_id", "provenance", "remove")
                )
                and ("file" not in op or self.can("files"))
            )


BASE = """SELECT v.*,c.created_at,c.actor FROM ws_versions v JOIN ws_commits c USING(seq)
 WHERE v.namespace='legacy' """


class View:
    def __init__(self, conn, user):
        self.db = conn
        self.user = user
        self.scope = Scope(user)

    def rows(self, where, args):
        with self.db.cursor(name="legacy_page") as cur:
            cur.execute(BASE + where, args)
            yield from cur

    def cutoff(self, at=None):
        d = self.db.execute(
            "SELECT coalesce(max(seq),0) n FROM ws_versions WHERE namespace='legacy'"
        ).fetchone()["n"]
        if isinstance(at, str):
            return self.db.execute(
                "SELECT coalesce(max(seq),0) n FROM ws_versions JOIN ws_commits USING(seq) WHERE namespace='legacy' AND created_at < %s::timestamptz + interval '1 millisecond'",
                (stamp(at),),
            ).fetchone()["n"]
        return d if at is None else min(d, at)

    def get(self, key, at):
        row = self.db.execute(
            BASE + " AND v.id=%s AND v.seq<=%s ORDER BY seq DESC LIMIT 1", (key, at)
        ).fetchone()
        return self.scope.trim(record(row)) if row and not row["deleted"] else None

    def history(self, key, after, limit):
        items = []
        for row in self.rows(" AND id=%s AND seq>%s ORDER BY seq", (key, after)):
            if r := self.scope.trim(record(row)):
                if len(items) == limit:
                    return {"items": items, "next": items[-1]["seq"]}
                items.append(r)
        return {"items": items, "next": None}

    def search(self, p):
        at = p.get("at")
        allow(self.scope.raw is None or "type_id" not in p)
        if at is not None and not self.scope.can("history"):
            allow(at == self.cutoff())
        check("afterId" not in p or type(at) is int, 400)
        check("via" not in p or "relatedTo" in p, 400)
        n = self.cutoff(at)
        latest = """ AND v.seq<=%s AND NOT v.deleted AND NOT EXISTS
        (SELECT FROM ws_versions newer WHERE newer.id=v.id AND newer.seq>v.seq AND newer.seq<=%s)"""
        args = [n, n]
        sql = latest + ' AND v.id COLLATE "C">%s'
        args.append(p.get("afterId", ""))
        for k in (
            "kind",
            "layer",
            "status",
            "subject",
            "property",
            "target",
            "type_id",
            "external_id",
            "evidence",
        ):
            if k in p:
                sql += f" AND v.data->>'{k}'=%s"
                args.append(p[k].strip())
        for field, col in [("event", "event_at"), ("value", "value")]:
            lo, hi = p.get(field + "From"), p.get(field + "Until")
            check(not lo or not hi or stamp(lo) < stamp(hi), 400)
            if field == "value" and (lo or hi):
                sql += " AND v.kind='value' AND v.data->>'format'='datetime'"
            for val, op in [
                (lo, ">="),
                (hi, "<"),
                (p.get("eventBefore") if field == "event" else None, "<="),
            ]:
                if val:
                    sql += f" AND v.data->>'{col}' {op} %s"
                    args.append(stamp(val))
        if "relatedTo" in p:
            related = set()
            for row in self.rows(
                latest + " AND v.kind='link' AND v.data->>'target'=%s", (n, n, p["relatedTo"])
            ):
                r = self.scope.trim(record(row))
                if r and ("via" not in p or p["via"] == r["property"]):
                    related.add(r["subject"])
            sql += " AND v.kind='value' AND v.data->>'subject'=ANY(%s)"
            args.append(list(related))
        items = []
        out = {"snapshot": n, "next": None, "items": items}
        for row in self.rows(sql + ' ORDER BY v.id COLLATE "C"', args):
            r = self.scope.trim(record(row))
            if r and matches(r, p):
                if len(items) == p.get("limit", 50):
                    out["next"] = items[-1]["id"]
                    out["continueWith"] = {**p, "at": n, "afterId": out["next"]}
                    break
                items.append(r)
        if p.get("view") == "table":
            labels = out["labels"] = {}
            for r in items:
                for k in ("deleted", "recorded", "source", "definition"):
                    r.pop(k, None)
                for k in ("subject", "target", "property", "type_id"):
                    if k in r and r[k] not in labels:
                        ref = self.get(r[k], n)
                        if ref and ref.get("name"):
                            labels[r[k]] = ref["name"]
        return out

    def batches(self, after, limit):
        batches = []
        for row in self.rows(
            " AND seq>%s ORDER BY seq,coalesce(v.provenance->'legacy_rowid',v.metadata->'legacy_rowid'),v.id",
            (after,),
        ):
            r = record(row)
            item = self.scope.trim(r)
            if not item and r["kind"] == "link" and self.get(r["id"], r["seq"] - 1):
                item = tombstone(r, "scope")
            if item:
                if not batches or batches[-1]["seq"] != r["seq"]:
                    if len(batches) == limit:
                        break
                    batches.append({"seq": r["seq"], "records": []})
                batches[-1]["records"].append(item)
        return batches

    def feed(self, p, sync):
        allow(self.scope.can("history", "changes"))
        after = p.get("after", 0)
        layer = p.get("layer")
        limit = p.get("limit", 10)

        def sign(batch):
            n = batch["seq"] if batch else 0
            payload = js(
                [
                    self.user["name"],
                    self.user["role"],
                    self.scope.raw,
                    self.user["ids"],
                    layer,
                    n,
                    batch,
                ],
                True,
            )
            mac = hmac.digest(self.user["digest"].encode(), payload.encode(), hashlib.sha256)
            return str(n) + "." + urlsafe_b64encode(mac).decode().rstrip("=")

        if sync and "cursor" in p:
            cursor = p["cursor"]
            check(re.fullmatch(r"[0-9]{1,16}\.[A-Za-z0-9_-]{43}", cursor), 409, "sync_reset")
            after = int(cursor.split(".")[0])
            anchor = self.batches(after - 1, 1) if after else [None]
            check(anchor and hmac.compare_digest(sign(anchor[0]), cursor), 409, "sync_reset")
        page = self.batches(after, limit + 1)
        batches = page[:limit]
        cursor = batches[-1]["seq"] if batches else after
        if sync:
            cursor = sign(batches[-1]) if batches else p.get("cursor", sign(None))
            for batch in batches:
                visible = []
                for r in batch["records"]:
                    if not r["deleted"] and (not layer or r.get("layer") == layer):
                        visible.append(r)
                    elif not layer or (self.get(r["id"], r["seq"] - 1) or {}).get("layer") == layer:
                        visible.append(tombstone(r, "sync"))
                batch["records"] = visible
        return {
            "items": [x for x in batches if x["records"]],
            "cursor": cursor,
            "more": len(page) > limit,
        }


def tombstone(r, source):
    return {
        "id": r["id"],
        "kind": r["kind"],
        "seq": r["seq"],
        "recorded": r["recorded"],
        "deleted": True,
        "source": source,
    }
