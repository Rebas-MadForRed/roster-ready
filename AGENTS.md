# AGENTS.md — 陣容有備 Roster Ready

給所有 coding agent（Claude Code、Codex 等）與人類協作者的共同規則。`CLAUDE.md` 引用本檔；規則只在這裡維護。

## 專案

2026 野革盃台灣棒球數據黑客松作品：野手陣容缺陣壓力測試與補強比較。方法與資料語意以 [docs/architecture.md](docs/architecture.md) 為準，時程見 [docs/roadmap.md](docs/roadmap.md)，資料來源與授權見 [docs/sources.md](docs/sources.md)。決賽 2026-12-12。

## Git 規則（main 無平台保護，靠以下規則與 hooks 維持）

- 不在 `main` 上 commit，不 push 到 `main`，不 force push（改寫自己 branch 用 `--force-with-lease`）。`main` 只經由已合併的 PR 改變。
- 一個任務一個 branch、一個 PR。Branch 命名：`claude/<主題>`、`codex/<主題>`、`<人名>/<主題>`。
- 多個 agent 同時工作時各用自己的 worktree（見 CONTRIBUTING.md），不要在別人的 worktree 或 branch 上改檔案。
- 新 branch 從最新的 `origin/main` 建立；建立後確認它沒有追蹤 `origin/main`（`git branch --unset-upstream`），第一次 push 用 `git push -u origin <branch>`。
- 不要停用或繞過 `.githooks/`、`.claude/hooks/`，不要設定 `ALLOW_MAIN_*` 環境變數；那是留給人類緊急處理用的。
- Commit 訊息用 Conventional Commits（`feat:`、`fix:`、`chore:`、`docs:`、`test:`、`refactor:`）。

## 開發指令

```bash
uv sync --locked --dev          # 依鎖檔安裝
uv run ruff check .
uv run ruff format --check .
uv run pytest                   # 略過慢測試：uv run pytest -m "not slow"
```

- 新增套件用 `uv add`（開發用 `uv add --dev`），不要手改 `uv.lock`；rebase 遇到鎖檔衝突時取 main 版本後重跑 `uv lock`。
- 開 PR 前上述檢查必須全過。

## 程式與分析規則

- 程式碼放 `src/roster_ready/`，測試放 `tests/`；慢的 MCMC 測試標記 `@pytest.mark.slow`。
- 原始資料、處理後資料、後驗樣本不進 Git（`data/raw/`、`data/processed/`、`artifacts/`）。資料來源記在 `data/manifests/`。
- 不得產生時間洩漏：先驗、年度權重、RE24、聯盟基準只能用訓練截止日前的資料。
- 守位可行性與進攻價值分開呈現；無解時回報無解，不用懲罰分數產生違反資格的配置。
- 缺季不補零；事件分類互斥、窮盡，與有效打席分母一致。
- 可信區間與預測區間分開標示。
- 先驗設定、時間切分、守位資格門檻等模型判斷由人決定；agent 可提出選項，但要在 PR 說明中明列假設，不自行定案。

## 資料與授權

- Rebas Open Data 採 ODC-By 1.0：產品、簡報、文件中的公開使用須標示來源與授權。
- 不要把資料、企畫書或 repo 內容上傳到未經團隊同意的外部服務。

## PR

- 依 `.github/pull_request_template.md` 填寫：做了什麼、怎麼驗證、模型或資料假設、未完成事項。
- 每個 PR 附一篇 devlog：`devlog/YYYY-MM-DD-<作者>-<主題>.md`，從 `devlog/TEMPLATE.md` 複製，並在 `devlog/README.md` 的階段索引補一行。格式與規則見 [devlog/README.md](devlog/README.md)。開始新任務前先讀最近幾篇 devlog 了解進度。
- 由另一位成員或另一個 agent 交叉 review；合併由人類執行（squash merge）。
