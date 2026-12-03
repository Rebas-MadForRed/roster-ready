# 2026-11-24 devlog 機制與初始化回顧

- 作者：Claude Code
- Branch／PR：`claude/devlog`／#16
- Roadmap 階段：初始化

## 做了什麼

- 新增 `devlog/` 資料夾：[README.md](README.md)（規則與查找方式）、[TEMPLATE.md](TEMPLATE.md)。
- `AGENTS.md` 加入「每個 PR 附一篇 devlog」規則，`.github/pull_request_template.md` 加對應勾選項。
- 回顧 11/21 已合併的初始化工作（依 git 紀錄）：
  - #1 開發環境：uv、ruff、pytest、CI。
  - #2 協作防護：`.githooks/`、Claude Code guard hook、main-guard workflow、多 agent worktree 流程。
  - Rebas Open Data manifest 與下載說明。

## 驗證結果

- 只改文件；`ruff check`、`ruff format --check`、`pytest` 照常執行，結果記在 PR。

## 決策與假設

- 一篇一檔、檔名含日期與作者，避免多個 agent 平行 branch 修改同一檔案造成衝突。
- devlog 與程式碼同一個 PR 合併，不另開 PR。
- 每個 PR 必須至少新增一篇 devlog（寫入 AGENTS.md 與 PR template）。
- 不維護共用索引：同階段的平行 branch 會改到索引同一列而衝突；改依檔名日期與日誌中的「Roadmap 階段」欄位查找。

## 待決定（需人類拍板）

- 是否增加 CI，檢查每個 PR 至少新增一篇 devlog（本 PR 不新增）。

## 卡關與風險

- 依 roadmap，11/21–11/27 階段（事件分類、資料契約、守位資格）在 repo 內還沒有對應程式碼；階段截止 11/27。

## 下一步

- 依 roadmap 建立 Rebas 資料契約與匯入、品質檢核。
