#!/usr/bin/env python3
"""devsweep dedupe — make byte-identical files share disk blocks (APFS clones).

No file is removed: every path keeps its content, mode, times and extended
attributes. Only the storage behind identical copies is merged. Editing one copy
later never changes the others (copy-on-write).

Default mode only measures. `--yes` acts. Before a file is replaced:
  1. size and a sampled hash match, then the clone is compared byte for byte
     with the file it is about to replace;
  2. the file must be unchanged since it was listed (size, mtime, inode);
  3. the replacement is an atomic rename inside the same directory.

Skipped: agent state, symlinks, hard links, files with flags or an ACL, files
changed within --idle-hours, files open in any process, .git directories,
PostgreSQL data directories, and folders that a LaunchAgent runs from.
"""
from __future__ import annotations

import argparse
import collections
import ctypes
import datetime as dt
import errno
import hashlib
import json
import os
import plistlib
import stat
import struct
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # `python3 -I` leaves the script folder out
import devsweep  # noqa: E402

SKIP_DIRS = {".git", ".Trash", ".devsweep"}
CHUNK = 1 << 20
TMP_SUFFIX = ".devsweep-clone"

_libc = ctypes.CDLL(None, use_errno=True)
_XATTR_NOFOLLOW = 0x0001
_COPYFILE_XATTR = 1 << 2
_IGNORED_XATTR = {b"com.apple.provenance"}  # managed by macOS, not removable


class _AttrList(ctypes.Structure):
    _fields_ = [("bitmapcount", ctypes.c_ushort), ("reserved", ctypes.c_ushort),
                ("commonattr", ctypes.c_uint32), ("volattr", ctypes.c_uint32), ("dirattr", ctypes.c_uint32),
                ("fileattr", ctypes.c_uint32), ("forkattr", ctypes.c_uint32)]


def private_size(path: str) -> int:
    """Bytes only this file owns (ATTR_CMNEXT_PRIVATESIZE). Shared clone blocks are not counted."""
    want = _AttrList(5, 0, 0, 0, 0, 0, 0x8)
    buf = ctypes.create_string_buffer(64)
    if _libc.getattrlist(os.fsencode(path), ctypes.byref(want), buf, 64, ctypes.c_ulong(0x21)):
        raise OSError(ctypes.get_errno(), "getattrlist", path)
    return struct.unpack_from("<q", buf, 4)[0]


def clonefile(src: str, dst: str) -> None:
    if _libc.clonefile(os.fsencode(src), os.fsencode(dst), 1):  # CLONE_NOFOLLOW
        raise OSError(ctypes.get_errno(), "clonefile", dst)


def xattrs(path: str) -> dict[bytes, bytes]:
    p = os.fsencode(path)
    _libc.listxattr.restype = _libc.getxattr.restype = ctypes.c_ssize_t
    n = _libc.listxattr(p, None, ctypes.c_size_t(0), _XATTR_NOFOLLOW)
    if n < 0:
        raise OSError(ctypes.get_errno(), "listxattr", path)
    if n == 0:
        return {}
    names = ctypes.create_string_buffer(n)
    n = _libc.listxattr(p, names, ctypes.c_size_t(n), _XATTR_NOFOLLOW)
    out = {}
    for name in names.raw[:max(n, 0)].split(b"\0"):
        if not name or name in _IGNORED_XATTR:
            continue
        size = _libc.getxattr(p, name, None, ctypes.c_size_t(0), 0, _XATTR_NOFOLLOW)
        if size < 0:
            raise OSError(ctypes.get_errno(), "getxattr", path)
        val = ctypes.create_string_buffer(max(size, 1))
        _libc.getxattr(p, name, val, ctypes.c_size_t(size), 0, _XATTR_NOFOLLOW)
        out[name] = val.raw[:size]
    return out


def has_acl(path: str) -> bool:
    _libc.acl_get_file.restype = ctypes.c_void_p
    acl = _libc.acl_get_file(os.fsencode(path), 0x100)  # ACL_TYPE_EXTENDED
    if not acl:
        return False
    _libc.acl_free(ctypes.c_void_p(acl))
    return True


def copy_metadata(src: str, dst: str) -> bool:
    """Give dst the xattrs, mode and times of src. False when macOS will not keep an xattr as it was."""
    want = xattrs(src)
    for name in xattrs(dst):
        if name not in want:
            _libc.removexattr(os.fsencode(dst), name, _XATTR_NOFOLLOW)
    if want and _libc.copyfile(os.fsencode(src), os.fsencode(dst), None, _COPYFILE_XATTR):
        raise OSError(ctypes.get_errno(), "copyfile", dst)
    s = os.stat(src, follow_symlinks=False)
    os.chmod(dst, stat.S_IMODE(s.st_mode))
    os.utime(dst, ns=(s.st_atime_ns, s.st_mtime_ns))
    return xattrs(dst) == want


def same_bytes(a: str, b: str) -> bool:
    with open(a, "rb", buffering=0) as fa, open(b, "rb", buffering=0) as fb:
        while True:
            x, y = fa.read(CHUNK), fb.read(CHUNK)
            if x != y:
                return False
            if not x:
                return True


def sample_hash(path: str, size: int) -> bytes:
    h = hashlib.blake2b(digest_size=16)
    with open(path, "rb") as f:
        h.update(f.read(32768))
        if size > 65536:
            for off in (size // 3, size // 2, 2 * size // 3, size - 32768):
                f.seek(off)
                h.update(f.read(32768))
        else:
            h.update(f.read())
    return h.digest()


def open_files() -> set[str]:
    r = subprocess.run(["lsof", "-n", "-P", "-w", "-Fn"], capture_output=True, text=True, errors="replace")
    return {line[1:] for line in r.stdout.splitlines() if line.startswith("n/")}


def launchd_folders(roots: list[str]) -> list[Path]:
    """Top-level folders under a root that the user's scheduled jobs run from. Never touched."""
    found = set()
    for plist in (Path.home() / "Library" / "LaunchAgents").glob("*.plist"):
        try:
            job = plistlib.loads(plist.read_bytes())
        except (OSError, ValueError, plistlib.InvalidFileException):
            continue
        stack = [job]
        while stack:
            x = stack.pop()
            if isinstance(x, dict):
                stack += x.values()
            elif isinstance(x, list):
                stack += x
            elif isinstance(x, str):
                for r in roots:
                    for part in x.split(r + os.sep)[1:]:
                        found.add(Path(r, part.split(os.sep)[0]))
    return sorted(p for p in found if p.is_dir())


class Entry:
    __slots__ = ("path", "size", "mtime_ns", "ino", "private")

    def __init__(self, path: str, s: os.stat_result):
        self.path, self.size, self.mtime_ns, self.ino = path, s.st_size, s.st_mtime_ns, s.st_ino
        self.private = 0


def list_files(top: str, min_size: int, newest_ok: float, skipped: collections.Counter) -> list[Entry]:
    found: list[Entry] = []
    stack = [top]
    while stack:
        here = stack.pop()
        if devsweep.is_protected(Path(here)):
            continue
        try:
            entries = list(os.scandir(here))
        except OSError:
            skipped["unreadable"] += 1
            continue
        if any(e.name == "PG_VERSION" for e in entries):
            skipped["postgres-dir"] += 1
            continue
        for e in entries:
            if e.is_symlink():
                continue
            if e.is_dir(follow_symlinks=False):
                if e.name not in SKIP_DIRS:
                    stack.append(e.path)
                continue
            try:
                s = e.stat(follow_symlinks=False)
            except OSError:
                continue
            if not stat.S_ISREG(s.st_mode) or s.st_size < min_size:
                continue
            if s.st_nlink > 1:
                skipped["hard-link"] += 1
            elif s.st_flags or s.st_uid != os.getuid():
                skipped["flags-or-owner"] += 1
            elif s.st_mtime > newest_ok:
                skipped["recent"] += 1
            else:
                found.append(Entry(e.path, s))
    return found


def group(entries: list[Entry], pool: ThreadPoolExecutor) -> list[list[Entry]]:
    by_size: dict[int, list[Entry]] = collections.defaultdict(list)
    for e in entries:
        by_size[e.size].append(e)
    same_size = [e for l in by_size.values() if len(l) > 1 for e in l]

    def measure(e: Entry) -> None:
        try:
            e.private = private_size(e.path)
        except OSError:
            e.private = 0

    def probe(e: Entry) -> bytes | None:
        try:
            return sample_hash(e.path, e.size)
        except OSError:
            return None

    list(pool.map(measure, same_size))
    # sizes where every file already shares its blocks need no reading: repeat runs stay fast
    todo = [e for l in by_size.values() if len(l) > 1 and any(e.private > 0 for e in l) for e in l]

    by_hash: dict[tuple[int, bytes], list[Entry]] = collections.defaultdict(list)
    for e, h in zip(todo, pool.map(probe, todo)):
        if h is not None:
            by_hash[(e.size, h)].append(e)
    # least private first: a file already sharing its blocks is the best source
    return [sorted(l, key=lambda e: e.private) for l in by_hash.values() if len(l) > 1]


def replace_with_clone(src: Entry, dst: Entry) -> str:
    """Returns 'cloned' or the reason nothing was changed."""
    tmp = os.path.join(os.path.dirname(dst.path), f".{os.getpid()}-{threading.get_ident()}{TMP_SUFFIX}")
    parent = os.path.dirname(dst.path)
    try:
        if has_acl(dst.path) or has_acl(src.path):
            return "acl"
        pstat = os.stat(parent)
        clonefile(src.path, tmp)
        try:
            if not copy_metadata(dst.path, tmp):
                return "xattr-differs"
            if not same_bytes(tmp, dst.path):
                return "content-differs"
            now = os.stat(dst.path, follow_symlinks=False)
            if (now.st_size, now.st_mtime_ns, now.st_ino, now.st_nlink) != (dst.size, dst.mtime_ns, dst.ino, 1):
                return "changed-meanwhile"
            os.rename(tmp, dst.path)
        finally:
            if os.path.lexists(tmp):
                os.unlink(tmp)
        os.utime(parent, ns=(pstat.st_atime_ns, pstat.st_mtime_ns))
        return "cloned"
    except OSError as e:
        return f"error-{errno.errorcode.get(e.errno or 0, 'unknown')}"


def main() -> int:
    ap = argparse.ArgumentParser(prog="devsweep dedupe", description="Share blocks between identical files (APFS clones).")
    ap.add_argument("--root", action="append", required=True, help="directory to process (repeatable)")
    ap.add_argument("--protect", action="append", help="extra path that is never touched (repeatable)")
    ap.add_argument("--idle-hours", type=float, default=12, help="skip files changed more recently than this (default 12)")
    ap.add_argument("--min-size", type=int, default=16384, help="skip smaller files, in bytes (default 16384)")
    ap.add_argument("--yes", action="store_true", help="replace duplicates; without it nothing changes")
    a = ap.parse_args()
    if sys.platform != "darwin":
        print("dedupe needs macOS with APFS", file=sys.stderr)
        return 2
    devsweep.PROTECTED.extend(Path(p).expanduser().resolve() for p in (a.protect or []))
    roots = [str(Path(r).expanduser().resolve()) for r in a.root]
    live = launchd_folders(roots)
    devsweep.PROTECTED.extend(live)
    if live:
        print("scheduled jobs run from here, skipped: " + ", ".join(p.name for p in live))
    started, t0 = dt.datetime.now(), time.time()
    skipped: collections.Counter = collections.Counter()
    results: collections.Counter = collections.Counter()
    saved: collections.Counter = collections.Counter()

    with ThreadPoolExecutor(max_workers=8) as pool:
        tops, loose = [], []
        for r in roots:
            tops += [e.path for e in os.scandir(r) if e.is_dir(follow_symlinks=False) and e.name not in SKIP_DIRS]
            loose += [e.path for e in os.scandir(r) if e.is_file(follow_symlinks=False)]
        newest_ok = t0 - a.idle_hours * 3600
        entries = [e for l in pool.map(lambda t: list_files(t, a.min_size, newest_ok, skipped), tops) for e in l]
        busy = open_files()
        skipped["open"] = sum(e.path in busy for e in entries)
        entries = [e for e in {e.path: e for e in entries}.values() if e.path not in busy]
        groups = group(entries, pool)
        pairs = [(g[0], d) for g in groups for d in g[1:] if d.private > 0]
        estimate = sum(d.private for _, d in pairs)
        print(f"{len(entries)} files, {len(pairs)} duplicates, about {devsweep.human(estimate)} to reclaim"
              f"  ({time.time() - t0:.0f}s)", flush=True)
        if skipped:
            print("skipped: " + ", ".join(f"{k} {v}" for k, v in skipped.most_common()))

        def where(p: str) -> str:
            r = next(r for r in roots if p.startswith(r + os.sep))
            return os.path.relpath(p, r).split(os.sep)[0]

        if not a.yes:
            for _, d in pairs:
                saved[where(d.path)] += d.private
            for k, v in saved.most_common(15):
                print(f"  {devsweep.human(v):>8}  {k}")
            print("nothing changed; add --yes to act")
            return 0

        devsweep.ensure_state_repo()
        run_id = started.strftime("%Y%m%d-%H%M%S")
        log = devsweep.STATE / "logs" / f"dedupe-{run_id}.tsv"
        before = devsweep.df_used(devsweep.HOME)
        with log.open("w") as out:
            for (src, dst), res in zip(pairs, pool.map(lambda p: replace_with_clone(*p), pairs)):
                results[res] += 1
                if res == "cloned":
                    saved[where(dst.path)] += dst.private
                out.write(f"{res}\t{dst.size}\t{dst.path}\t{src.path}\n")
        actual = before - devsweep.df_used(devsweep.HOME)

    summary = dict(run_id=run_id, mode="dedupe", started=started.isoformat(timespec="seconds"), roots=roots,
                   protected=[str(p) for p in devsweep.PROTECTED], idle_hours=a.idle_hours, min_size=a.min_size,
                   files=len(entries), results=dict(results), skipped=dict(skipped), private_bytes=sum(saved.values()),
                   freed_bytes_actual=actual, by_folder=dict(saved.most_common()), detail_log=str(log),
                   seconds=round(time.time() - t0))
    out = devsweep.STATE / "runs" / f"{run_id}-dedupe.json"
    out.write_text(json.dumps(summary, ensure_ascii=False, indent=2))
    devsweep.commit_state(f"dedupe {run_id}: {results['cloned']} cloned, {devsweep.human(actual)} freed (df)")
    print(f"results: {dict(results)}")
    print(f"private bytes merged {devsweep.human(sum(saved.values()))}, df measured {devsweep.human(actual)}, {summary['seconds']}s")
    print(f"manifest: {out}\ndetail:   {log}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
