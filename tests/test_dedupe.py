"""Runs only against temporary folders: python3 tests/test_dedupe.py"""
import ctypes
import json
import os
import plistlib
import subprocess
import sys
import tempfile
import time
import unittest
import unittest.mock
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
import dedupe  # noqa: E402

OLD = time.time() - 5 * 86400


@unittest.skipUnless(sys.platform == "darwin", "APFS only")
class Dedupe(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name).resolve() / "home"
        self.root = Path(self.tmp.name).resolve() / "root"
        self.home.mkdir()
        self.root.mkdir()
        self.data = os.urandom(300_000)

    def tearDown(self):
        self.tmp.cleanup()

    def put(self, rel, data=None, age=OLD, mode=0o644):
        p = self.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        with open(p, "wb") as f:
            f.write(self.data if data is None else data)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(p, mode)
        os.utime(p, (age, age))
        return p

    def run_cli(self, *args):
        r = subprocess.run([sys.executable, "-I", str(REPO / "dedupe.py"), "--root", str(self.root), *args],
                           capture_output=True, text=True, env={**os.environ, "DEVSWEEP_HOME": str(self.home)})
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout

    def inode(self, p):
        return os.stat(p).st_ino

    def test_scan_changes_nothing(self):
        a, b = self.put("a/x"), self.put("b/x")
        before = self.inode(a), self.inode(b)
        self.assertIn("1 duplicates", self.run_cli())
        self.assertEqual(before, (self.inode(a), self.inode(b)))
        self.assertFalse((self.home / ".devsweep").exists())

    def test_shares_blocks_and_keeps_content_and_metadata(self):
        a, b = self.put("a/x"), self.put("b/x 中文", mode=0o600, age=OLD - 999)
        name, val = b"user.note", b"keep me"
        dedupe._libc.setxattr(os.fsencode(b), name, val, ctypes.c_size_t(len(val)), 0, 0)
        only_a = b"user.only-a"
        dedupe._libc.setxattr(os.fsencode(a), only_a, b"1", ctypes.c_size_t(1), 0, 0)
        want = {p: (os.stat(p).st_mode, os.stat(p).st_mtime_ns, dedupe.xattrs(str(p))) for p in (a, b)}
        folder = os.stat(b.parent).st_mtime_ns
        self.run_cli("--yes")
        for p in (a, b):
            self.assertEqual(p.read_bytes(), self.data)
            self.assertEqual((os.stat(p).st_mode, os.stat(p).st_mtime_ns, dedupe.xattrs(str(p))), want[p])
        self.assertEqual(os.stat(b.parent).st_mtime_ns, folder)
        self.assertEqual(sum(dedupe.private_size(str(p)) for p in (a, b)), 0)
        with open(a, "r+b") as f:
            f.write(b"CHANGED")
        self.assertEqual(b.read_bytes(), self.data)
        self.assertEqual([p for p in self.root.rglob("*") if p.name.endswith(dedupe.TMP_SUFFIX)], [])
        run = json.loads(next((self.home / ".devsweep/runs").glob("*-dedupe.json")).read_text())
        self.assertEqual(run["results"], {"cloned": 1})

    def test_same_sample_different_content_is_left_alone(self):
        other = bytearray(self.data)
        other[40_000] ^= 1  # outside every sampled range
        a, b = self.put("a/x"), self.put("b/x", bytes(other))
        self.assertEqual(dedupe.sample_hash(str(a), len(self.data)), dedupe.sample_hash(str(b), len(self.data)))
        ino = self.inode(a), self.inode(b)
        self.assertIn("content-differs", self.run_cli("--yes"))
        self.assertEqual((b.read_bytes(), a.read_bytes()), (bytes(other), self.data))
        self.assertEqual(ino, (self.inode(a), self.inode(b)))

    def test_skips(self):
        self.put("a/x")
        kept = [self.put("new/x", age=time.time()), self.put("repo/.git/x"), self.put("keep/x"), self.put("db/base/1/x")]
        self.put("db/PG_VERSION", b"17\n")
        hard = self.put("hard/x")
        os.link(hard, self.root / "hard/y")
        os.symlink(self.root / "a/x", self.root / "a/link")
        busy = self.put("busy/x")
        ino = {p: self.inode(p) for p in (*kept, hard, busy)}
        with open(busy, "rb"):
            out = self.run_cli("--yes", "--protect", str(self.root / "keep"))
        self.assertIn("0 duplicates", out)
        self.assertEqual(ino, {p: self.inode(p) for p in ino})
        self.assertTrue((self.root / "a/link").is_symlink())

    def test_changed_after_listing_is_left_alone(self):
        a, b = self.put("a/x"), self.put("b/x")
        ea, eb = (dedupe.Entry(str(p), os.stat(p)) for p in (a, b))
        os.utime(b, (OLD + 5, OLD + 5))
        self.assertEqual(dedupe.replace_with_clone(ea, eb), "changed-meanwhile")
        self.assertEqual(os.listdir(b.parent), ["x"])

    def test_second_run_finds_nothing(self):
        self.put("a/x"), self.put("b/x")
        self.run_cli("--yes")
        self.assertIn(" 0 duplicates", self.run_cli("--yes"))

    def test_folders_of_scheduled_jobs_are_found(self):
        agents = self.home / "Library/LaunchAgents"
        agents.mkdir(parents=True)
        (self.root / "job/bin").mkdir(parents=True)
        (agents / "x.plist").write_bytes(plistlib.dumps({"ProgramArguments": ["/bin/sh", f"{self.root}/job/bin/run.sh"]}))
        (agents / "broken.plist").write_text("no")
        with unittest.mock.patch.object(Path, "home", return_value=self.home):
            self.assertEqual(dedupe.launchd_folders([str(self.root)]), [self.root / "job"])


if __name__ == "__main__":
    unittest.main()
