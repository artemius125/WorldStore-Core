"""Host tests with a temporary state tree and no Docker, database or external requests."""
import json
from pathlib import Path
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from infra import watchdog as w


class WatchdogTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.private = self.root / "private"
        self.private.mkdir()
        self.args = SimpleNamespace(state=self.root, project="demo", recover=True,
                                    webhook_file=None, critical_gib=3, warn_gib=10)
        self.api = ("a" * 64, "started", "unhealthy")
        for name, result in dict(inspect=self.api, command="", db_ready=True, probe="hung",
                                 certificate=40, disk=None, notify=True).items():
            mock = patch.object(w, name, return_value=result)
            setattr(self, name, mock.start())
            self.addCleanup(mock.stop)
        self.integrity = dict(complete=True, missing=0, corrupt=0, errors=0, checked=1)

    def check(self, minute):
        now = 1700000000 + minute * 60
        w.save(self.private / "monitor.json", dict(timestamp=now))
        w.save(self.private / "integrity.json", dict(timestamp=now, **self.integrity))
        return w.run(self.args, now)

    def test_budget_and_restart_only_matching_api(self):
        for minute in range(3):
            result = self.check(minute)
        self.command.assert_called_once_with("docker", "restart", "--time", "10",
                                             self.api[0], timeout=25)
        self.assertEqual(result["restarts_30d"], 1)
        self.assertNotIn(self.api[0], json.dumps(result))
        for minute in range(3, 60):
            result = self.check(minute)
        self.assertEqual(self.command.call_count, 3)
        self.assertIn("restart_limited", result["issues"])
        self.assertIn([1700000120, "restart_attempt"], result["events"])

    def test_guards(self):
        for mock, value in [(self.db_ready, False), (self.certificate, None),
                            (self.disk, "disk_low"), (self.probe, "failed"),
                            (self.inspect, None), (self.probe, "tls")]:
            old = mock.return_value
            mock.return_value = value
            for i in range(4):
                self.check(i)
            mock.return_value = old
        self.args.recover = False
        for i in range(4):
            self.check(i)
        self.args.recover = True
        (self.root / "maintenance").touch()
        for i in range(4):
            self.assertIn("maintenance", self.check(i)["issues"])
        self.command.assert_not_called()

    def test_recheck_and_timeout(self):
        self.check(0)
        self.check(1)
        self.db_ready.side_effect = [True, False]
        self.check(2)
        self.command.assert_not_called()
        self.db_ready.side_effect = None
        self.command.side_effect = subprocess.TimeoutExpired("docker", 25)
        result = self.check(3)
        self.assertIn("restart_failed", result["issues"])
        self.assertEqual(result["restarts_30d"], 0)
        for i in range(4, 8):
            self.check(i)
        self.assertEqual(self.command.call_count, 1)

    def test_notify_dedup_and_recovery(self):
        self.args.webhook_file = Path("unused")
        self.notify.side_effect = [False, True, True]
        self.assertIn("notify_failed", self.check(0)["issues"])
        self.check(1)
        self.args.recover = False
        self.check(2)
        self.assertEqual(self.notify.call_count, 2)
        self.probe.return_value = "ok"
        self.inspect.return_value = (*self.api[:2], "healthy")
        result = self.check(3)
        self.assertEqual(self.notify.call_args.args[1]["state"], "ok")
        self.assertIn([result["timestamp"], "recovered"], result["events"])
        self.check(4)
        self.assertEqual(self.notify.call_count, 3)

    def test_stale_and_integrity(self):
        self.assertEqual(w.reports(self.private, 1700000000), {"metrics_stale", "integrity_stale"})
        self.integrity.update(corrupt=1)
        w.save(self.private / "growth.json", dict(timestamp=1700000000, days_left=5))
        for i in range(4):
            result = self.check(i)
        self.command.assert_not_called()
        self.assertIn("integrity_failed", result["issues"])
        self.assertIn("growth_fast", result["issues"])
        self.assertIn("growth_stale", w.reports(self.private, 1700100000))

    def test_corrupt_state_blocks_restart(self):
        path = self.root / "watchdog-state.json"
        path.write_text("invalid")
        for i in range(4):
            self.assertIn("state_invalid", self.check(i)["issues"])
        self.assertEqual(path.read_text(), "invalid")
        self.command.assert_not_called()


class CertTest(unittest.TestCase):
    def test_ca_file_prefers_private_ca(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            private = root / "private"
            private.mkdir()
            args = SimpleNamespace(state=root)
            (private / "server.crt").write_text("leaf")
            self.assertEqual(w.ca_file(args), private / "server.crt")
            (private / "ca.crt").write_text("ca")
            self.assertEqual(w.ca_file(args), private / "ca.crt")


class DiskTest(unittest.TestCase):
    @patch.object(w.shutil, "disk_usage")
    def test_levels(self, usage):
        for free, expected in [(21, None), (20, "disk_low"), (10, "disk_elevated"),
                               (5, "disk_critical")]:
            usage.return_value = SimpleNamespace(free=free * 2**30, total=100 * 2**30)
            args = SimpleNamespace(state=Path("."), warn_gib=10, critical_gib=3)
            self.assertEqual(w.disk(args), expected)
        args.critical_gib = 25
        args.warn_gib = 35
        usage.return_value.free = 21 * 2**30
        self.assertEqual(w.disk(args), "disk_critical")
