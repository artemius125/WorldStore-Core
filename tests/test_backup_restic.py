import os
import subprocess
from pathlib import Path

import pytest

from infra import restic_backup as rb


PASSWORD = "a" * 64
ADMIN_PASSWORD = "b" * 64
DB_PASSWORD = "c" * 64


def make_env(tmp_path, monkeypatch):
    state = tmp_path / "state"
    (state / "data" / "files" / "ab").mkdir(parents=True)
    (state / "private").mkdir(parents=True)
    (state / "data" / "files" / "ab" / ("ab" + "0" * 62)).write_bytes(b"blob")
    (state / "private" / "owner.token").write_text(PASSWORD, encoding="ascii")
    envfile = tmp_path / "live.env"
    envfile.write_text(
        "WS_PROJECT=ws-live\n"
        f"WS_STATE_DIR={state}\n"
        f"WS_ADMIN_PASSWORD={ADMIN_PASSWORD}\n"
        f"WS_DB_PASSWORD={DB_PASSWORD}\n", encoding="utf-8")
    key = tmp_path / "restic.key"
    key.write_text(PASSWORD + "\n", encoding="ascii")
    repo = tmp_path / "restic-repo"
    repo.mkdir()
    (repo / "config").write_text("{}", encoding="ascii")
    if os.name != "nt":
        envfile.chmod(0o600)
        key.chmod(0o600)
    monkeypatch.setenv("RESTIC_BIN", "restic")
    return envfile, state, key, repo


class FakeRun:
    def __init__(self, restore_tree=None, fail_on=None, running=True):
        self.calls = []
        self.restore_tree = restore_tree
        self.fail_on = fail_on
        self.running = running

    def __call__(self, args, *, cwd=None, stdin_path=None, stdout_path=None,
                 capture=False, check=True):
        args = [str(arg) for arg in args]
        self.calls.append({"args": args, "cwd": cwd, "stdin": stdin_path,
                           "stdout": stdout_path, "capture": capture})
        if self.fail_on and self.fail_on(args):
            raise rb.BackupError("simulated failure")
        if "cat" in args and "config" in args:
            return subprocess.CompletedProcess(args, 0, b"", b"")
        if args[:2] == ["docker", "ps"]:
            return subprocess.CompletedProcess(args, 0, b"", b"")
        if args[0] == "docker" and "ps" in args and "--status" in args:
            return subprocess.CompletedProcess(args, 0, b"api-1\n" if self.running else b"", b"")
        if "pg_dump" in args:
            Path(stdout_path).write_bytes(b"PGDMP")
            return subprocess.CompletedProcess(args, 0, b"", b"")
        if "pg_restore" in args and "-l" in args:
            assert Path(stdin_path).read_bytes() == b"PGDMP"
            return subprocess.CompletedProcess(args, 0, b"", b"")
        if "backup" in args and args[0] == "restic":
            stage = Path(cwd)
            assert (stage / "db.dump").read_bytes() == b"PGDMP"
            assert (stage / "state.env").is_file()
            assert (stage / "data" / "files" / "ab" / ("ab" + "0" * 62)).read_bytes() == b"blob"
            assert (stage / "private" / "owner.token").is_file()
        if "restore" in args and args[0] == "restic":
            target = Path(args[args.index("--target") + 1]) / "home" / "user" / "state" / ".restic-stage.test"
            (target / "private").mkdir(parents=True)
            (target / "data" / "files").mkdir(parents=True)
            (target / "private" / "owner.token").write_text(PASSWORD, encoding="ascii")
            (target / "db.dump").write_bytes(b"PGDMP")
            (target / "state.env").write_text(
                f"WS_ADMIN_PASSWORD={ADMIN_PASSWORD}\nWS_DB_PASSWORD={DB_PASSWORD}\n",
                encoding="utf-8")
        return subprocess.CompletedProcess(args, 0, b"", b"")


def test_backup_incremental_snapshot_and_retention(tmp_path, monkeypatch):
    envfile, state, key, repo = make_env(tmp_path, monkeypatch)
    fake = FakeRun()
    monkeypatch.setattr(rb, "run", fake)

    assert rb.backup(envfile, repo, key) == "ok"
    commands = [call["args"] for call in fake.calls]
    assert commands[0][0] == "restic" and "cat" in commands[0]
    stop = commands.index(rb.compose(envfile, "ws-live", "stop", "api"))
    start = commands.index(rb.compose(envfile, "ws-live", "up", "-d", "--wait", "api"))
    snapshot = next(i for i, args in enumerate(commands)
                    if args[0] == "restic" and "backup" in args)
    assert stop < snapshot < start
    backup_call = fake.calls[snapshot]
    stage = Path(backup_call["cwd"])
    assert not stage.exists()
    assert "--host" in commands[snapshot] and "worldstore" in commands[snapshot]
    assert "--ignore-ctime" in commands[snapshot]
    forget = next(args for args in commands if args[0] == "restic" and "forget" in args)
    assert forget[forget.index("--keep-daily") + 1] == "7"
    assert forget[forget.index("--keep-weekly") + 1] == "2"
    assert forget[forget.index("--group-by") + 1] == "host,tags"
    assert "--prune" in forget
    assert any(args[0] == "restic" and "check" in args for args in commands)
    assert not (state / ".restic-stage").exists()


def test_backup_restarts_api_and_cleans_stage_on_failure(tmp_path, monkeypatch):
    envfile, state, key, repo = make_env(tmp_path, monkeypatch)
    fake = FakeRun(fail_on=lambda args: args[0] == "restic" and "backup" in args)
    monkeypatch.setattr(rb, "run", fake)

    with pytest.raises(rb.BackupError, match="simulated"):
        rb.backup(envfile, repo, key)
    commands = [call["args"] for call in fake.calls]
    assert rb.compose(envfile, "ws-live", "stop", "api") in commands
    assert rb.compose(envfile, "ws-live", "up", "-d", "--wait", "api") in commands
    assert not (state / ".restic-stage").exists()


def test_backup_does_not_start_api_if_it_was_stopped(tmp_path, monkeypatch):
    envfile, _, key, repo = make_env(tmp_path, monkeypatch)
    fake = FakeRun(running=False)
    monkeypatch.setattr(rb, "run", fake)

    assert rb.backup(envfile, repo, key) == "ok"
    commands = [call["args"] for call in fake.calls]
    assert rb.compose(envfile, "ws-live", "stop", "api") not in commands
    assert rb.compose(envfile, "ws-live", "up", "-d", "--wait", "api") not in commands


def test_backup_rejects_repo_inside_state_and_missing_repo(tmp_path, monkeypatch):
    envfile, state, key, _ = make_env(tmp_path, monkeypatch)
    fake = FakeRun()
    monkeypatch.setattr(rb, "run", fake)

    inside = state / "restic"
    inside.mkdir()
    (inside / "config").write_text("{}", encoding="ascii")
    with pytest.raises(rb.BackupError, match="внутри state"):
        rb.backup(envfile, inside, key)
    with pytest.raises(rb.BackupError, match="не инициализирован"):
        rb.backup(envfile, tmp_path / "empty-repo", key)
    assert fake.calls == []


def test_init_repo_and_duplicate(tmp_path, monkeypatch):
    envfile, _, key, _ = make_env(tmp_path, monkeypatch)
    fake = FakeRun()
    monkeypatch.setattr(rb, "run", fake)
    new_repo = tmp_path / "new-repo"
    rb.init_repo(envfile, new_repo, key)
    assert any(call["args"][0] == "restic" and "init" in call["args"] for call in fake.calls)
    (new_repo / "config").write_text("{}", encoding="ascii")
    with pytest.raises(rb.BackupError, match="уже инициализирован"):
        rb.init_repo(envfile, new_repo, key)


def test_restore_builds_isolated_project(tmp_path, monkeypatch):
    _, _, key, repo = make_env(tmp_path, monkeypatch)
    fake = FakeRun()
    monkeypatch.setattr(rb, "run", fake)
    state = tmp_path / "ws-restore-1"

    rb.restore(repo, key, "latest", state, "ws-restore-1", port=28749)
    assert (state / "private" / "owner.token").is_file()
    assert (state / "data" / "files").is_dir()
    envfile = state / "restore.env"
    env = envfile.read_text(encoding="utf-8")
    assert "WS_PROJECT=ws-restore-1" in env
    assert "WS_PORT=28749" in env
    assert f"WS_STATE_DIR={state}" in env
    assert "WS_ADMIN_PASSWORD=" + ADMIN_PASSWORD in env
    commands = [call["args"] for call in fake.calls]
    assert any(args[:2] == ["docker", "ps"] for args in commands)
    assert any("restore" in args and args[0] == "restic" for args in commands)
    assert any("infra.verify_files" in args for args in commands)
    assert any(any("check_runtime" in part for part in args) for args in commands)
    assert not any(tmp_path.glob(".restic-restore.*"))


def test_restore_rejects_existing_target_and_bad_project(tmp_path, monkeypatch):
    _, _, key, repo = make_env(tmp_path, monkeypatch)
    fake = FakeRun()
    monkeypatch.setattr(rb, "run", fake)
    state = tmp_path / "exists"
    state.mkdir()
    with pytest.raises(rb.BackupError, match="уже существует"):
        rb.restore(repo, key, "latest", state, "ws-restore-1")
    with pytest.raises(rb.BackupError, match="ws-restore-"):
        rb.restore(repo, key, "latest", tmp_path / "new", "ws-live")
    assert fake.calls == []
