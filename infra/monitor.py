"""Run once per minute on the Debian host under the Compose operator."""
import argparse
import json
import os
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


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("project")
    parser.add_argument("state", type=Path)
    args = parser.parse_args()
    os.umask(0o077)
    history_path = args.state / "monitor-history.json"
    try:
        history = json.loads(history_path.read_text())
    except (FileNotFoundError, ValueError):
        history = []
    now = sample(args.project)
    history = [x for x in history if 0 < now["timestamp"] - x["timestamp"] < 86400][-1439:]
    prev = history[-1] if history else {}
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


if __name__ == "__main__":
    main()
