#!/usr/bin/env python3
"""devsweep daily — the scheduled run. Shares identical files; deletes nothing.

Runs `dedupe --yes`, then measures free space. Sends a macOS notification only
when free space is below --warn-gb or when a step failed. Removing worktrees
stays a manual command: the notification says how many are ready.
"""
from __future__ import annotations

import argparse
import datetime as dt
import shutil
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import devsweep  # noqa: E402

KEEP_DETAIL_DAYS = 30


def notify(title: str, text: str) -> None:
    script = "on run argv\ndisplay notification (item 2 of argv) with title (item 1 of argv)\nend run"
    subprocess.run(["/usr/bin/osascript", "-e", script, title, text], capture_output=True, timeout=30)


def free_gb() -> float:
    return shutil.disk_usage(devsweep.HOME).free / 2**30


def main() -> int:
    ap = argparse.ArgumentParser(prog="devsweep daily", description="Scheduled run: share identical files, warn when space is low.")
    ap.add_argument("--root", action="append", required=True, help="folder for dedupe (repeatable)")
    ap.add_argument("--repos", default=str(devsweep.HOME / "Developer"), help="where to look for repos with worktrees")
    ap.add_argument("--warn-gb", type=float, default=150, help="notify when free space is below this (default 150)")
    ap.add_argument("--no-notify", action="store_true", help="print the notification instead of sending it")
    a = ap.parse_args()
    send = (lambda title, text: print(f"[notify] {title}: {text}")) if a.no_notify else notify
    print(f"== {dt.datetime.now().isoformat(timespec='seconds')}  free {free_gb():.0f}G", flush=True)
    try:
        args = [x for r in a.root for x in ("--root", r)]
        r = subprocess.run([sys.executable, "-I", str(HERE / "dedupe.py"), "--yes", *args], timeout=3 * 3600)
        if r.returncode:
            raise RuntimeError(f"dedupe exit {r.returncode}")
        for old in (devsweep.STATE / "logs").glob("dedupe-*.tsv"):  # devsweep's own per-file lists
            if time.time() - old.stat().st_mtime > KEEP_DETAIL_DAYS * 86400:
                old.unlink()
        free = free_gb()
        if free < a.warn_gb:
            w = devsweep.cmd_worktrees([Path(a.repos).expanduser()])
            hint = f"有 {w['count']} 個舊工作區可清，約 {devsweep.human(w['bytes'])}。" if w["count"] else "沒有可直接清的舊工作區。"
            send("SSD 空間偏低", f"剩 {free:.0f}G。{hint}")
    except Exception as e:  # the job has no one watching: every failure must reach the user
        print(f"failed: {e!r}", file=sys.stderr)
        send("devsweep 每日執行失敗", f"{type(e).__name__}，詳見 ~/.devsweep/logs/daily.err")
        return 1
    print(f"done, free {free_gb():.0f}G", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
