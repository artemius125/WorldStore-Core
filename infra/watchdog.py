"""Independent, one-shot Debian host checks. No Docker socket in the API."""
import argparse
import http.client
import ipaddress
import json
import math
import os
from pathlib import Path
import re
import shutil
import ssl
import subprocess
import tempfile
import time
from urllib.parse import urlsplit


DAY = 86400
ERRORS = (OSError, ValueError, http.client.HTTPException, subprocess.SubprocessError)
WARNINGS = {"maintenance", "metrics_stale", "disk_low", "disk_elevated", "cert_expiring",
            "integrity_stale", "growth_stale", "growth_fast", "notify_failed"}
CRITICAL = {"disk_critical", "disk_unknown", "cert_invalid", "api_down", "api_unhealthy",
            "health_failed", "db_down", "integrity_failed", "restart_failed",
            "restart_limited", "state_invalid"}
ISSUES = WARNINGS | CRITICAL
EVENTS = ISSUES | {"cleared_" + key for key in ISSUES} | {
    "restart_attempt", "restart_done", "notified", "recovered"}


def save(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, mode="w", delete=False) as out:
        json.dump(data, out, separators=(",", ":"))
        out.flush()
        os.fsync(out.fileno())
    os.replace(out.name, path)


def command(*args, timeout=5):
    return subprocess.check_output(args, timeout=timeout, stderr=subprocess.DEVNULL,
                                   text=True).strip()


def inspect(args, role):
    # Confirm the service, bind mount and exact container before ever restarting.
    fmt = ('{{.Id}} {{.State.StartedAt}} {{.State.Status}} {{.State.Health.Status}} '
           '{{index .Config.Labels "com.docker.compose.service"}} '
           '{{range .Mounts}}{{if eq .Destination "%s"}}{{.Source}}{{end}}{{end}}')
    mount = "/private" if role == "api" else "/var/lib/postgresql/data"
    try:
        row = command("docker", "inspect", "--type", "container", "-f", fmt % mount,
                      f"{args.project}-{role}-1")
        cid, started, status, health, service, source = row.split(" ", 5)
        expected = args.state / ("private" if role == "api" else "pg")
        if (service == role and status == "running" and re.fullmatch("[0-9a-f]{64}", cid)
                and source == str(expected.resolve())):
            return cid, started, health
    except ERRORS:
        pass
    return None


def db_ready(args):
    db = inspect(args, "db")
    if not db or db[2] != "healthy":
        return False
    try:
        return command("docker", "exec", db[0], "psql", "-XAt", "-U", "postgres",
                       "-d", "ws", "-c", "SELECT 1") == "1"
    except ERRORS:
        return False


def ca_file(args):
    private = args.state / "private"
    ca = private / "ca.crt"
    return ca if ca.is_file() else private / "server.crt"


def certificate(args, now):
    crt = args.state / "private/server.crt"
    try:
        command("openssl", "verify", "-purpose", "sslserver", "-verify_ip", args.host,
                "-CAfile", ca_file(args), crt)
        expiry = command("openssl", "x509", "-in", crt, "-noout", "-enddate")
        return int((ssl.cert_time_to_seconds(expiry.split("=")[-1]) - now) // DAY)
    except ERRORS:
        return None


def probe(args):
    try:
        context = ssl.create_default_context(cafile=ca_file(args))
        conn = http.client.HTTPSConnection(args.host, args.port, timeout=5, context=context)
        try:
            conn.request("GET", "/health")
            response = conn.getresponse()
            if response.status == 200 and json.loads(response.read(1024)) == {"ok": True}:
                return "ok"
        finally:
            conn.close()
    except (TimeoutError, ConnectionRefusedError):
        return "hung"
    except ssl.SSLError:
        return "tls"
    except ERRORS:
        pass
    return "failed"


def disk(args):
    level = 0
    try:
        for directory in (args.state, args.state / "data", args.state / "pg"):
            usage = shutil.disk_usage(directory)
            if usage.free <= max(args.critical_gib * 2**30, usage.total * .05):
                level = 3
            elif usage.free <= max(args.warn_gib * 2**30, usage.total * .10):
                level = max(level, 2)
            elif usage.free <= usage.total * .20:
                level = max(level, 1)
    except OSError:
        return "disk_unknown"
    return (None, "disk_low", "disk_elevated", "disk_critical")[level]


def reports(private, now):
    issues = set()
    for name in ("monitor", "integrity", "growth"):
        path = private / (name + ".json")
        if name == "growth" and not path.exists():
            continue
        stale = "metrics_stale" if name == "monitor" else name + "_stale"
        try:
            data = json.loads(path.read_text())
            ts = data["timestamp"]
            ttl = {"monitor": 150, "growth": 3600, "integrity": 3600}[name]
            if type(ts) is not int or not 0 <= now - ts <= ttl:
                issues.add(stale)
            if name == "integrity":
                for key in ("missing", "corrupt", "errors", "checked"):
                    if type(data[key]) is not int or data[key] < 0:
                        raise ValueError
                    if key != "checked" and data[key]:
                        issues.add("integrity_failed")
                if data.get("last_failed"):
                    issues.add("integrity_failed")
                cycle = data.get("last_complete") or data.get("started") or (
                    ts if data["complete"] is True else None)
                if type(cycle) is not int or not 0 <= now - cycle <= 7 * DAY:
                    issues.add(stale)
            if name == "growth":
                days = data["days_left"]
                if days is not None:
                    if type(days) not in (int, float) or not math.isfinite(days):
                        raise ValueError
                    if days <= 30:
                        issues.add("growth_fast")
        except (OSError, ValueError, TypeError, KeyError, OverflowError):
            issues.add(stale)
    return issues


def notify(path, payload):
    try:
        stat = path.stat()
        if stat.st_uid != os.getuid() or stat.st_mode & 0o077:
            return False
        url = urlsplit(path.read_text().strip())
        if url.scheme != "https" or not url.hostname or url.username or url.fragment:
            return False
        conn = http.client.HTTPSConnection(url.hostname, url.port, timeout=5)
        try:
            target = url.path or "/"
            if url.query:
                target += "?" + url.query
            conn.request("POST", target, json.dumps(payload), {"Content-Type": "application/json"})
            return 200 <= conn.getresponse().status < 300
        finally:
            conn.close()
    except ERRORS:
        return False


def load(path, now):
    try:
        state = json.loads(path.read_text())
        if not (type(state["timestamp"]) is int and 0 <= state["timestamp"] <= now
                and type(state["failures"]) is int and 0 <= state["failures"] <= 3
                and all(type(t) is int and 0 <= t <= now for t in state["attempts"])
                and all(type(t) is int and 0 <= t <= now for t in state["restarts"])
                and all(type(t) is int and 0 <= t <= now and code in EVENTS
                        for t, code in state["events"])
                and isinstance(state["issues"], list) and set(state["issues"]) <= ISSUES):
            raise ValueError
        return state
    except FileNotFoundError:
        return {}
    except (OSError, TypeError, KeyError, ValueError):
        return None


def severity(issues):
    return "critical" if CRITICAL & issues else "warning" if issues else "ok"


def run(args, now):
    private = args.state / "private"
    path = args.state / "watchdog-state.json"
    previous = load(path, now)
    issues = reports(private, now)
    if previous is None:
        issues.add("state_invalid")
        previous = {}
    events = previous.get("events", [])
    attempts = [t for t in previous.get("attempts", []) if now - t < 30 * DAY]
    restarts = [t for t in previous.get("restarts", []) if now - t < 30 * DAY]
    maintenance = args.state / "maintenance"
    if maintenance.exists():
        issues.add("maintenance")
    storage = disk(args)
    if storage:
        issues.add(storage)
    days = certificate(args, now)
    if days is None or days < 0:
        issues.add("cert_invalid")
    elif days <= 14:
        issues.add("cert_expiring")
    if not db_ready(args):
        issues.add("db_down")
    api = inspect(args, "api")
    if not api:
        issues.add("api_down")
    elif api[2] != "healthy":
        issues.add("api_unhealthy")
    health = probe(args)
    if health != "ok":
        issues.add("health_failed")
    if health == "tls":
        issues.add("cert_invalid")

    identity = list(api) if api else None
    failures = 0
    if (args.recover and api and api[2] == "unhealthy" and health == "hung"
            and issues == {"api_unhealthy", "health_failed"}):
        failures = 1
        if previous.get("api") == identity and 30 <= now - previous["timestamp"] <= 150:
            failures = min(3, previous["failures"] + 1)
    state = dict(timestamp=now, api=identity, failures=failures, attempts=attempts,
                 events=events, issues=previous.get("issues", []), restarts=restarts)
    if failures >= 3:
        if sum(now - t < 3600 for t in attempts) >= 3 or (attempts and now - max(attempts) < 600):
            issues.add("restart_limited")
        elif (probe(args) == "hung" and db_ready(args) and inspect(args, "api") == api
              and not disk(args) and not maintenance.exists()):
            # Charge even a timeout or crash to the restart budget before invoking Docker.
            attempts.append(now)
            events.append([now, "restart_attempt"])
            state["failures"] = 0
            save(path, state)
            try:
                command("docker", "restart", "--time", "10", api[0], timeout=25)
                restarts.append(now)
                events.append([now, "restart_done"])
            except ERRORS:
                issues.add("restart_failed")

    if args.webhook_file and "maintenance" not in issues:
        # A corrupt restart ledger must not trigger a message every minute.
        receipt = args.state / "watchdog-notified.json"
        try:
            sent = json.loads(receipt.read_text())
        except (OSError, ValueError):
            sent = []
        if sorted(issues) != sent:
            payload = dict(timestamp=now, state=severity(issues), issues=sorted(issues))
            if notify(args.webhook_file, payload):
                save(receipt, payload["issues"])
                events.append([now, "notified" if issues else "recovered"])
            else:
                issues.add("notify_failed")
    old = set(state["issues"])
    events.extend([now, code] for code in sorted(issues - old))
    events.extend([now, "cleared_" + code] for code in sorted(old - issues))
    state.update(issues=sorted(issues), events=events[-512:])
    if "state_invalid" not in issues:
        save(path, state)
    result = dict(timestamp=now, state=severity(issues), issues=sorted(issues), cert_days=days,
                  restarts_30d=len(restarts), events=events[-50:])
    save(private / "watchdog.json", result)
    return result


def main():
    import fcntl

    parser = argparse.ArgumentParser()
    parser.add_argument("project")
    parser.add_argument("state", type=Path)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=18743)
    parser.add_argument("--warn-gib", type=float, default=10)
    parser.add_argument("--critical-gib", type=float, default=3)
    parser.add_argument("--recover", action="store_true")
    parser.add_argument("--webhook-file", type=Path)
    args = parser.parse_args()
    if (args.state / "private").stat().st_uid != os.geteuid():
        parser.error("run as the owner of the private directory (WS_UID)")
    args.host = str(ipaddress.ip_address(args.host))
    if not (0 < args.port <= 65535 and 0 < args.critical_gib < args.warn_gib < math.inf
            and re.fullmatch("[a-z0-9][a-z0-9_-]*", args.project)):
        parser.error("invalid project, port or disk thresholds")
    os.umask(0o077)
    with (args.state / "watchdog.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return
        result = run(args, int(time.time()))
        if result["issues"]:
            print(result["state"], *result["issues"])


if __name__ == "__main__":
    main()
