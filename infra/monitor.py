"""Run once per minute on the Debian host under the Compose operator."""
import argparse
import json
import os
import shutil
import statistics
from pathlib import Path
import subprocess
import time


def docker(*args):
    return subprocess.check_output(["docker", *args], text=True, timeout=12)


def sample(project):
    containers = [project + "-" + role + "-1" for role in ("api", "db")]
    fmt = "{{.State.Pid}} {{.State.Health.Status}} {{.RestartCount}}"
    rows = docker("inspect", "-f", fmt, *containers).splitlines()
    result = {"timestamp": int(time.time()), "usage": 0, "groups": []}
    for role, row in zip(("api", "db"), rows, strict=True):
        pid, health, restarts = row.split()
        result[role + "_ok"] = health == "healthy"
        result[role + "_restarts"] = int(restarts)
        if pid == "0":
            result["usage"] = -1
            continue
        group = Path(f"/proc/{int(pid)}/cgroup").read_text().strip()
        if not group.startswith("0::/") or group == "0::/":
            raise RuntimeError("expected cgroup v2")
        directory = Path("/sys/fs/cgroup") / group[4:]
        result["groups"].append(directory.stat().st_ino)
        stats = dict(line.split() for line in (directory / "memory.stat").read_text().splitlines())
        ram = int((directory / "memory.current").read_text())
        result[role + "_ram"] = max(0, ram - int(stats["inactive_file"]))
        cpu = dict(line.split() for line in (directory / "cpu.stat").read_text().splitlines())
        result["usage"] += int(cpu["usage_usec"])
    with open("/proc/stat") as stream:
        ticks = list(map(int, stream.readline().split()[1:9]))
    result.update(ticks=sum(ticks), idle=ticks[3]+ticks[4])
    return result


def summarize(now, history):
    prev = history[-1] if history else {}
    delta = now["ticks"] - prev.get("ticks", now["ticks"])
    if delta > 0 and 0 < now["timestamp"] - prev["timestamp"] <= 150:
        now["host_cpu"] = round(100 * (1 - (now["idle"] - prev["idle"]) / delta), 1)
        if len(now["groups"]) == 2 and now["groups"] == prev["groups"] and now["usage"] >= prev["usage"]:
            now["cpu"] = round((now["usage"] - prev["usage"]) * os.sysconf("SC_CLK_TCK") / (10000 * delta), 1)
    if "api_ram" in now and "db_ram" in now:
        now["ram"] = now["api_ram"] + now["db_ram"]
    history.append(now)
    now["peak"] = max((x["ram"] for x in history if "ram" in x), default=None)
    now["since"] = history[0]["timestamp"]
    now["samples"] = len(history)


def save(path, data):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, separators=(",", ":")))
    tmp.replace(path)


DAY = 86400


def growth(now, history, free):
    """Keep the latest sample per UTC day. Predict from the whole volume."""
    ts = now["disk_at"]
    point = dict(timestamp=ts, pg=now["pg_disk"], data=now["data_disk"], free=free,
                 ram=now.get("ram", 0), cpu=now.get("cpu", 0))
    days = {}
    for row in history:
        if not isinstance(row, dict) or not all(
                type(row.get(k)) in (int, float) and 0 <= row[k] < 2**63 for k in point):
            continue
        if 0 < ts - row["timestamp"] <= 31 * DAY:
            days[row["timestamp"] // DAY] = row
    today = ts // DAY
    days[today] = point
    rows = [days[k] for k in sorted(days) if today-k <= 30]
    def delta(age):
        old = days.get(today-age)
        if old is not None:
            return point["pg"] + point["data"] - old["pg"] - old["data"]
    left = None
    if len(rows) >= 7 and ts - rows[0]["timestamp"] >= 6 * DAY:
        slope = statistics.linear_regression(
            [(r["timestamp"]-ts)/DAY for r in rows], [r["free"] for r in rows]).slope
        if slope < 0:
            left = int(free / -slope)
    return dict(timestamp=ts, history=rows, days_left=left, daily=delta(1), monthly=delta(30))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("project")
    parser.add_argument("state", type=Path)
    args = parser.parse_args()
    if (args.state / "private").stat().st_uid != os.geteuid():
        parser.error("run as the owner of the private directory (WS_UID)")
    os.umask(0o077)
    history_path = args.state / "monitor-history.json"
    try:
        history = json.loads(history_path.read_text())
    except (FileNotFoundError, ValueError):
        history = []
    now = sample(args.project)
    if not isinstance(history, list):
        history = []
    history = [x for x in history if isinstance(x, dict) and type(x.get("timestamp")) is int
               and 0 < now["timestamp"] - x["timestamp"] < 86400
               and ("ram" not in x or type(x["ram"]) is int)][-1439:]
    prev = history[-1] if history else {}
    if prev and not all(type(prev.get(k)) is int for k in ("ticks", "idle", "usage")):
        history = []
        prev = {}
    if not all(type(prev.get(k)) is int for k in ("disk_at", "pg_disk", "data_disk")):
        prev = {}
    if now["timestamp"] - prev.get("disk_at", 0) >= 900:
        try:
            db = docker("exec", args.project + "-db-1", "du", "-sk", "/var/lib/postgresql/data")
            data = subprocess.check_output(["du", "-sk", args.state / "data"], text=True, timeout=12)
            now.update(pg_disk=int(db.split()[0])*1024, data_disk=int(data.split()[0])*1024,
                       disk_at=now["timestamp"])
        except (OSError, ValueError, subprocess.SubprocessError):
            pass
    else:
        for key in ("pg_disk", "data_disk", "disk_at"):
            now[key] = prev[key]
    summarize(now, history)
    compact = [{k: x[k] for k in ("timestamp", "ram") if k in x} for x in history[:-1]]
    save(history_path, compact + [now])
    save(args.state / "private/monitor.json", now)
    if now.get("disk_at") == now["timestamp"]:
        path = args.state / "private/growth.json"
        try:
            history = json.loads(path.read_text()).get("history")
        except (OSError, ValueError, AttributeError):
            history = []
        save(path, growth(now, history if isinstance(history, list) else [],
                          shutil.disk_usage(args.state / "data").free))


if __name__ == "__main__":
    main()
