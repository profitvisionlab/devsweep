# 專案目錄結構

[主規範](../AGENTS.md)

## 用途

專案目錄結構與文件歸屬

## 適用範圍

本 repo 的頂層檔案與 `docs/` 分類。新增檔案前先對照本檔；新增頂層目錄或分類時同步更新本檔。

## 頂層

```text
./
├── AGENTS.md             # 主規範與細部規範索引
├── README.md             # 用途、九條規則、用法、實測結果（英文＋繁中）
├── LICENSE               # MIT
├── devsweep.py           # 主程式（scan／apply／worktrees／ledger）
├── dedupe.py             # 讓相同檔案共用空間（APFS clone），共用 devsweep.py 的狀態目錄
├── daily.py              # 每日排程執行：dedupe、空間偏低或失敗時通知
├── tests/                # 自動測試，只在暫存目錄執行
├── launchd/
│   ├── com.devsweep.scan.plist  # 每週 scan 的 launchd 範本
│   ├── com.devsweep.daily.plist # 每日排程範本
│   ├── install-daily.sh  # 安裝／移除每日排程
│   └── install.sh        # 安裝／移除每週 scan
├── .github/workflows/    # CI（見 verification.md）
├── .agent-rules/         # 細部規範（本檔所在）
├── .claude/ .agents/     # Claude Code／Codex 的 skill（project-scaffold）
└── docs/                 # 專案文件（分類見下，目前皆為空）
```

執行產生的 manifest、報告與 `ledger.jsonl` 寫在使用者的 `~/.devsweep`，不在本 repo。

## docs/ 分類

| 目錄 | 放什麼 |
| --- | --- |
| `docs/requirements/` | 需求文件 |
| `docs/research/` | 研究資料（例如各平台磁碟量測） |
| `docs/architecture/` | 架構與決策紀錄 |
| `docs/guides/` | 操作與使用指南 |

目錄以 `.gitkeep` 佔位；放入實際文件後可刪除佔位檔。

既有文件留在原位，不為分類而搬動；新文件依性質放進上表分類，用不到的空分類保留，不另清理（Ben 2026-12-31 決定）。

## 用到再定

- 測試目錄維持在 `tests/`（Ben 2026-12-31 決定）。

## 待 Ben 確認

目前沒有。
