# 協作指南

規則本體在 [AGENTS.md](AGENTS.md)；本檔說明人類成員的設定與日常流程。

## 第一次設定

```bash
git clone https://github.com/Rebas-MadForRed/roster-ready.git
cd roster-ready
sh scripts/setup-dev.sh
```

`setup-dev.sh` 會啟用 repo 內的 git hooks（`core.hooksPath=.githooks`）並依 `uv.lock` 安裝環境。資料下載方式見 README 與 `data/manifests/`。

完整測試會執行 Git 與 Bash；Windows 請安裝 Git for Windows 並讓其 Bash 可執行。main guard 使用 Python 標準函式庫解析 JSON，不需要另外安裝 `jq`。測試中的 GitHub 操作與等待均使用本機替身，不會建立真正的 issue。

## 為什麼需要這些保護

Org 為 GitHub Free 方案，private repo 無法使用 branch protection / rulesets，平台不會阻擋直接推 `main`。因此以多層方式維持「main 只經由 PR 改變」：

| 層 | 位置 | 作用 |
| --- | --- | --- |
| git hooks | `.githooks/pre-commit`、`.githooks/pre-push` | 擋在 main 上 commit 與推送到 main（人與所有 agent 共用） |
| Claude Code | `.claude/settings.json`、`.claude/hooks/guard-main.py` | deny 規則與 PreToolUse hook，擋 commit 到 main、push 到 main、force push |
| Agent 指令 | `AGENTS.md`（Codex 直接讀；`CLAUDE.md` 引用） | 兩種 agent 規則一致 |
| 事後偵測 | `.github/workflows/main-guard.yml` | main 出現非 PR 合併的 commit 時自動開 issue |
| 約定 | PR + CI 綠燈 + 交叉 review + squash merge | 流程 |

Hooks 只在執行過 `setup-dev.sh` 的 clone 生效。緊急情況（例如修復壞掉的 main）可由人類以 `ALLOW_MAIN_COMMIT=1` / `ALLOW_MAIN_PUSH=1` 暫時放行，事後在 main-guard 開出的 issue 說明原因。

## 日常流程

1. 在 GitHub Issues 開任務，寫清楚「完成條件」。一個 issue 對一個 branch、一個 PR。
2. 從最新 main 建立 worktree 與 branch：

   ```bash
   git fetch origin
   git worktree add ../rr-<主題> -b <人名或 agent>/<主題> origin/main
   cd ../rr-<主題>
   git branch --unset-upstream
   uv sync --locked --dev
   ```

3. 在該資料夾開 Claude Code 或 Codex，把 issue 連結貼給它。
4. 完成後 `git push -u origin <branch>`，開 PR 並連結 issue（`Closes #<編號>`）。
5. CI 綠燈 + 至少一位成員或另一個 agent review 後，由人類 squash merge。合併後 branch 會自動刪除，本機用 `git worktree remove ../rr-<主題>` 清理。

## Claude Code 與 Codex 並行

- **一個 agent 一個 worktree**：同一台電腦上兩個 agent 永遠在不同資料夾與 branch 工作，不會互相覆蓋檔案。
- **交叉 review**：Claude 寫的 PR 讓 Codex review，Codex 寫的讓 Claude review；涉及先驗、時間切分、區間、守位資格的變更必須有人類 review。
- **分工依模組邊界**（見 docs/architecture.md）：資料匯入與檢核、固定 Marcel、守位指派求解、缺陣與補強比較、Streamlit 介面。先在 issue 或 PR 中定好模組間介面（資料表 schema、函式簽名），再平行開發。
- 個人偏好放 `.claude/settings.local.json`（不入 Git）；共用設定改 `.claude/settings.json` 需走 PR。

## 資料與大型檔案

- 原始資料各自依 manifest 下載並核對 sha256。
- 模型快取與研究產出不進 Git；需要共享時放團隊雲端並在 `data/manifests/` 記錄版本、checksum 與產生的 commit。
