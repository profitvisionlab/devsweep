"""Runs only against temporary folders: python3 tests/test_scan.py"""
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
OLD = time.time() - 30 * 86400
ENV = {**os.environ, "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_SYSTEM": "/dev/null",
       "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}


class Scan(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name).resolve() / "home"
        self.dev = self.home / "Developer"
        self.dev.mkdir(parents=True)

    def tearDown(self):
        self.tmp.cleanup()

    def put(self, base, *files, age=OLD):
        for rel in files:
            p = base / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text("x")
            os.utime(p, (age, age))

    def files(self):
        return sorted(str(p) for p in self.home.rglob("*") if ".devsweep" not in p.parts)

    def scan(self, *args):
        r = subprocess.run([sys.executable, "-I", str(REPO / "devsweep.py"), "scan", *args],
                           capture_output=True, text=True, env={**ENV, "DEVSWEEP_HOME": str(self.home)})
        self.assertEqual(r.returncode, 0, r.stderr)
        runs = list((self.home / ".devsweep" / "runs").glob("*.json"))
        self.assertEqual(len(runs), 1)
        return json.loads(runs[0].read_text())

    def test_classifies_and_changes_nothing(self):
        self.put(self.dev / "npm", "package.json", "package-lock.json", "node_modules/a/index.js")
        self.put(self.dev / "nolock", "package.json", "node_modules/a/index.js")
        self.put(self.dev / "pnpm", "package.json", "pnpm-lock.yaml", "node_modules/.modules.yaml")
        self.put(self.dev / "active", "package.json", "package-lock.json", "node_modules/a/index.js")
        self.put(self.dev / "active", "src.js", age=time.time())
        before = self.files()
        run = self.scan()
        got = {Path(c["project_root"]).name: c["decision"] for c in run["candidates"]}
        self.assertEqual(got, {"npm": "rebuildable", "nolock": "skip-no-evidence",
                               "pnpm": "skip-apfs-clone", "active": "skip-active"})
        self.assertEqual(next(c["rebuild_cmd"] for c in run["candidates"] if c["decision"] == "rebuildable"), "npm ci")
        self.assertEqual(run["acted"], [])
        self.assertEqual(before, self.files())

    def test_agent_state_and_protected_paths_are_not_candidates(self):
        for base in (self.home / ".codex" / "p", self.home / ".claude" / "p", self.dev / "keep", self.dev / "app"):
            self.put(base, "package.json", "package-lock.json", "node_modules/a/index.js")
        run = self.scan("--root", str(self.home), "--protect", str(self.dev / "keep"))
        self.assertEqual([Path(c["project_root"]).name for c in run["candidates"]], ["app"])

    def test_run_is_committed(self):
        self.put(self.dev / "npm", "package.json", "package-lock.json", "node_modules/a/index.js")
        self.scan()
        state = self.home / ".devsweep"
        log = subprocess.run(["git", "-C", str(state), "log", "--format=%s"], capture_output=True, text=True, env=ENV)
        self.assertTrue(log.stdout.startswith("scan "), log.stdout + log.stderr)
        self.assertEqual(len((state / "ledger.jsonl").read_text().splitlines()), 1)


if __name__ == "__main__":
    unittest.main()
