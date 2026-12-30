"""Runs only against temporary folders: python3 tests/test_daily.py"""
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent


@unittest.skipUnless(sys.platform == "darwin", "APFS only")
class Daily(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name).resolve()
        self.home, self.root = base / "home", base / "root"
        (self.home / "Developer").mkdir(parents=True)
        for d in ("a", "b"):
            (self.root / d).mkdir(parents=True)
            (self.root / d / "x").write_bytes(b"z" * 50_000)
            os.utime(self.root / d / "x", (time.time() - 9e5,) * 2)

    def tearDown(self):
        self.tmp.cleanup()

    def run_cli(self, *args):
        return subprocess.run([sys.executable, "-I", str(REPO / "daily.py"), "--no-notify", *args],
                              capture_output=True, text=True, env={**os.environ, "DEVSWEEP_HOME": str(self.home)})

    def test_quiet_when_space_is_fine(self):
        r = self.run_cli("--root", str(self.root), "--warn-gb", "0")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("[notify]", r.stdout)
        self.assertIn("'cloned': 1", r.stdout)

    def test_warns_when_low(self):
        r = self.run_cli("--root", str(self.root), "--warn-gb", "1e9")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("[notify] SSD 空間偏低", r.stdout)

    def test_failure_is_reported(self):
        r = self.run_cli("--root", str(self.root / "missing"))
        self.assertEqual(r.returncode, 1)
        self.assertIn("[notify] devsweep 每日執行失敗", r.stdout)


if __name__ == "__main__":
    unittest.main()
