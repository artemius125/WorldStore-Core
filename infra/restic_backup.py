"""Encrypted incremental backups of WorldStore 3 with restic.

Runs on the Docker host as the Compose operator. A snapshot contains a
PostgreSQL dump, private/, data/ and the protected env file. The API is
paused only while the snapshot is being staged and uploaded, so the database
and immutable file blobs always match.
"""
import argparse
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
from contextlib import ExitStack, contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REMOTE_PREFIXES = ("sftp:", "rest:", "s3:", "b2:", "gs:", "azure:", "rclone:", "swift:")
ENV_LINE = re.compile(r"^([A-Z_][A-Z0-9_]*)=(.*)$")
PROJECT = re.compile(r"^[a-z0-9][a-z0-9_.-]*$")
HEX_PASSWORD = re.compile(r"^[a-f0-9]{64}$")
SNAPSHOT = re.compile(r"^(?:latest|[0-9a-fA-F]{4,64})$")
REQUIRED = ("db.dump", "state.env", "private", "data")


class BackupError(RuntimeError):
    pass


def _private_file(path, minimum, label):
    path = Path(path)
    if not path.is_absolute():
        raise BackupError(f"{label}: нужен абсолютный путь")
    if not path.is_file():
        raise BackupError(f"{label} не найден: {path}")
    if os.name != "nt":
        info = path.stat()
        if info.st_uid != os.getuid():
            raise BackupError(f"{label} должен принадлежать текущему пользователю")
        if stat.S_IMODE(info.st_mode) != 0o600:
            raise BackupError(f"{label} должен иметь права 600")
    if path.stat().st_size < minimum:
        raise BackupError(f"{label} слишком мал (минимум {minimum} байт)")
    return path


def parse_env(path):
    values = {}
    for raw in Path(path).read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        match = ENV_LINE.match(line)
        if not match:
            continue
        key, value = match.groups()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        values[key] = value
    return values


def load_env(path):
    path = _private_file(path, 1, "Env-файл")
    values = parse_env(path)
    state = values.get("WS_STATE_DIR", "")
    project = values.get("WS_PROJECT", "")
    if not Path(state).is_absolute() or not Path(state).is_dir():
        raise BackupError("В env-файле нет корректного WS_STATE_DIR")
    if not (Path(state) / "data").is_dir() or not (Path(state) / "private").is_dir():
        raise BackupError("В WS_STATE_DIR должны быть каталоги data и private")
    if not PROJECT.fullmatch(project):
        raise BackupError("В env-файле нет корректного WS_PROJECT")
    return path, values


def load_key(path):
    return _private_file(path, 32, "Ключ restic")


def is_remote_repo(repo):
    repo = str(repo)
    return "://" in repo or repo.startswith(REMOTE_PREFIXES)


def prepared_repo(repo, state=None, init=False):
    if not repo:
        raise BackupError("Не указан репозиторий restic")
    repo = str(repo)
    if is_remote_repo(repo):
        return repo
    path = Path(repo)
    if not path.is_absolute():
        raise BackupError("Путь к репозиторию restic должен быть абсолютным")
    resolved = path.resolve()
    if state is not None:
        state_path = Path(state).resolve()
        if resolved == state_path or state_path in resolved.parents:
            raise BackupError("Репозиторий restic не должен находиться внутри state")
    if init:
        resolved.mkdir(mode=0o700, parents=True, exist_ok=True)
        if (resolved / "config").exists():
            raise BackupError(f"Репозиторий уже инициализирован: {resolved}")
    elif not resolved.is_dir() or not (resolved / "config").is_file():
        raise BackupError(f"Репозиторий restic не найден или не инициализирован: {resolved}")
    return str(resolved)


def restic(repo, key):
    binary = os.environ.get("RESTIC_BIN", "restic")
    return [binary, "-r", repo, "--password-file", str(key)]


def redact(args):
    return [re.sub(r"postgresql://\S+", "postgresql://***", str(arg)) for arg in args]


def run(args, *, cwd=None, stdin_path=None, stdout_path=None, capture=False, check=True):
    args = [str(arg) for arg in args]
    with ExitStack() as stack:
        stdin = stack.enter_context(open(stdin_path, "rb")) if stdin_path else None
        stdout = None
        if stdout_path:
            stdout = stack.enter_context(open(stdout_path, "wb"))
        elif capture:
            stdout = subprocess.PIPE
        try:
            proc = subprocess.run(
                args, cwd=cwd, stdin=stdin, stdout=stdout,
                stderr=subprocess.PIPE if capture else None, check=False)
        except OSError as exc:
            raise BackupError(f"Не удалось запустить {args[0]}: {exc}") from None
    if check and proc.returncode != 0:
        detail = ""
        if capture and proc.stderr:
            detail = ": " + proc.stderr.decode("utf-8", "replace").strip()[-1500:]
        raise BackupError(
            f"Команда завершилась с ошибкой ({proc.returncode}): "
            f"{' '.join(redact(args))}{detail}")
    return proc


def text(proc):
    return (proc.stdout or b"").decode("utf-8", "replace")


def compose(envfile, project, *args):
    return ["docker", "compose", "-p", project, "--env-file", str(envfile),
            "-f", str(ROOT / "infra" / "compose.yaml"), *args]


def link_tree(src, dst):
    src, dst = Path(src), Path(dst)
    for folder, _, files in os.walk(src):
        relative = Path(folder).relative_to(src)
        target = dst / relative
        target.mkdir(mode=0o700, parents=True, exist_ok=True)
        for name in files:
            source = Path(folder) / name
            destination = target / name
            try:
                os.link(source, destination)
            except OSError:
                shutil.copy2(source, destination)


@contextmanager
def backup_lock(path):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    handle = path.open("a+")
    try:
        import fcntl
    except ImportError:
        fcntl = None
    acquired = True
    if fcntl is not None:
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            acquired = False
    try:
        yield acquired
    finally:
        if fcntl is not None and acquired:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        handle.close()


def api_running(envfile, project):
    proc = run(compose(envfile, project, "ps", "--status", "running", "-q", "api"),
               capture=True)
    return bool(text(proc).strip())


def start_api(envfile, project):
    run(compose(envfile, project, "up", "-d", "--wait", "api"))


def stage_snapshot(stage, envfile, state, project):
    stage = Path(stage)
    stage.mkdir(mode=0o700, parents=True, exist_ok=True)
    dump = stage / "db.dump"
    run(compose(envfile, project, "exec", "-T", "db", "pg_dump", "-U", "postgres", "-Fc", "ws"),
        stdout_path=dump)
    if not dump.is_file() or dump.stat().st_size == 0:
        raise BackupError("pg_dump не создал дамп базы")
    run(compose(envfile, project, "exec", "-T", "db", "pg_restore", "-l"),
        stdin_path=dump, capture=True)
    env_copy = stage / "state.env"
    shutil.copyfile(envfile, env_copy)
    if os.name != "nt":
        env_copy.chmod(0o600)
    link_tree(Path(state) / "data", stage / "data")
    link_tree(Path(state) / "private", stage / "private")


def backup(envfile, repo, key, keep_daily=7, keep_weekly=2):
    envfile, env = load_env(envfile)
    key = load_key(key)
    state = Path(env["WS_STATE_DIR"])
    project = env["WS_PROJECT"]
    if keep_daily < 0 or keep_weekly < 0 or (keep_daily == 0 and keep_weekly == 0):
        raise BackupError("Политика хранения должна оставлять хотя бы один снимок")
    repo = prepared_repo(repo, state=state)
    base = restic(repo, key)
    # Fail before stopping API if the repository is unreachable or wrong.
    run(base + ["cat", "config"], capture=True)

    with backup_lock(state / "private" / "backup-restic.lock") as acquired:
        if not acquired:
            print("Бэкап restic уже выполняется, пропускаю запуск.", flush=True)
            return "skipped"
        running = api_running(envfile, project)
        stopped = False
        try:
            if running:
                print("Останавливаю API на время согласованного снимка...", flush=True)
                run(compose(envfile, project, "stop", "api"))
                stopped = True
            # A stable path plus --ignore-ctime lets restic reuse the parent
            # snapshot for hardlinked immutable blobs instead of re-reading
            # the whole CAS every run.
            stage = state / ".restic-stage"
            if stage.exists():
                shutil.rmtree(stage)
            stage.mkdir(mode=0o700)
            try:
                stage_snapshot(stage, envfile, state, project)
                print("Сохраняю снимок в restic...", flush=True)
                run(base + ["backup", "--host", project, "--tag", "worldstore",
                            "--tag", "daily", "--ignore-ctime",
                            "db.dump", "state.env", "data", "private"],
                    cwd=stage)
            finally:
                shutil.rmtree(stage, ignore_errors=True)
        finally:
            if stopped:
                try:
                    start_api(envfile, project)
                except Exception as exc:
                    if sys.exc_info()[0] is None:
                        raise
                    print(f"Не удалось запустить API после бэкапа: {exc}", file=sys.stderr)

        print("Применяю политику хранения и проверяю репозиторий...", flush=True)
        run(base + ["forget", "--host", project, "--tag", "worldstore",
                    "--group-by", "host,tags",
                    "--keep-daily", str(keep_daily), "--keep-weekly", str(keep_weekly),
                    "--prune"])
        run(base + ["check"])
    print("Бэкап restic завершён и проверен.", flush=True)
    return "ok"


def init_repo(envfile, repo, key):
    _, env = load_env(envfile)
    key = load_key(key)
    state = Path(env["WS_STATE_DIR"])
    repo = prepared_repo(repo, state=state, init=True)
    run(restic(repo, key) + ["init"])
    print("Репозиторий restic инициализирован.", flush=True)


def check_repo(envfile, repo, key, read_data=False):
    _, env = load_env(envfile)
    key = load_key(key)
    state = Path(env["WS_STATE_DIR"])
    repo = prepared_repo(repo, state=state)
    args = ["check"] + (["--read-data"] if read_data else [])
    run(restic(repo, key) + args)
    print("Проверка restic завершена.", flush=True)


def snapshots(envfile, repo, key):
    _, env = load_env(envfile)
    key = load_key(key)
    state = Path(env["WS_STATE_DIR"])
    repo = prepared_repo(repo, state=state)
    run(restic(repo, key) + ["snapshots"])


def snapshot_root(target):
    matches = [path.parent for path in Path(target).rglob("db.dump")
               if all((path.parent / name).exists() for name in REQUIRED)]
    if len(matches) != 1:
        raise BackupError("В снимке restic не найден ожидаемый набор db.dump/state.env/data/private")
    return matches[0]


def restore(repo, key, snapshot, state, project, port=28743):
    key = load_key(key)
    repo = prepared_repo(repo)
    if not SNAPSHOT.fullmatch(snapshot or ""):
        raise BackupError("Некорректный идентификатор снимка (укажите latest или SHA)")
    if not re.fullmatch(r"ws-restore-[a-z0-9-]+", project or ""):
        raise BackupError("Проект восстановления должен начинаться с ws-restore-")
    if not 1000 <= int(port) <= 99999:
        raise BackupError("Некорректный порт восстановления")
    state = Path(state)
    if not state.is_absolute():
        raise BackupError("Путь состояния восстановления должен быть абсолютным")
    if state.exists():
        raise BackupError(f"Каталог восстановления уже существует: {state}")
    if not state.parent.is_dir():
        raise BackupError(f"Родительский каталог не существует: {state.parent}")
    existing = run(["docker", "ps", "-aq", "--filter",
                    f"label=com.docker.compose.project={project}"], capture=True)
    if text(existing).strip():
        raise BackupError(f"Проект {project} уже существует")

    base = restic(repo, key)
    tmp = Path(tempfile.mkdtemp(prefix=".restic-restore.", dir=state.parent))
    try:
        run(base + ["restore", snapshot, "--target", str(tmp)])
        root = snapshot_root(tmp)
        values = parse_env(root / "state.env")
        for name in ("WS_ADMIN_PASSWORD", "WS_DB_PASSWORD"):
            if not HEX_PASSWORD.fullmatch(values.get(name, "")):
                raise BackupError(f"В state.env нет корректного {name}")
        state.mkdir(mode=0o700)
        shutil.move(str(root / "private"), str(state / "private"))
        shutil.move(str(root / "data"), str(state / "data"))
        restore_env = state / "restore.env"
        uid = os.getuid() if hasattr(os, "getuid") else 0
        gid = os.getgid() if hasattr(os, "getgid") else 0
        restore_env.write_text(
            f"WS_ADMIN_PASSWORD={values['WS_ADMIN_PASSWORD']}\n"
            f"WS_DB_PASSWORD={values['WS_DB_PASSWORD']}\n"
            f"WS_STATE_DIR={state}\n"
            f"WS_PROJECT={project}\n"
            "WS_TARGET=runtime\n"
            f"WS_UID={uid}\n"
            f"WS_GID={gid}\n"
            "WORLDSTORE_BIND=127.0.0.1\n"
            f"WS_PORT={int(port)}\n", encoding="utf-8")
        if os.name != "nt":
            restore_env.chmod(0o600)
        dc = lambda *args: compose(restore_env, project, *args)
        admin_url = f"postgresql://postgres:{values['WS_ADMIN_PASSWORD']}@db:5432/ws"
        run(dc("build", "api"), cwd=ROOT)
        run(dc("up", "-d", "--wait", "db"), cwd=ROOT)
        run(dc("run", "-T", "--rm", "--no-deps",
               "-e", f"WS_ADMIN_DATABASE_URL={admin_url}", "-e", "WS_ROLE_ONLY=1",
               "api", "python", "-m", "infra.init"), cwd=ROOT)
        run(dc("exec", "-T", "db", "pg_restore", "--single-transaction",
               "--exit-on-error", "-U", "postgres", "-d", "ws"),
            stdin_path=root / "db.dump", cwd=ROOT)
        run(dc("run", "-T", "--rm", "--no-deps",
               "-e", f"WS_ADMIN_DATABASE_URL={admin_url}",
               "api", "python", "-m", "infra.verify_files"), cwd=ROOT)
        run(dc("run", "-T", "--rm", "--no-deps", "api", "python", "-c",
               "from ws.db import check_runtime; check_runtime()"), cwd=ROOT)
        run(dc("up", "-d", "--wait", "api"), cwd=ROOT)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print(f"Восстановлено в {state} (проект {project}, порт {port}).", flush=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Зашифрованные инкрементальные бэкапы WorldStore через restic")
    sub = parser.add_subparsers(dest="command", required=True)

    init_parser = sub.add_parser("init", help="инициализировать репозиторий restic")
    init_parser.add_argument("envfile")
    init_parser.add_argument("repo")
    init_parser.add_argument("key")

    backup_parser = sub.add_parser("backup", help="сделать снимок и применить хранение")
    backup_parser.add_argument("envfile")
    backup_parser.add_argument("repo")
    backup_parser.add_argument("key")
    backup_parser.add_argument("--keep-daily", type=int, default=7)
    backup_parser.add_argument("--keep-weekly", type=int, default=2)

    check_parser = sub.add_parser("check", help="проверить целостность репозитория")
    check_parser.add_argument("envfile")
    check_parser.add_argument("repo")
    check_parser.add_argument("key")
    check_parser.add_argument("--read-data", action="store_true")

    snapshots_parser = sub.add_parser("snapshots", help="показать снимки")
    snapshots_parser.add_argument("envfile")
    snapshots_parser.add_argument("repo")
    snapshots_parser.add_argument("key")

    restore_parser = sub.add_parser("restore", help="восстановить снимок в новый проект")
    restore_parser.add_argument("repo")
    restore_parser.add_argument("key")
    restore_parser.add_argument("snapshot")
    restore_parser.add_argument("state")
    restore_parser.add_argument("project")
    restore_parser.add_argument("port", nargs="?", type=int, default=28743)

    args = parser.parse_args(argv)
    try:
        if args.command == "init":
            init_repo(args.envfile, args.repo, args.key)
        elif args.command == "backup":
            backup(args.envfile, args.repo, args.key,
                   keep_daily=args.keep_daily, keep_weekly=args.keep_weekly)
        elif args.command == "check":
            check_repo(args.envfile, args.repo, args.key, read_data=args.read_data)
        elif args.command == "snapshots":
            snapshots(args.envfile, args.repo, args.key)
        elif args.command == "restore":
            restore(args.repo, args.key, args.snapshot, args.state,
                    args.project, port=args.port)
    except BackupError as exc:
        print(f"Ошибка: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
