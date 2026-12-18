#!/usr/bin/env python3
"""Audit WorldStore records and maintain canonical link records.

Uses only the public v3 HTTP API and Python standard library. Default output is
compact so an agent does not pull all record bodies into its context.
"""
import argparse
import hashlib
import json
import os
import pathlib
import ssl
import sys
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter, defaultdict

RELATIONS = ("includes", "instance_of", "has_attachment")
RECORD_FIELDS = ("body", "data", "provenance", "metadata", "external_ids",
                 "valid_from", "valid_to", "event_at", "source_id", "target_id")


class ApiError(Exception):
    def __init__(self, status, body):
        super().__init__(f"HTTP {status}: {body[:500]}")
        self.status = status
        self.body = body


class Client:
    def __init__(self, url, token_file, ca_file=None):
        self.url = url.rstrip("/")
        self.token = pathlib.Path(token_file).read_text(encoding="utf-8").strip()
        if not self.token:
            raise SystemExit("Empty token file")
        context = ssl.create_default_context(cafile=str(ca_file)) if ca_file else ssl.create_default_context()
        self.opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({}),
            urllib.request.HTTPSHandler(context=context),
        )

    def request(self, method, path, body=None):
        data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
        req = urllib.request.Request(
            self.url + path,
            data=data,
            method=method,
            headers={
                "Authorization": "Bearer " + self.token,
                "Content-Type": "application/json",
            },
        )
        try:
            with self.opener.open(req, timeout=60) as response:
                raw = response.read().decode("utf-8")
                return json.loads(raw) if raw else {}
        except urllib.error.HTTPError as exc:
            raise ApiError(exc.code, exc.read().decode("utf-8", "replace")) from None

    def get(self, path):
        return self.request("GET", path)

    def post(self, path, body):
        return self.request("POST", path, body)


def load_config(args):
    profile = args.profile or os.environ.get("WORLDSTORE_PROFILE")
    if profile:
        profile_path = pathlib.Path(profile).expanduser()
        cfg = json.loads(profile_path.read_text(encoding="utf-8"))
        base = profile_path.parent

        def resolve(value):
            if not value:
                return None
            path = pathlib.Path(value)
            return path if path.is_absolute() else base / path

        url = cfg.get("url")
        token_file = resolve(cfg.get("tokenFile"))
        ca_file = resolve(cfg.get("caFile"))
    else:
        url = args.url or os.environ.get("WORLDSTORE_URL")
        token_file = args.token_file or os.environ.get("WORLDSTORE_TOKEN_FILE")
        ca_file = args.ca_file or os.environ.get("WORLDSTORE_CA_FILE")
    if not url or not token_file:
        raise SystemExit("Set --profile or WORLDSTORE_URL and WORLDSTORE_TOKEN_FILE")
    return Client(url, token_file, ca_file)


def snapshot(client):
    return client.get("/v3/snapshot")["seq"]


def fetch_live(client, at=None):
    after = ""
    items = []
    while True:
        params = {"limit": 500}
        if at is not None:
            params["at"] = at
        if after:
            params["after"] = after
        page = client.get("/v3/records?" + urllib.parse.urlencode(params))["items"]
        items.extend(page)
        if len(page) < 500:
            break
        after = page[-1]["id"]
    return items


def link_id(source, relation, target):
    readable = f"link.{source}.{relation}.{target}"
    if len(readable.encode("utf-8")) <= 512 and "\0" not in readable:
        return readable
    digest = hashlib.sha256(f"{source}\0{relation}\0{target}".encode("utf-8")).hexdigest()[:32]
    return f"link.{relation}.{digest}"


def make_link(source, relation, target, namespace, extra=None):
    data = {"relation": relation}
    if extra:
        for key, value in extra.items():
            if value is not None:
                data[key] = value
    return {
        "id": link_id(source, relation, target),
        "namespace": namespace,
        "expected": 0,
        "kind": "link",
        "source_id": source,
        "target_id": target,
        "data": data,
        "provenance": {"kind": "curation", "rule": "worldstore-curator-v1"},
    }


def nonempty(value):
    return value not in (None, "", [], {})


def build_plan(items):
    byid = {item["id"]: item for item in items}
    problems = []
    warnings = Counter()
    expected = {}
    expected_keys = {}

    def add(op):
        key = (op["source_id"], op["target_id"], op["data"]["relation"])
        if key in expected_keys and expected_keys[key] != op["id"]:
            problems.append(["duplicate_expected_relation", key[0], key[2], key[1]])
            return
        if op["id"] in expected and expected[op["id"]]["source_id"] != op["source_id"]:
            problems.append(["link_id_collision", op["id"]])
            return
        expected_keys[key] = op["id"]
        expected[op["id"]] = op

    package_count = 0
    type_defs = []
    for item in items:
        kind = item.get("kind")
        if kind == "ontology.package":
            package_count += 1
            includes = (item.get("data") or {}).get("includes") or []
            for inc in includes:
                if not isinstance(inc, dict):
                    warnings["package_include_not_object"] += 1
                    continue
                target = inc.get("definition_id")
                if not target:
                    warnings["package_include_without_definition_id"] += 1
                    continue
                target_item = byid.get(target)
                if not target_item or target_item.get("kind") != "ontology.type":
                    problems.append(["package_include_missing_type", item["id"], target])
                    continue
                add(make_link(item["id"], "includes", target, item["namespace"]))
        elif kind == "ontology.type":
            type_defs.append(item)

    type_index = defaultdict(list)
    for t in type_defs:
        d = t.get("data") or {}
        if d.get("storage_namespace") and d.get("storage_kind"):
            type_index[(d["storage_namespace"], d["storage_kind"])].append(t)

    # Check declared fields and required fields for ontology instances.
    declared_unknown = defaultdict(Counter)
    missing_required = Counter()
    for (namespace, kind), types in type_index.items():
        if len(types) != 1:
            problems.append(["ambiguous_storage_kind", namespace, kind])
            continue
        t = types[0]
        fields = (t.get("data") or {}).get("fields") or []
        declared = {f.get("name") for f in fields if isinstance(f, dict) and f.get("name")}
        required = {f.get("name") for f in fields if isinstance(f, dict) and f.get("name") and f.get("required")}
        for item in items:
            if item.get("namespace") != namespace or item.get("kind") != kind:
                continue
            body = item.get("data") or {}
            for name in required:
                if name not in body or body[name] is None:
                    missing_required[f"{kind}.{name}"] += 1
            for name in body:
                if name not in declared:
                    declared_unknown[kind][name] += 1
            version = body.get("ontology_version")
            expected_package = (t.get("data") or {}).get("package")
            if not version:
                warnings["instance_without_ontology_version"] += 1
            elif expected_package and version != expected_package:
                warnings["instance_ontology_version_mismatch"] += 1
            add(make_link(
                item["id"], "instance_of", t["id"], item["namespace"],
                {"ontology_version": version} if version else None,
            ))

    # Attachments and basic integrity checks.
    file_links = 0
    for item in items:
        if item.get("kind") == "link":
            continue
        data = item.get("data") or {}
        attachments = data.get("attachments")
        if not isinstance(attachments, list):
            continue
        seen_targets = set()
        for att in attachments:
            if not isinstance(att, dict):
                warnings["attachment_not_object"] += 1
                continue
            fid = att.get("file_id")
            if not fid:
                warnings["attachment_without_file_id"] += 1
                continue
            target = byid.get(fid)
            if not target:
                problems.append(["attachment_missing_file", item["id"], fid])
                continue
            if target.get("kind") != "file":
                problems.append(["attachment_target_not_file", item["id"], fid])
                continue
            if att.get("sha256") and target.get("sha256") and att["sha256"] != target["sha256"]:
                problems.append(["attachment_sha_mismatch", item["id"], fid])
            if fid in seen_targets:
                warnings["duplicate_attachment_in_card"] += 1
                continue
            seen_targets.add(fid)
            extra = {k: att.get(k) for k in ("role", "order", "month") if k in att}
            add(make_link(item["id"], "has_attachment", fid, item["namespace"], extra))
            file_links += 1

    # Existing link records: index, duplicates, stale, broken.
    existing_by_key = {}
    duplicates = []
    existing_count = 0
    existing_relations = Counter()
    existing_links = [item for item in items if item.get("kind") == "link"]
    for link in existing_links:
        existing_count += 1
        relation = (link.get("data") or {}).get("relation")
        existing_relations[str(relation)] += 1
        key = (link.get("source_id"), link.get("target_id"), relation)
        if not all(key):
            problems.append(["malformed_link", link["id"]])
            continue
        if not link.get("source_id") or link.get("source_id") not in byid:
            problems.append(["link_missing_source", link["id"], link.get("source_id")])
        if not link.get("target_id") or link.get("target_id") not in byid:
            problems.append(["link_missing_target", link["id"], link.get("target_id")])
        if key in existing_by_key:
            duplicates.append([link["id"], existing_by_key[key]["id"]])
        else:
            existing_by_key[key] = link

    missing = []
    covered = 0
    conflicts = []
    for op in expected.values():
        key = (op["source_id"], op["target_id"], op["data"]["relation"])
        if key in existing_by_key:
            covered += 1
            continue
        if op["id"] in byid:
            conflicts.append(["link_id_occupied", op["id"]])
            continue
        missing.append(op)
    stale = []
    for key, link in existing_by_key.items():
        if key not in expected_keys:
            stale.append({"id": link["id"], "source_id": link.get("source_id"),
                          "target_id": link.get("target_id"),
                          "relation": (link.get("data") or {}).get("relation")})

    counts = Counter((item.get("namespace"), item.get("kind")) for item in items)
    versions = Counter((item.get("namespace"), item.get("kind")) for item in items if item.get("version", 1) > 1)
    return {
        "snapshot": None,
        "live_records": len(items),
        "counts": counts,
        "versions_gt1": versions,
        "packages": package_count,
        "types": len(type_defs),
        "expected": len(expected),
        "expected_by_relation": dict(Counter(op["data"]["relation"] for op in expected.values())),
        "existing_links": existing_count,
        "existing_by_relation": dict(existing_relations),
        "covered": covered,
        "missing": missing,
        "stale": stale,
        "duplicates": duplicates,
        "conflicts": conflicts,
        "problems": problems,
        "warnings": dict(warnings),
        "declared_unknown": {k: dict(v) for k, v in declared_unknown.items()},
        "missing_required": dict(missing_required),
        "file_links": file_links,
    }


def print_plan(plan, details=False):
    print(f"WorldStore curation plan at seq={plan.get('snapshot')}")
    print(f"live records: {plan['live_records']}; packages: {plan['packages']}; types: {plan['types']}")
    print("records by namespace/kind:")
    for (ns, kind), count in sorted(plan["counts"].items()):
        extra = ""
        if plan["versions_gt1"].get((ns, kind)):
            extra = f" ({plan['versions_gt1'][(ns, kind)]} with history)"
        print(f"  {ns}/{kind}: {count}{extra}")
    print(f"existing links: {plan['existing_links']} {plan['existing_by_relation']}")
    print(f"expected links: {plan['expected']} {plan['expected_by_relation']}")
    print(f"covered: {plan['covered']}; missing: {len(plan['missing'])}; "
          f"stale: {len(plan['stale'])}; duplicates: {len(plan['duplicates'])}; "
          f"conflicts: {len(plan['conflicts'])}; problems: {len(plan['problems'])}")
    if plan["warnings"]:
        print("warnings:", json.dumps(plan["warnings"], ensure_ascii=False, sort_keys=True))
    if plan["declared_unknown"]:
        print("undeclared data keys:", json.dumps(plan["declared_unknown"], ensure_ascii=False, sort_keys=True))
    if plan["missing_required"]:
        print("missing required fields:", json.dumps(plan["missing_required"], ensure_ascii=False, sort_keys=True))
    if plan["problems"]:
        print("problems (first 10):", json.dumps(plan["problems"][:10], ensure_ascii=False))
    if plan["conflicts"]:
        print("conflicts (first 10):", json.dumps(plan["conflicts"][:10], ensure_ascii=False))
    if plan["stale"]:
        print("stale links (first 10):", json.dumps(plan["stale"][:10], ensure_ascii=False))
    if details:
        for relation in RELATIONS:
            ids = [op["id"] for op in plan["missing"] if op["data"]["relation"] == relation]
            if ids:
                print(f"missing {relation} ({len(ids)}):")
                for lid in ids:
                    print(" ", lid)


def compact_problems(plan):
    return bool(plan["problems"] or plan["conflicts"] or plan["duplicates"] or plan["stale"])


def command_plan(args):
    client = load_config(args)
    at = args.at if args.at is not None else snapshot(client)
    plan = build_plan(fetch_live(client, at))
    plan["snapshot"] = at
    if args.json:
        out = {k: v for k, v in plan.items() if k not in ("expected_ops",)}
        if not args.details:
            out["missing"] = len(plan["missing"])
        print(json.dumps(out, ensure_ascii=False, indent=2))
    else:
        print_plan(plan, details=args.details)


def batch_key(ops):
    payload = json.dumps(ops, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return "curator.links.v1." + hashlib.sha256(payload).hexdigest()[:32]


def command_apply(args):
    client = load_config(args)
    at = args.at if args.at is not None else snapshot(client)
    plan = build_plan(fetch_live(client, at))
    plan["snapshot"] = at
    missing = plan["missing"]
    if not missing:
        print(f"Nothing to add at seq={at}. covered={plan['covered']} expected={plan['expected']}.")
        print_plan(plan, details=args.details)
        return 0 if not compact_problems(plan) else 1
    if args.dry_run:
        print(f"Dry run at seq={at}: would add {len(missing)} links "
              f"({', '.join(f'{k}={v}' for k, v in sorted(Counter(op['data']['relation'] for op in missing).items()))}).")
        return 0
    ops = sorted(missing, key=lambda op: op["id"])
    total = 0
    batches = [ops[i:i + args.batch_size] for i in range(0, len(ops), args.batch_size)]
    for index, batch in enumerate(batches, 1):
        result = client.post("/v3/commit", {"key": batch_key(batch), "ops": batch})
        total += len(result.get("items", []))
        print(f"batch {index}/{len(batches)}: +{len(result.get('items', []))} links, seq={result.get('seq')}")
    print(f"added {total} link records in {len(batches)} batches")
    fresh_at = snapshot(client)
    fresh = build_plan(fetch_live(client, fresh_at))
    fresh["snapshot"] = fresh_at
    print("after:")
    print_plan(fresh, details=args.details)
    return 0 if not fresh["missing"] and not compact_problems(fresh) else 1


def command_verify(args):
    client = load_config(args)
    at = args.at if args.at is not None else snapshot(client)
    plan = build_plan(fetch_live(client, at))
    plan["snapshot"] = at
    print_plan(plan, details=args.details)
    failed = bool(plan["missing"] or compact_problems(plan) or plan["missing_required"])
    if failed:
        print("verify: FAILED")
        return 1
    print("verify: OK")
    return 0


def main():
    parser = argparse.ArgumentParser(description="WorldStore canonical link curator")
    parser.add_argument("--profile", help="WorldStore MCP-style profile JSON with url, tokenFile, caFile")
    parser.add_argument("--url", help="WorldStore base URL")
    parser.add_argument("--token-file", help="File with owner/full-access Bearer token")
    parser.add_argument("--ca-file", help="Optional CA PEM file")
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("plan", "apply", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--at", type=int, help="Read snapshot seq (default: current snapshot)")
        p.add_argument("--details", action="store_true", help="Print link IDs")
        p.add_argument("--json", action="store_true", help="JSON summary (plan only)")
        if name == "apply":
            p.add_argument("--batch-size", type=int, default=20, help="Links per atomic commit")
            p.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    if args.command == "plan":
        return command_plan(args)
    if args.command == "apply":
        return command_apply(args)
    return command_verify(args)


if __name__ == "__main__":
    sys.exit(main())
