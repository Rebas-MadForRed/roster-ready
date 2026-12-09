# 2026-12-10 產生真實案例缺陣日的交接檔（case07、case08）

- 作者：Claude Code
- Branch／PR：`claude/case-handoff`／（開 PR 後補）
- Roadmap 階段：12/05–12/11

## 做了什麼

- 新增 `python -m roster_ready.cpbl.case_handoff`：用 yush 的案例（`data/processed/outage_cases.csv`，#48 產出）與 Rebas 逐場檔，產生每案缺陣日的一整組交接檔。
  - `players.parquet`：所有出現在打擊成績表的球員，姓名、別名、投打（`batterHand`，兩邊都有記為 S）、首末球季。
  - `fielding/{缺陣日}.parquet`：缺陣日前（不含當日）全聯盟的守位經驗，依 `fielderNames` 索引 1–8 對應當場守備方打擊成績表的姓名。`games`、`pa_fielded`、`starts` 分開計。2025 個別守位空值不計入；對不上或同名的姓名列出、不猜。
  - `roster_{隊}_{缺陣日}.csv`：該隊當季、缺陣日前上過打擊成績表的人（只投球、沒守過 1–8 守位的人不列）。沒有進攻預測的人依約定排除並列出。狀態一律 available，標「自動產生，待人工確認」。
  - 進攻：把季前固定 Marcel 另存一份 `<版本>-cut<缺陣日>`，數值不變，meta 的 `train_cutoff_date` 改為缺陣日，另記 `source_model_version`、`source_train_cutoff_date`、`in_season_data_used: false`。
  - 守備：呼叫 `defense_trust.export(..., purpose="backtest")`。
  - 印出 `a`（訓練球季每隊每場打席 ÷ 9）和可以直接貼上的回測命令。
- 本機已對 case07（統一獅，2026-07-27）、case08（富邦，2026-04-05）產生交接檔。2025 四案還沒做，見下一步。

## 驗證結果

- `uv run ruff check .`、`uv run ruff format --check .`、`uv run pytest` 全過（835 passed）。新增 9 項測試：截止日、空值守位、對不上的姓名、沒有守備陣容的比賽、名單排除規則、投打、`a`、另存預測的數值與 meta、跨季拒絕。
- 真實資料：
  - fielding 2026-07-27：579 場、598 列；2026-04-05：374 場、419 列。兩份都沒有對不上的姓名；空值守位 596 個（都在 2025）。
  - `a` = 4.2205（2023–2025）。
  - `backtest --case case07` 跑完：純打擊 2／9、加權 4／9 個守位和實際一致。
  - `backtest --case case08` 跑完，但實際 CF 邦力多（UjHMh）沒有預測、不在名單，模型內差值留空（回測本來就這樣處理）。
  - Streamlit 用 case07 交接檔開啟，名單、健康基準、缺陣測試都正常；蘇智傑缺陣時每場少 0.055 分（只計進攻）。

## 決策與假設

- 2026-12-10 使用者決定：進攻預測每案另存一份季前預測，截止日標成缺陣日，不改交接檢查。季前預測只用前幾季，標成缺陣日不會用到未來資料；meta 記原版本與原截止日。
- 2026-12-10 使用者決定：名單＝當季缺陣日前出賽過的人；先做 2026 兩案，再做 2025。

## 待決定（需人類拍板）

- 名單是自動草稿：狀態全部 available、不固定先發。是否要依當時一軍名單調整，由人確認。
- 沒有前幾季中職打席的人沒有預測（case07 王翾祐 31 打席等 5 人；case08 邦力多 18 打席），依約定不補造。若 demo 需要他們，要另外決定人工能力值並標示假設。
- case08 缺陣日是開季第一週，名單只有 15 人，作為案例代表性較弱。

## 卡關與風險

- 2025 四案需要目標球季 2025 的季前預測（用 2023–2024 訓練）。`cpbl.projections` 目前寫死 2026，要改成可指定目標球季，會動到 A 線模組。

## 下一步

- 讓 `cpbl.projections` 可指定目標球季，產生 2025 預測後跑 case03–06。
- 在 Streamlit 用 case07／case08 試 demo 流程，決定決賽要展示哪一案。
