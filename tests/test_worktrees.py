"""Runs only against temporary repos: python3 tests/test_worktrees.py"""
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
ENV = {**os.environ, "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_SYSTEM": "/dev/null", "GIT_OPTIONAL_LOCKS": "0",
       "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}


class Worktrees(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name).resolve()
        self.home, self.dev = base / "home", base / "dev"
        self.home.mkdir()
        self.repo = self.dev / "app"
        self.repo.mkdir(parents=True)
        self.git(base, "init", "-q", "--bare", "remote.git")
        self.git(self.repo, "init", "-q", "-b", "main")
        (self.repo / ".gitignore").write_text(".env\nnode_modules/\n")
        self.git(self.repo, "add", "-A")
        self.git(self.repo, "commit", "-q", "-m", "one")
        self.git(self.repo, "remote", "add", "origin", str(base / "remote.git"))
        self.git(self.repo, "push", "-q", "origin", "main")

    def tearDown(self):
        self.tmp.cleanup()

    def git(self, where, *args):
        return subprocess.run(["git", "-C", str(where), *args], check=True, capture_output=True, text=True, env=ENV).stdout.strip()

    def add(self, name, where=".worktrees"):
        wt = self.dev / where / name
        self.git(self.repo, "worktree", "add", "-q", "-b", name, str(wt), "main")
        return wt

    def age(self, wt):
        g = Path(self.git(wt, "rev-parse", "--absolute-git-dir"))
        for p in (g / "logs" / "HEAD", g / "index", wt):
            os.utime(p, (OLD, OLD))

    def run_cli(self, *args):
        r = subprocess.run([sys.executable, "-I", str(REPO / "devsweep.py"), "worktrees", "--root", str(self.dev), *args],
                           capture_output=True, text=True, env={**ENV, "DEVSWEEP_HOME": str(self.home)})
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout

    def test_only_safe_worktrees_go(self):
        safe = self.add("safe")
        (safe / "node_modules").mkdir()
        (safe / "node_modules" / "x").write_text("x")
        keep = {}
        keep["edited"] = self.add("edited")
        (keep["edited"] / ".gitignore").write_text("changed")
        keep["untracked"] = self.add("untracked")
        (keep["untracked"] / "note.md").write_text("n")
        keep["env"] = self.add("env")
        (keep["env"] / ".env").write_text("SECRET=1")
        keep["unpushed"] = self.add("unpushed")
        (keep["unpushed"] / "f").write_text("f")
        self.git(keep["unpushed"], "add", "-A")
        self.git(keep["unpushed"], "commit", "-q", "-m", "local")
        keep["elsewhere"] = self.add("elsewhere", where="other")
        keep["locked"] = self.add("locked")
        self.git(self.repo, "worktree", "lock", str(keep["locked"]))
        keep["busy"] = self.add("busy")
        for wt in (safe, *keep.values()):
            self.age(wt)
        keep["recent"] = self.add("recent")

        out = self.run_cli()
        self.assertIn("2 removable", out)  # nothing holds "busy" yet
        self.assertTrue(safe.exists())
        self.assertFalse((self.home / ".devsweep").exists())

        holder = subprocess.Popen(["sleep", "60"], cwd=keep["busy"])
        try:
            out = self.run_cli("--yes")
        finally:
            holder.kill()
            holder.wait()
        self.assertFalse(safe.exists(), out)
        for name, wt in keep.items():
            self.assertTrue(wt.exists(), name + "\n" + out)
        self.assertTrue(self.git(self.repo, "rev-parse", "--verify", "refs/heads/safe"))
        run = json.loads(next((self.home / ".devsweep/runs").glob("*-worktrees.json")).read_text())
        self.assertEqual([r["branch"] for r in run["removed"]], ["safe"])


if __name__ == "__main__":
    unittest.main()
