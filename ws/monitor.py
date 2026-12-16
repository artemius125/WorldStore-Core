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


def record(kind, code=0, ms=0):
    if not os.getenv("WS_DATA_DIR") or kind not in EVENTS:
        return
    line = json.dumps([int(time.time()), kind, code, round(ms)]) + "\n"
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
                    ts, kind, code, ms = json.loads(line)
                    if kind in EVENTS and all(type(x) is int for x in (ts, code, ms)):
                        rows.append([ts, kind, code, ms])
                except (TypeError, ValueError):
                    continue
                if len(rows) == 50:
                    return rows
    return rows
