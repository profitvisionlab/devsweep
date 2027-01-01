# devsweep

Reclaim SSD space from rebuildable dev artifacts (`node_modules`, `.next`, `dist`, `.venv`, `target`, …) on a machine where AI coding agents (Codex, Claude Code) keep spawning worktrees. Never touches the agents' own state. Every run is version controlled.

繁體中文在下方。

## Why

Codex and Claude Code open a fresh git worktree per task and rarely remove it. Each worktree gets its own install and build. On one machine this was 53 worktrees of a single repo, 60 GB of `node_modules` + `.next`, and 1.4 GB free. The agents' session data (`~/.codex`, `~/.claude`) must survive, and `rm -rf` of a worktree can destroy uncommitted work. See openai/codex issues [#34061](https://github.com/openai/codex/issues/34061), [#41806](https://github.com/openai/codex/issues/41806), [#54891](https://github.com/openai/codex/issues/54891).

## Rules

1. **Scan is the default and changes nothing.** It writes a manifest and a report.
2. **`apply` acts only on what `scan` classified as `rebuildable`**, writes the manifest *before* acting, and refuses without `--yes`.
3. **Agent state is never a target.** `~/.codex`, `~/.claude`, the Claude desktop app, plus anything you pass with `--protect`. Reported by size only.
4. **Rebuildable means provable.** `node_modules` needs a lockfile next to it; `.venv` needs a lock or requirements; `target` needs `Cargo.lock`. The rebuild command is recorded per item.
5. **Skips anything in use**: a project with a running process inside it, or files changed within `--idle-hours` (default 48).
6. **Skips pnpm `node_modules` on macOS.** They are APFS clones of the global store. Measured: deleting 962 MB freed 0 bytes.
7. **Measures what it freed with `df`, not `du`.** `du` overcounts clones; the manifest records both.
8. **Everything is in git.** `~/.devsweep` is a repo. Each run commits its manifest; `ledger.jsonl` has one line per item with path, size, branch, dirty count, idle hours, rebuild command, and whether it was acted on.
9. **Worktrees are removed only by you, and only when nothing would be lost.** `devsweep worktrees` lists; `--yes` removes. A worktree goes only if it sits in a `.worktrees` folder, is clean, its commit is on a remote branch, it has no local-only ignored file (such as `.env`), no process is inside it, it is not locked, and git has not touched it for `--idle-days` (default 7). `git worktree remove` runs without `--force`; branches and commits stay, and each path, branch and commit is recorded.

## Usage

Requires Python 3.9 or later. The `/usr/bin/python3` that ships with macOS is enough; there are no other dependencies.

```bash
python3 -I devsweep.py scan                      # default root ~/Developer
python3 -I devsweep.py scan --root ~/src --protect ~/src/keep-me

python3 -I devsweep.py apply --yes --kind .next --limit 1 --purge   # try one, read "df measured"
python3 -I devsweep.py apply --yes --kind .next --purge             # then the rest
python3 -I devsweep.py apply --yes --kind node_modules --purge      # npm/yarn only; pnpm is skipped

python3 -I devsweep.py worktrees                 # list what can go
python3 -I devsweep.py worktrees --yes           # remove those
python3 -I devsweep.py ledger                    # history
```

Without `--purge`, `apply` moves items to `~/.Trash/devsweep-<run>/`. Trash frees nothing until emptied; use it when you want a second look before committing.

### Share identical files (`dedupe`, macOS / APFS)

Agents copy the same inputs into every test run. `dedupe` makes byte-identical files share disk blocks with `clonefile`. No path is removed; content, mode, times and extended attributes stay the same, and editing one copy never changes another. File creation time is not kept.

```bash
python3 -I dedupe.py --root ~/Developer/_artifacts          # measure only
python3 -I dedupe.py --root ~/Developer/_artifacts --yes    # act
```

Each pair is compared byte for byte before an atomic rename. Skipped: agent state, `--protect` paths, `.git`, PostgreSQL data directories, hard links, files with an ACL or flags, files open in any process, and files changed within `--idle-hours` (default 12). Folders that one of your LaunchAgents runs from are skipped automatically. The summary goes to `~/.devsweep/runs/`, the per-file list to `~/.devsweep/logs/` (not in git).

### Daily run (launchd, macOS)

```bash
launchd/install-daily.sh          # every day 12:30: dedupe ~/Developer/_artifacts
launchd/install-daily.sh remove
```

It shares identical files and deletes nothing. A notification appears only when free space is below 150 GB (with the number of worktrees ready to remove) or when the run failed. The scripts are copied to `~/.devsweep/bin`; run the installer again after changing them.

### Weekly scan (launchd, macOS)

```bash
launchd/install.sh          # Monday 09:00, scan only, log in ~/.devsweep/logs/
launchd/install.sh remove
```

The job never runs `apply`. Read the log, then decide.

## Measured results (2026-10-25, macOS, 228 GB APFS)

| action | items | du estimate | df measured |
|---|---|---|---|
| delete one pnpm `node_modules` | 1 | 962 MB | ≈ 0 |
| purge `.next` | 24 | 12.5 GB | 12.6 GB |
| purge npm `node_modules` | 39 | 17.6 GB | 17.0 GB |

Free space went from 1.4 GB to 31.4 GB. Nothing under `~/.codex` or `~/.claude` was touched.

## Prevent it next time

- Finish a task, remove its worktree: `git worktree remove <path>` and `git branch -d <branch>`.
- pnpm projects: `package-import-method=hardlink` in `.npmrc` makes `du` honest about shared files.
- Run the weekly scan and read it.

---

## 繁體中文

**做什麼**：只清「可重建」的開發產物（`node_modules`、`.next`、`dist`、`.venv`、`target`），永遠不碰 Codex／Claude Code 自己的環境（`~/.codex`、`~/.claude`、Claude 桌面 app）。每一次執行都寫進 `~/.devsweep`（本身是 git repo），刪了什麼、為什麼、怎麼重建，都有紀錄可回溯。

**九條規則**：預設 `scan` 只量測不改動；`apply` 只處理 `scan` 判定可重建的項目，先寫 manifest 再動手，沒有 `--yes` 一律拒絕；agent 環境只回報大小；可重建要有 lockfile 證據；有程序在跑或 48 小時內有動的專案跳過；pnpm 的 `node_modules` 是 APFS clone，刪了不釋放（實測），跳過；釋放量用 `df` 實測，不信 `du`；全部進 git；worktree 預設只列出，加 `--yes` 且確定不會遺失內容才移除。

**用法**見上方指令，需要 Python 3.9 以上，macOS 內建的 `/usr/bin/python3` 就能用，沒有其他依賴。`launchd/install.sh` 裝每週一 09:00 的掃描，只掃不刪。

**共用相同檔案（`dedupe`）**：`python3 -I dedupe.py --root <資料夾>` 只量測，加 `--yes` 才執行。用 APFS clone 讓內容相同的檔案共用空間，不刪任何檔案；內容、權限、修改時間與延伸屬性不變，改其中一份不影響其他份（檔案建立時間不保留）。逐位元組比對後才以原子方式替換；跳過 agent 環境、`--protect` 路徑、`.git`、PostgreSQL 資料目錄、使用中及 12 小時內改過的檔案。LaunchAgents 排程會用到的資料夾自動跳過。

**每日執行**：`launchd/install-daily.sh` 安裝每天 12:30 的排程，讓 `_artifacts` 的相同檔案共用空間，不刪任何檔案。只有剩餘空間低於 150G 或執行失敗時才通知。程式會複製到 `~/.devsweep/bin`，修改後要重新安裝。

**清舊工作區**：`python3 -I devsweep.py worktrees` 只列出，加 `--yes` 才移除。條件是位於 `.worktrees`、沒有未提交修改、commit 已在遠端分支、沒有只存在本機的忽略檔（例如 `.env`）、沒有程序使用、未鎖定，且 7 天沒有 git 活動。不強制移除，分支與 commit 都保留。

**實測**：三次 apply 共釋放約 29.6G，可用空間 1.4G → 31.4G，`~/.codex`、`~/.claude` 完全未動。

## License

MIT
