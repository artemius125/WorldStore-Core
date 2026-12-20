"""WorldStore manual backup for Windows.

One button: ask the Debian server (local network only) to create and verify an
encrypted backup, download it over SSH, verify SHA-256 and remove the remote
temporary copy. The backup key is kept locally protected by Windows DPAPI.

Run with --once for a headless check (no GUI).
"""
import argparse
import ctypes
import ctypes.wintypes as wt
import hashlib
import json
import os
import queue
import shlex
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

DEFAULT_HOST = os.environ.get("WS_BACKUP_HOST", "127.0.0.1")
DEFAULT_PORT = 22
DEFAULT_USER = os.environ.get("WS_BACKUP_USER", "worldstore")
REMOTE_BASE = os.environ.get("WS_BACKUP_BASE", "/srv/worldstore")
REMOTE_ENV = REMOTE_BASE + "/live.env"
REMOTE_KEY = REMOTE_BASE + "/backup.key"
REMOTE_WORK = REMOTE_BASE + "/work"

APP_DIR = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "WorldStore-Backup"
SETTINGS_FILE = APP_DIR / "settings.json"
PASSWORD_FILE = APP_DIR / "ssh-password.dpapi"
KEY_FILE = APP_DIR / "backup-key.dpapi"
LOG_FILE = APP_DIR / "app.log"
DEFAULT_DEST = Path.home() / "Documents" / "WorldStore-Backups"

STAGES = [
    ("connect", "Подключение к серверу"),
    ("backup", "Подготовка архива на сервере"),
    ("server_verify", "Проверка архива на сервере"),
    ("download", "Скачивание на ПК"),
    ("verify", "Проверка SHA-256"),
    ("cleanup", "Очистка на сервере"),
    ("done", "Готово"),
]
STAGE_TITLES = dict(STAGES)


def log(message):
    try:
        APP_DIR.mkdir(parents=True, exist_ok=True)
        with LOG_FILE.open("a", encoding="utf-8") as fh:
            fh.write(f"{datetime.now().isoformat(timespec='seconds')} {message}\n")
    except OSError:
        pass


class _Blob(ctypes.Structure):
    _fields_ = [("cbData", wt.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]


_crypt32 = ctypes.windll.crypt32
_kernel32 = ctypes.windll.kernel32


def _dpapi(data, protect):
    src = ctypes.create_string_buffer(data, len(data))
    blob_in = _Blob(len(data), ctypes.cast(src, ctypes.POINTER(ctypes.c_char)))
    blob_out = _Blob()
    func = _crypt32.CryptProtectData if protect else _crypt32.CryptUnprotectData
    user = ctypes.c_wchar_p("WorldStore backup")
    if protect:
        ok = func(ctypes.byref(blob_in), user, None, None, None, 0, ctypes.byref(blob_out))
    else:
        ok = func(ctypes.byref(blob_in), None, None, None, None, 0, ctypes.byref(blob_out))
    if not ok:
        raise OSError("DPAPI operation failed")
    try:
        return ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        _kernel32.LocalFree(blob_out.pbData)


def dpapi_protect(data):
    return _dpapi(data, True)


def dpapi_unprotect(data):
    return _dpapi(data, False)


def save_secret(path, secret):
    APP_DIR.mkdir(parents=True, exist_ok=True)
    path.write_bytes(dpapi_protect(secret.encode("utf-8")))
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def load_secret(path):
    try:
        return dpapi_unprotect(path.read_bytes()).decode("utf-8")
    except (OSError, UnicodeDecodeError):
        return None


def load_settings():
    data = {"host": DEFAULT_HOST, "port": DEFAULT_PORT, "user": DEFAULT_USER,
            "destination": str(DEFAULT_DEST), "last_backup": None}
    try:
        raw = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            data.update({k: raw[k] for k in data if k in raw})
    except (OSError, ValueError):
        pass
    return data


def save_settings(data):
    APP_DIR.mkdir(parents=True, exist_ok=True)
    SETTINGS_FILE.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def remote_script():
    base = shlex.quote(REMOTE_BASE)
    env = shlex.quote(REMOTE_ENV)
    key = shlex.quote(REMOTE_KEY)
    work = shlex.quote(REMOTE_WORK)
    return f"""set -euo pipefail
umask 077
base={base}
key={key}
work={work}
find "$work" -maxdepth 1 -type d -name 'backup-*' -mmin +1440 -exec rm -rf -- {{}} + 2>/dev/null || true
mkdir -p "$work"
stamp=$(date -u +%Y%m%dT%H%M%SZ)
dir="$work/backup-$stamp-$$"
mkdir -m 700 "$dir"
cleanup() {{ rm -rf -- "$dir"; }}
trap cleanup EXIT
cd "$base/src"
name="worldstore-$stamp.tar.gz.gpg"
dest="$dir/$name"
printf 'WSBACKUP_STAGE prepare\\n'
bash infra/ws.sh {env} backup "$key" "$dest"
printf 'WSBACKUP_STAGE verify\\n'
mkdir -m 700 "$dir/verify"
gpg --batch --pinentry-mode loopback --passphrase-file "$key" --decrypt "$dest" | tar -C "$dir/verify" -xzf -
(cd "$dir/verify" && sha256sum -c --quiet SHA256SUMS)
docker exec -i ws-live-db-1 pg_restore -l < "$dir/verify/db.dump" >/dev/null
rm -rf -- "$dir/verify"
sha=$(sha256sum "$dest" | awk '{{print $1}}')
size=$(stat -c %s "$dest")
printf 'WSBACKUP_STAGE ready\\n'
trap - EXIT
printf 'WSBACKUP_READY %s %s %s\\n' "$dest" "$sha" "$size"
"""


def create_backup(settings, password, progress=None):
    import paramiko

    def report(stage, **extra):
        if progress:
            progress(stage, **extra)

    host, port, user = settings["host"], int(settings["port"]), settings["user"]
    dest_dir = Path(settings["destination"])
    dest_dir.mkdir(parents=True, exist_ok=True)
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    report("connect", text=f"Подключение к {user}@{host}…")
    client.connect(host, port=port, username=user, password=password, timeout=15,
                   banner_timeout=20, auth_timeout=20, look_for_keys=False, allow_agent=False)
    try:
        transport = client.get_transport()
        transport.set_keepalive(15)
        sftp = client.open_sftp()
        report("connect", text="Проверяю ключ резервного копирования на сервере…")
        # Save the backup key locally under DPAPI (keep an old copy if it changed).
        with sftp.open(REMOTE_KEY, "rb") as fh:
            remote_key = fh.read().decode("utf-8").strip()
        sftp.close()
        if not (32 <= len(remote_key) <= 1024):
            raise RuntimeError("Сервер вернул некорректный ключ резервного копирования")
        old_key = load_secret(KEY_FILE)
        if old_key and old_key != remote_key:
            backup = APP_DIR / f"backup-key-{datetime.now():%Y%m%dT%H%M%S}.dpapi.bak"
            APP_DIR.mkdir(parents=True, exist_ok=True)
            backup.write_bytes(KEY_FILE.read_bytes())
            log(f"previous backup key saved to {backup}")
        if old_key != remote_key:
            save_secret(KEY_FILE, remote_key)
        report("backup", text="Сервер создаёт дамп PostgreSQL, копирует файлы и шифрует архив…")
        _, stdout, stderr = client.exec_command("bash -c " + shlex.quote(remote_script()),
                                                timeout=None)
        channel = stdout.channel
        raw_lines = []
        pending = b""
        out_text = ""
        err = ""
        marker = None
        while True:
            chunk = channel.recv(4096)
            if not chunk:
                break
            out_text += chunk.decode("utf-8", "replace")
            pending += chunk
            while b"\n" in pending:
                raw, pending = pending.split(b"\n", 1)
                line = raw.decode("utf-8", "replace").strip()
                if not line:
                    continue
                raw_lines.append(line)
                if line == "WSBACKUP_STAGE verify":
                    report("server_verify",
                           text="Сервер расшифровывает архив и проверяет SHA-256 и дамп…")
                elif line == "WSBACKUP_STAGE ready":
                    report("server_ready", text="Архив на сервере готов и проверен")
                elif line.startswith("WSBACKUP_READY "):
                    marker = line.split()
        if pending.strip():
            raw_lines.append(pending.decode("utf-8", "replace").strip())
        err = stderr.read().decode("utf-8", "replace")
        code = channel.recv_exit_status()
        if code != 0:
            raise RuntimeError("Ошибка резервного копирования на сервере:\n" + err.strip()[-1500:])
        if not marker or len(marker) != 4:
            raise RuntimeError("Сервер не подтвердил готовность архива:\n" + err.strip()[-800:])
        remote_path, remote_sha, remote_size = marker[1], marker[2], int(marker[3])
        remote_dir, name = remote_path.rsplit("/", 1)
        local_path = dest_dir / name
        if local_path.exists():
            local_path = dest_dir / f"{name[:-10]}-{int(time.time())}.tar.gz.gpg"
        temp_path = local_path.with_suffix(local_path.suffix + ".part")
        report("download", text="Скачивание архива на ПК…", done=0, total=remote_size)
        try:
            # Stream over the SSH channel: one TCP stream instead of per-chunk SFTP round-trips.
            _, cat_out, cat_err = client.exec_command(
                "cat -- " + shlex.quote(remote_path), timeout=None)
            digest = hashlib.sha256()
            done = 0
            last_report = 0.0
            with temp_path.open("wb") as fh:
                while True:
                    chunk = cat_out.read(256 * 1024)
                    if not chunk:
                        break
                    fh.write(chunk)
                    digest.update(chunk)
                    done += len(chunk)
                    now = time.monotonic()
                    if now - last_report >= 0.25 or done >= remote_size:
                        report("download", text="Скачивание архива на ПК…",
                               done=done, total=remote_size)
                        last_report = now
                fh.flush()
                os.fsync(fh.fileno())
            cat_code = cat_out.channel.recv_exit_status()
            if cat_code != 0:
                err = cat_err.read().decode("utf-8", "replace")
                raise RuntimeError("Ошибка скачивания архива: " + err.strip()[-500:])
            report("verify", text="Сверяю SHA-256 скачанного архива с серверным…")
            local_sha = digest.hexdigest()
            if local_sha != remote_sha or os.path.getsize(temp_path) != remote_size:
                raise RuntimeError("SHA-256 скачанного архива не совпал с серверным")
            os.replace(temp_path, local_path)
        except Exception:
            try:
                temp_path.unlink(missing_ok=True)
            except OSError:
                pass
            raise
        report("cleanup", text="Удаляю временную копию на сервере…")
        try:
            _, rm_out, rm_err = client.exec_command(
                "rm -rf -- " + shlex.quote(remote_dir), timeout=30)
            status = rm_out.channel.recv_exit_status()
            if status != 0:
                raise RuntimeError(rm_err.read().decode("utf-8", "replace"))
        except Exception as exc:
            log(f"remote cleanup warning: {exc!r}")
        result = {
            "file": local_path.name,
            "path": str(local_path),
            "sha256": remote_sha,
            "bytes": remote_size,
            "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }
        settings["last_backup"] = result
        save_settings(settings)
        report("done", text="Готово: резервная копия сохранена на ПК", path=str(local_path))
        log(f"backup ok: {local_path} {remote_size} bytes")
        return result
    finally:
        client.close()


def format_duration(seconds):
    seconds = max(0, int(seconds))
    minutes, seconds = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    if hours:
        return f"{hours} ч {minutes:02d} мин"
    if minutes:
        return f"{minutes} мин {seconds:02d} с"
    return f"{seconds} с"


def run_gui():
    import tkinter as tk
    from tkinter import filedialog, messagebox, simpledialog, ttk

    settings = load_settings()
    root = tk.Tk()
    root.title("WorldStore — резервная копия")
    root.geometry("660x620")
    root.minsize(620, 560)
    events = queue.Queue()
    state = {
        "running": False, "stage": None, "started": None, "download": None,
        "speed": None, "last_bytes": 0, "last_time": None, "last_logged_pct": -1,
    }

    tk.Label(root, text="Резервная копия WorldStore", font=("Segoe UI", 15, "bold")).pack(pady=(14, 2))
    tk.Label(root, text=f"Сервер в локальной сети: {settings['user']}@{settings['host']}",
             fg="#555", font=("Segoe UI", 9)).pack()

    status_var = tk.StringVar(value="Нажмите кнопку, чтобы создать копию.")
    tk.Label(root, textvariable=status_var, font=("Segoe UI", 11, "bold"),
             wraplength=620, justify="center").pack(pady=(14, 2))
    detail_var = tk.StringVar(value="")
    tk.Label(root, textvariable=detail_var, fg="#333", font=("Segoe UI", 9),
             wraplength=620, justify="center").pack(pady=(0, 6))
    progress = ttk.Progressbar(root, orient="horizontal", length=600, mode="determinate",
                               maximum=100)
    progress.pack(pady=4, padx=30, fill="x")

    stages_frame = tk.Frame(root)
    stages_frame.pack(pady=(8, 4), padx=32, anchor="w")
    stage_vars = {}
    for key, title in STAGES:
        var = tk.StringVar(value="○  " + title)
        stage_vars[key] = var
        tk.Label(stages_frame, textvariable=var, font=("Segoe UI", 9), anchor="w",
                 fg="#666").pack(anchor="w")

    log_frame = tk.Frame(root)
    log_frame.pack(pady=(6, 4), padx=30, fill="both", expand=True)
    log_text = tk.Text(log_frame, height=8, font=("Consolas", 9), state="disabled",
                       wrap="word", bg="#f7f7f7", relief="solid", borderwidth=1)
    scrollbar = ttk.Scrollbar(log_frame, orient="vertical", command=log_text.yview)
    log_text.configure(yscrollcommand=scrollbar.set)
    log_text.pack(side="left", fill="both", expand=True)
    scrollbar.pack(side="right", fill="y")

    dest_var = tk.StringVar(value=settings["destination"])
    dest_frame = tk.Frame(root)
    dest_frame.pack(pady=(4, 0))
    tk.Label(dest_frame, text="Папка на ПК:", font=("Segoe UI", 9)).pack(side="left")
    tk.Label(dest_frame, textvariable=dest_var, fg="#333", font=("Segoe UI", 9)).pack(
        side="left", padx=6)

    last_var = tk.StringVar()
    last = settings.get("last_backup") or {}
    if last.get("file"):
        last_var.set(f"Последняя копия: {last['file']} ({last.get('created_at', '')})")
    tk.Label(root, textvariable=last_var, fg="#555", font=("Segoe UI", 9),
             wraplength=600).pack(pady=(2, 4))

    controls = tk.Frame(root)
    controls.pack(pady=(2, 12))
    choose_btn = tk.Button(controls, text="Изменить папку…")
    open_btn = tk.Button(controls, text="Открыть папку")
    backup_btn = tk.Button(controls, text="Создать бэкап", font=("Segoe UI", 14, "bold"),
                           bg="#1f6feb", fg="white", activebackground="#1558b0",
                           activeforeground="white", padx=24, pady=10, relief="flat")
    choose_btn.pack(side="left", padx=4)
    open_btn.pack(side="left", padx=4)
    backup_btn.pack(side="left", padx=12)

    def add_log(text):
        stamp = datetime.now().strftime("%H:%M:%S")
        log_text.configure(state="normal")
        log_text.insert("end", f"[{stamp}] {text}\n")
        log_text.see("end")
        log_text.configure(state="disabled")

    def set_stage(stage, state_name):
        title = STAGE_TITLES.get(stage, stage)
        marker = {"pending": "○", "active": "●", "done": "✓", "error": "✗"}.get(state_name, "○")
        stage_vars[stage].set(f"{marker}  {title}")
        order = [k for k, _ in STAGES]
        idx = order.index(stage)
        for key in order:
            if key == stage:
                continue
            current = stage_vars[key].get()
            if state_name == "active" and order.index(key) < idx and current.startswith(("○", "●")):
                stage_vars[key].set("✓  " + STAGE_TITLES[key])
        if state_name == "active":
            status_var.set(title)

    def stage_progress(stage):
        bounds = {"connect": (2, 10), "backup": (10, 38), "server_verify": (38, 52),
                  "download": (52, 90), "verify": (90, 95), "cleanup": (95, 99),
                  "done": (100, 100)}
        return bounds.get(stage, (0, 100))[0]

    def stage_detail_text():
        if not state["running"] or not state["started"]:
            return ""
        elapsed = time.monotonic() - state["started"]
        if state.get("download") and state["stage"] == "download":
            d = state["download"]
            done, total = d["done"], max(1, d["total"])
            pct = 100.0 * done / total
            speed = state.get("speed") or 0
            parts = [f"{done / 1048576:.1f} / {total / 1048576:.1f} МБ ({pct:.1f}%)"]
            if speed > 0:
                parts.append(f"{speed / 1048576:.2f} МБ/с")
                parts.append("осталось ~" + format_duration((total - done) / speed))
            parts.append("прошло " + format_duration(elapsed))
            return " · ".join(parts)
        return f"Этап «{STAGE_TITLES.get(state['stage'], '')}» · прошло {format_duration(elapsed)}"

    def tick():
        if state["running"]:
            detail_var.set(stage_detail_text())
        root.after(500, tick)

    def choose_folder():
        chosen = filedialog.askdirectory(initialdir=dest_var.get() or str(DEFAULT_DEST))
        if chosen:
            settings["destination"] = chosen
            save_settings(settings)
            dest_var.set(chosen)

    def open_folder():
        Path(dest_var.get()).mkdir(parents=True, exist_ok=True)
        os.startfile(dest_var.get())

    def set_running(running, stage=None):
        state["running"] = running
        state["stage"] = stage if stage is not None else state["stage"]
        backup_btn.config(state="disabled" if running else "normal",
                          text="Создаётся…" if running else "Создать бэкап")
        choose_btn.config(state="disabled" if running else "normal")
        if not running:
            detail_var.set("")

    def worker(settings_copy, password):
        try:
            result = create_backup(settings_copy, password,
                                   progress=lambda stage, **kw: events.put((stage, kw)))
            events.put(("ok", result))
        except Exception as exc:
            log(f"backup failed: {exc!r}")
            events.put(("error", str(exc)))

    def start_backup():
        password = load_secret(PASSWORD_FILE)
        if not password:
            password = simpledialog.askstring("Пароль SSH", "Введите пароль SSH:",
                                              show="*", parent=root)
            if not password:
                return
            save_secret(PASSWORD_FILE, password)
        for key, _ in STAGES:
            stage_vars[key].set("○  " + STAGE_TITLES[key])
        log_text.configure(state="normal")
        log_text.delete("1.0", "end")
        log_text.configure(state="disabled")
        progress["value"] = 0
        state.update(running=True, stage=None, started=time.monotonic(), download=None,
                     speed=None, last_bytes=0, last_time=None, last_logged_pct=-1)
        last_var.set("")
        set_running(True)
        threading.Thread(target=worker, args=(dict(settings), password), daemon=True).start()

    def handle_event(event, payload):
        now = time.monotonic()
        if event == "ok":
            set_stage("done", "done")
            progress["value"] = 100
            set_running(False, "done")
            status_var.set("Готово: резервная копия создана")
            detail_var.set(f"Файл: {payload['file']} ({payload['bytes'] / 1048576:.1f} МБ)")
            last_var.set(f"Последняя копия: {payload['file']} ({payload['created_at']})")
            add_log(f"Готово: {payload['path']}")
            messagebox.showinfo("WorldStore", "Резервная копия создана и проверена.\n\n"
                                + payload["path"], parent=root)
            return
        if event == "error":
            if state["stage"]:
                set_stage(state["stage"], "error")
            set_running(False)
            status_var.set("Ошибка резервного копирования")
            detail_var.set(payload if len(payload) < 160 else payload[:157] + "…")
            add_log("Ошибка: " + payload.replace("\n", " | "))
            messagebox.showerror("WorldStore", payload, parent=root)
            return
        if event == "download":
            if state["stage"] != "download":
                set_stage("download", "active")
                state["stage"] = "download"
                state["download"] = {"done": 0, "total": payload.get("total") or 1}
                state["speed"] = None
                state["last_bytes"] = 0
                state["last_time"] = now
                total = payload.get("total") or 1
                add_log(f"Скачивание архива: {total / 1048576:.1f} МБ")
            done, total = payload.get("done", 0), payload.get("total") or 1
            state["download"] = {"done": done, "total": total}
            if state["last_time"] is not None and now > state["last_time"]:
                inst = (done - state["last_bytes"]) / (now - state["last_time"])
                if inst >= 0:
                    state["speed"] = inst if state["speed"] is None else (
                        0.7 * state["speed"] + 0.3 * inst)
            state["last_bytes"] = done
            state["last_time"] = now
            pct = 100.0 * done / total
            progress["value"] = 52 + (90 - 52) * (done / total)
            detail_var.set(stage_detail_text())
            bucket = int(pct // 25)
            if bucket > state["last_logged_pct"] and bucket in (1, 2, 3):
                state["last_logged_pct"] = bucket
                add_log(f"Скачано {done / 1048576:.1f} МБ ({pct:.0f}%)")
            return
        if event == "server_ready":
            add_log(payload.get("text", "Архив готов"))
            return
        if event in STAGE_TITLES:
            text = payload.get("text", "")
            if state["stage"] != event:
                if state["stage"]:
                    set_stage(state["stage"], "done")
                state["stage"] = event
                set_stage(event, "active")
                progress["value"] = stage_progress(event)
                add_log(text or STAGE_TITLES[event])
            elif text:
                detail_var.set(text)
            return

    def poll():
        try:
            while True:
                event, payload = events.get_nowait()
                handle_event(event, payload)
        except queue.Empty:
            pass
        root.after(100, poll)

    backup_btn.config(command=start_backup)
    choose_btn.config(command=choose_folder)
    open_btn.config(command=open_folder)
    tick()
    poll()
    root.mainloop()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--once", action="store_true", help="create one backup without GUI")
    parser.add_argument("--password", help="SSH password (otherwise DPAPI store)")
    parser.add_argument("--destination")
    args = parser.parse_args()
    if args.once:
        settings = load_settings()
        if args.destination:
            settings["destination"] = args.destination
        password = args.password or load_secret(PASSWORD_FILE)
        if not password:
            sys.exit("No SSH password: pass --password once or use GUI")
        last_stage = {"stage": None, "pct": -1}

        def log_progress(stage, **kw):
            if stage == "download":
                total = kw.get("total") or 1
                pct = int(100 * kw.get("done", 0) / total)
                if pct // 20 != last_stage["pct"]:
                    last_stage["pct"] = pct // 20
                    print(f"download {pct}% ({kw.get('done', 0) / 1048576:.1f}/{total / 1048576:.1f} MB)",
                          flush=True)
            elif stage != last_stage["stage"]:
                last_stage["stage"] = stage
                print(f"{stage}: {kw.get('text', '')}", flush=True)

        result = create_backup(settings, password, progress=log_progress)
        print(json.dumps(result, ensure_ascii=False))
    else:
        run_gui()


if __name__ == "__main__":
    main()
