# 2026-12-10 真實案例交接檔（case03–08）與名單設定的案例選單

- 作者：Claude Code
- Branch／PR：`claude/case-handoff`／#56
- Roadmap 階段：12/05–12/11

## 做了什麼

- 新增 `python -m roster_ready.cpbl.case_handoff`：用 yush 的案例（`data/processed/outage_cases.csv`，#48 產出）與 Rebas 逐場檔，產生每案缺陣日的一整組交接檔。
  - `players.parquet`：所有出現在打擊成績表的球員，姓名、別名、投打（`batterHand`，兩邊都有記為 S）、首末球季。
  - `fielding/{缺陣日}.parquet`：缺陣日前（不含當日）全聯盟的守位經驗，依 `fielderNames` 索引 1–8 對應當場守備方打擊成績表的姓名。`games`、`pa_fielded`、`starts` 分開計。2025 個別守位空值不計入；對不上或同名的姓名列出、不猜。
  - `roster_{隊}_{缺陣日}.csv`：該隊當季、缺陣日前上過打擊成績表的人（只投球、沒守過 1–8 守位的人不列）。沒有進攻預測的人依約定排除並列出。狀態一律 available，標「自動產生，待人工確認」。
  - 進攻：依案例球季取季前固定 Marcel，另存一份 `<版本>-cut<缺陣日>`，數值不變，meta 的 `train_cutoff_date` 改為缺陣日，另記 `source_model_version`、`source_train_cutoff_date`、`in_season_data_used: false`。
  - 守備：呼叫 `defense_trust.export(..., purpose="backtest")`；重跑時已有同一份進攻版本與 fielding 的守備檔就沿用。
  - 每案印出 `a`（該預測訓練球季每隊每場打席 ÷ 9）與可直接貼上的回測命令。
  - 寫出案例索引 `data/processed/case_handoffs.json`（同 case_id 覆蓋）。
- `cpbl.projections` 加 `--target-season`（預設 2026，輸出不變）。訓練球季為目標前最多三季、不早於 2023；年度權重取前幾個（缺季不補零）。2025 用 2023–2024。
- Streamlit 加 `--case-index`：名單設定上方有「真實案例」選單，切換後重新讀該案的交接檔，顯示缺陣球員、案例說明、沒有預測而未列入的人。教練設定保留，依球員的畫面狀態清掉。`--case-index` 不能和 `--team` 等單一交接檔參數混用。
- 本機已產生 case03–case08 六案；2024 兩案沒有守備陣容，#48 已跳過。

## 驗證結果

- `uv run ruff check .`、`uv run ruff format --check .`、`uv run pytest` 全過（838 passed）。新增測試：交接檔產生 9 項、預測訓練球季 1 項、案例選單 2 項。
- `projections` 預設 2026 重跑，parquet 與現有 v5 完全相同（meta 只差 commit 與時間）。
- 2025 預測：194 位打者；2025 留出、≥200 打席 58 人，RMSE 19.52 分／600 打席。
- 回測（`--case`，範例平衡設定）：

| 案例 | 缺陣 | 純打擊一致 | 加權一致 | 備註 |
| --- | --- | ---: | ---: | --- |
| case03 | 詹子賢 LF | 3／9 | 3／9 | |
| case04 | 林靖凱 2B | 4／9 | 4／9 | 實際 2B 林祖傑沒有 2B 紀錄資格 |
| case05 | 吳念庭 3B | — | — | 缺陣後九席排不滿 |
| case06 | 高宇杰 C | 3／9 | 4／9 | |
| case07 | 蘇智傑 LF | 2／9 | 4／9 | |
| case08 | 申皓瑋 LF | 4／9 | 4／9 | 實際 CF 邦力多沒有預測 |

- Streamlit 用案例索引開啟，case03、case05、case07 間切換正常，名單與側欄資料來源跟著換。

## 決策與假設

- 2026-12-10 使用者決定：進攻預測每案另存一份季前預測，截止日標成缺陣日，不改交接檢查。
- 2026-12-10 使用者決定：名單＝當季缺陣日前出賽過的人；2026 兩案先，再做 2025。
- 2025 季前預測只有兩季（2023、2024），權重 1.0／0.8，沒有補 2022。

## 待決定（需人類拍板）

- 名單是自動草稿：狀態全部 available、不固定先發。是否依當時一軍名單調整，由人確認。
- 沒有前幾季中職打席的人沒有預測（例如 case07 王翾祐、case05 曾昱磬 51 打席、case08 邦力多），依約定不補造。
- case05 缺陣日是開季三週、2024 沒有守備陣容，5 場門檻下 3B、RF 等守位沒有足夠球員，九席排不滿。要放寬門檻、加人工覆寫，或不用這案。
- case08 缺陣日是開季第一週，名單只有 15 人。

## 卡關與風險

- 2025 案例的守位資格只看 2025 當季缺陣日前的守備紀錄（2023–2024 沒有守備陣容），季初案例特別薄。

## 下一步

- 在 Streamlit 用各案例試 demo 流程，決定決賽要展示哪一案。
- 請 craby review `projections` 的目標球季改動。
