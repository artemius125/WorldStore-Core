"""Offline rehearsal. Read-only checks on an isolated, migrated database."""
import hashlib
import json
import os
import secrets
from pathlib import Path
from tempfile import TemporaryDirectory

from fastapi.testclient import TestClient

from ws.auth import _legacy
from ws.db import check_runtime
from ws.main import app


def check(ok):
    if not ok:
        raise RuntimeError("Rehearsal mismatch")


def visible(row, scope):
    if scope is None:
        return True
    objects = scope["objects"]
    props = scope["properties"]
    kind = row["kind"]
    if kind == "object":
        return row["id"] in objects
    if kind == "property":
        return row["id"] in props
    if kind not in ("value", "link"):
        return False
    return (row["subject"] in objects and row["property"] in props
            and (kind == "value" or row["target"] in objects))


def records(client, headers):
    params = {"limit": 50}
    rows = {}
    while True:
        response = client.get("/v1/records", params=params, headers=headers)
        check(response.status_code == 200)
        page = response.json()
        for row in page["items"]:
            check(row["id"] not in rows)
            rows[row["id"]] = row
        params = page.get("continueWith")
        if not params:
            return rows
        check(page["items"])


def audit(tmp):
    check_runtime()
    accounts = json.loads(Path("/private/clients.json").read_bytes())
    # Validate the actual stored digests, then exercise the HTTP boundary with
    # throwaway credentials mapped to the same roles and scopes in this process.
    for digest, account in accounts.items():
        principal = _legacy(digest)
        check(principal["scope"] == account.get("scope"))
        check(principal["role"] == account["role"])
    samples = {secrets.token_hex(32): a for a in accounts.values()}
    path = Path(tmp) / "clients.json"
    path.write_text(json.dumps({hashlib.sha256(k.encode()).hexdigest(): v
                                for k, v in samples.items()}))
    os.environ["WS_CLIENTS_FILE"] = str(path)
    owner = {"Authorization": "Bearer " + Path("/private/owner.token").read_text().strip()}
    with TestClient(app) as client:
        rows = records(client, owner)
        for token, account in samples.items():
            headers = {"Authorization": "Bearer " + token}
            scope = account.get("scope")
            desc = client.get("/v1/describe", headers=headers).json()
            check(desc.get("scope") == scope and desc["role"] == account["role"])
            check(client.get("/v3/me", headers=headers).status_code == 401)
            check(client.get("/private/journal/archive", headers=headers).status_code == 403)
            if scope is not None and "search" not in scope["actions"]:
                check(client.get("/v1/records", headers=headers).status_code == 403)
                continue
            actual = records(client, headers)
            check(set(actual) == {i for i, row in rows.items() if visible(row, scope)})
            if scope is not None:
                check(all("type_id" not in r and "provenance" not in r for r in actual.values()))
    print(json.dumps({"profiles": len(samples), "active": len(rows),
                      "scoped": sum("scope" in a for a in samples.values()),
                      "sealed": sum(r.get("property") == "ws.vault.sealed" for r in rows.values())}))


if __name__ == "__main__":
    with TemporaryDirectory() as directory:
        audit(directory)
