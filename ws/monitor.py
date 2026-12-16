"""Bounded local diagnostics. No request URLs, headers, payloads or exceptions."""
import ipaddress
import json
import os
from pathlib import Path
import shutil
import threading
import time

from . import files

lock = threading.Lock()
MAX_LOG = 256 * 1024
EVENTS = {"start", "slow", "failure", "denied", "login", "logout", "inventory", "health"}
EVENTS.update({"issued", "revoked", "conflict", "missing", "corrupt"})
COMPONENTS = {"api", "tables", "files", "search", "tokens", "admin", "journal", "legacy", "commit", "db"}
FIELDS = ("timestamp", "api_ram", "db_ram", "ram", "peak", "since", "samples",
          "pg_disk", "data_disk", "disk_at", "api_restarts", "db_restarts")


def private(name):
    return Path(os.getenv("WS_PRIVATE_DIR", "/private")) / name


def allowed(client):
    try:
        network = ipaddress.ip_network(private("monitor.network").read_text().strip())
        return network.is_private and network.prefixlen >= 8 and ipaddress.ip_address(client) in network
    except (OSError, ValueError):
        return False


def product():
    try:
        raw = json.loads(private("monitor.json").read_text())
        if not isinstance(raw, dict):
            return None
        data = {k: v for k, v in raw.items() if k in FIELDS and type(v) is int and v >= 0}
        if not 0 <= time.time() - data["timestamp"] <= 150:
            return None
        for key in ("cpu", "host_cpu"):
            if type(raw.get(key)) in (int, float) and 0 <= raw[key] <= 100:
                data[key] = raw[key]
        for key in ("api_ok", "db_ok"):
            if type(raw.get(key)) is bool:
                data[key] = raw[key]
        return data
    except (OSError, ValueError, KeyError):
        return None


def volume():
    path = files.root()
    try:
        disk = shutil.disk_usage(path if path.exists() else path.parent)
        return dict(disk_free=disk.free, disk_used=disk.used, disk_total=disk.total)
    except OSError:
        return dict(disk_free=None, disk_used=None, disk_total=None)


def log_path():
    return Path(os.environ["WS_DATA_DIR"]) / "events.jsonl"


def record(kind, code=0, ms=0, component=None):
    if not os.getenv("WS_DATA_DIR") or kind not in EVENTS:
        return
    row = [int(time.time()), kind, code, round(ms)]
    if component in COMPONENTS:
        row.append(component)
    line = json.dumps(row) + "\n"
    path = log_path()
    with lock:
        try:
            if path.exists() and path.stat().st_size + len(line) > MAX_LOG:
                path.replace(path.with_suffix(".old"))
            with path.open("a", encoding="ascii") as stream:
                stream.write(line)
        except OSError:
            return False
    return True


def recent_events():
    if not os.getenv("WS_DATA_DIR"):
        return None
    path = log_path()
    rows = []
    with lock:
        for source in (path, path.with_suffix(".old")):
            try:
                with source.open("rb") as stream:
                    stream.seek(max(0, source.stat().st_size - 8192))
                    lines = stream.read(8192).splitlines()
            except FileNotFoundError:
                continue
            except OSError:
                return None
            for line in reversed(lines):
                try:
                    ts, kind, code, ms, *extra = json.loads(line)
                    if kind in EVENTS and all(type(x) is int for x in (ts, code, ms)):
                        row = [ts, kind, code, ms]
                        if len(extra) == 1 and extra[0] in COMPONENTS:
                            row.append(extra[0])
                        rows.append(row)
                except (TypeError, ValueError):
                    continue
                if len(rows) == 50:
                    return rows
    return rows

# Only numeric counters and known codes may leave the private directory.
ISSUES = set("""api_down api_unhealthy health_failed db_down disk_low disk_elevated disk_critical
disk_unknown metrics_stale cert_expiring cert_invalid maintenance integrity_failed integrity_stale
growth_stale growth_fast restart_failed restart_limited notify_failed state_invalid""".split())
ACTIONS = ISSUES | {"cleared_" + k for k in ISSUES} | {
    "restart_attempt", "restart_done", "notified", "recovered"}


def report(name):
    fields = {
        "integrity": "checked total last_complete errors missing corrupt db_errors current_bytes history_bytes unlinked_bytes unlinked",
        "watchdog": "restarts_30d cert_days",
        "growth": "days_left daily monthly",
    }
    try:
        path = private(name + ".json")
        if path.stat().st_size > 65536:
            return None
        raw = json.loads(path.read_text())
        if not isinstance(raw, dict):
            return None
        ts = raw["timestamp"]
        if type(ts) is not int or not 0 < ts <= time.time() + 5:
            return None
        data = dict(timestamp=ts, stale=time.time()-ts > (180 if name == "watchdog" else 3600))
        for field in fields[name].split():
            value = raw.get(field)
            if type(value) is int and abs(value) < 2**63:
                data[field] = value
        if name == "watchdog":
            if raw["state"] not in ("ok", "warning", "critical"):
                return None
            data["state"] = raw["state"]
            data["issues"] = sorted(set(raw["issues"]) & ISSUES)
            data["events"] = [[t, k] for t, k in raw["events"][-50:]
                              if type(t) is int and 0 < t <= ts and k in ACTIONS]
        elif name == "integrity":
            if any(k not in data for k in ("checked", "total", "errors", "missing", "corrupt")):
                return None
            data.update(complete=raw["complete"] is True, last_failed=raw.get("last_failed") is True)
        else:
            keys = ("timestamp", "pg", "data", "free", "ram", "cpu")
            data["history"] = [{k: row[k] for k in keys} for row in raw["history"][-31:]
                               if all(type(row[k]) in (int, float) and 0 <= row[k] < 2**63 for k in keys)]
        return data
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        return None
