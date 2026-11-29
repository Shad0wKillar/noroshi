import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from keepalive_monitor import mail, store


class MonitorTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.dbpath = self.root / "registry"
        self.log = self.root / "keepalive.log"
        self.log.write_text("old FAIL ignored\n")
        self.db = store.connect(self.dbpath)
        self.addCleanup(self.db.close)

    def cli(self, *args, code=0):
        env = {k: v for k, v in os.environ.items() if not k.startswith("KA_") and k not in {"Sender", "Receiver", "SMTP"}}
        proc = subprocess.run([sys.executable, "-m", "keepalive_monitor", "--db", self.dbpath, *args],
                              capture_output=True, text=True, env=env)
        self.assertEqual(proc.returncode, code, proc.stderr)
        return proc.stdout

    def append(self, text):
        with self.log.open("a") as file:
            file.write(text)

    def count(self):
        return self.db.execute("SELECT count(*) FROM alerts").fetchone()[0]

    def test_log_episodes_partial_lines_restart_and_detach(self):
        self.cli("attach-log", "huggy", self.log)
        self.cli("check")
        self.append("ts OK ready\nts next request in 140 min\nts FAI")
        self.cli("check")
        self.assertIn("ok", self.cli("list"))
        self.append("L api\nts ERROR repeated\nts OK recovered\nts FAIL again\n")
        self.cli("check", code=2)  # no SMTP settings
        self.cli("check", code=2)
        self.assertEqual(self.count(), 2)
        self.cli("detach", "huggy")
        self.assertEqual(self.count(), 0)
        self.assertTrue(self.log.exists())

    def test_stale_missing_recovery_rotation_and_truncation(self):
        self.cli("attach-log", "job", self.log, "--stale-after", "60")
        self.db.execute("UPDATE jobs SET heartbeat=0")
        self.cli("check", code=2)
        self.assertIn("silence", self.cli("list"))
        self.log.unlink()
        self.cli("check", code=2)
        self.assertIn("log check failed", self.cli("list"))
        self.log.write_text("ts OK first\n")
        self.cli("check", code=2)
        self.log.write_text("ts ERROR replacement file content\n")
        self.cli("check", code=2)
        self.assertEqual(self.count(), 2)

    def test_command_and_delivery_retry(self):
        self.cli("attach-command", "cli", "--", sys.executable, "-c", "raise SystemExit(9)")
        self.cli("run", "cli", code=1)
        self.assertIn("exit status 9", self.cli("list"))
        def outage(row):
            raise ConnectionError("offline")
        with self.assertRaises(ConnectionError):
            mail.deliver(self.db, outage)
        sent = []
        mail.deliver(self.db, lambda row: sent.append(row["name"]))
        mail.deliver(self.db, lambda row: sent.append(row["name"]))
        self.assertEqual(sent, ["cli"])
        self.assertEqual(self.count(), 0)

    def test_timeout_launch_error_and_success(self):
        self.cli("attach-command", "--timeout", "1", "slow", sys.executable, "-c", "import time; time.sleep(8)")
        self.cli("run", "slow", code=1)
        self.cli("attach-command", "missing", str(self.root / "missing"))
        self.cli("run", "missing", code=1)
        self.cli("attach-command", "--cwd", self.root, "ok", sys.executable, "-c",
                 "from pathlib import Path; assert Path('keepalive.log').exists()")
        self.cli("run", "ok")
        self.assertEqual(self.count(), 2)

    def test_custom_adapter_and_duplicate(self):
        self.cli("attach-log", "worker", self.log, "--failure", "^down$", "--success", "^up$")
        self.cli("attach-log", "worker", self.log, code=2)
        self.append("down\n")
        self.cli("check", code=2)
        self.assertEqual(self.count(), 1)
        self.cli("attach-log", "bad", self.log, "--failure", "[", code=2)
