# 資料交接約定與使用者設定

依 [PR #17](https://github.com/Rebas-MadForRed/roster-ready/pull/17) 的表格、欄位、單位與位置整理；原草案完整保存在[歷史紀錄](references/data-contract-2026-11-30.md)。2026-12-01 使用者決定：後續只使用固定 Marcel；模型與求解器不在 #25 繼續延伸。本文沒有宣稱 CPBL 匯入／輸出已完成，也不取代團隊對草案的確認。

## 共通約定

- `player_id` 是 Rebas `batterBox.playerId` 字串；不以姓名連接，不把 MLBAM ID 當成 Rebas ID。候選人無 Rebas ID 時使用 `X-` 前綴並標示人工假設。
- `team_id` 是 Rebas 球隊 ID；`game_id` 為 `{season}-G{seq}`；日期為 `YYYY-MM-DD`。守位為 C、1B、2B、3B、SS、LF、CF、RF、DH。
- `cutoff_date`、`train_cutoff_date` 均不含當日；守備、聯盟基準與事件得分只使用截止日前資料。2023、2024 無守備陣容欄位。
- 參數可由使用者改變。已產出的同一 `model_version` 檔案不可覆寫：改參數後產生新版本，保存設定、來源及 commit，讓舊結果可重現。這不是把參數寫死。

## 交接表與位置

欄位型別與完整說明依原草案 3.1–3.8；以下為現行固定版本摘要。表格用 Parquet、meta 用 JSON、人工輸入用 UTF-8 CSV。

| 路徑 | 欄位／用途 | 負責 |
| --- | --- | --- |
| `data/processed/players.parquet` | `player_id`, `player_name`, `name_aliases`, `bats`, `first_season`, `last_season` | A |
| `data/processed/fielding/{cutoff_date}.parquet` | `cutoff_date`, `player_id`, `team_id`, `season`, `position`, `games`, `pa_fielded`, `starts`；一人×守位×季×隊，不含 DH | A |
| `artifacts/projections/{model_version}.parquet` | `model_version`, `player_id`, `target_season`, `draw`, `value_per_pa` | A |
| `artifacts/projections/{model_version}.meta.json` | `model_version`, `method`, `train_seasons`, `train_cutoff_date`, `target_season`, `n_draws`, `seed`, `git_commit`, `data_manifest`, `diagnostics`, `created_at` | A |
| `data/manual/roster_{team_id}_{as_of_date}.csv` | `team_id`, `as_of_date`, `player_id`, `status`, `fixed_position`, `note` | 人工確認 |
| `data/manual/candidates.csv` | `candidate_id`, `name`, `positions`, `positions_source`, `value_per_pa`, `note`；多守位以 `;` 分隔 | 人工確認 |
| `artifacts/defense/{defense_version}.parquet` | `defense_version`, `player_id`, `position`, `tier`, `score`, `sample_pa`, `shrunk` | A |
| `artifacts/defense/{defense_version}.meta.json` | `defense_version`, `tier`, `cutoff_date`, `model_version`, `fielding_source`, `method`, `standardization`, `git_commit`, `created_at` | A |
| `config/coach_settings/{setting_id}.toml` | `setting_id`, `is_example`, `level.{C…RF}`, `min_starts.{C…RF}`, `note` | B／使用者 |

固定版本的 `method = "marcel"`、`n_draws = 1`、`draw = 0`、`diagnostics` 留空。`value_per_pa` 是相對聯盟平均的每打席得分；單一點估計不提供能力可信區間。未知球員不補造預測，人工能力須標示假設。研究程式的抽樣輸出不直接當作本表。

第一層 `defense_scores` 是守位經驗／信任，不能宣稱守備品質或預估少失分。無紀錄者依草案用 0 作平均代理並標示缺資料，不因此取得資格。守備 meta 必須綁定相同截止日的進攻版本與 fielding checksum。

## 參數由使用者決定

草案 D1–D13 是交接討論清單；其中可調的數值、窗口與偏好不應寫成不可修改的常數。範例不是已核定政策。D1 的相對得分語意與各欄位單位仍須一致，不能藉修改參數改變欄位含義。

| 項目 | 使用者可決定的內容 | 本分支處理／界線 |
| --- | --- | --- |
| D2 事件得分 | 訓練截止日與由訓練資料取得的六事件值 | 自訂快照 `model_settings.event_values`；CPBL RE24 由 A 線提供，沒有在此新增估計器 |
| D3、D4 | 固定版本只交接點估計；是否需要額外區間須另確認 | 不建立新的抽樣模型或區間設計 |
| D5、D6、D7 | DH 資格、人工名單、姓名衝突處理 | MLB `dh_all_fielders` 可調；CPBL 用 B 線資格設定與人工覆寫，姓名對應由 A 線處理 |
| D8 | 各守位重視等級及等級換算表 | 0／0.03／0.06 只是原草案偏好範例，B 線讓使用者選擇／調整，不在 MLB FRV 上套用信任度權重 |
| D9、D10 | 信任度算法、收縮量、標準化母群與截斷範圍 | A 線產出 metadata 記錄選擇；±2 是範例，不在此實作或定案算法 |
| D11 | 每守位 `min_starts`、累計球季、人工覆寫是否仍受門檻限制 | B 線教練輸入；10／30 場是快捷範例，可自訂。與紀錄資格分開，無解不自動放寬 |
| D12 | 評估 N 場／M 打席、校準與回測窗口 | 使用者決定並記錄；本次不新增回測設計 |
| D13 | 是否有次級偏好及移防基準 | 留待 B 線協調；不修改既有求解器或默默新增偏好 |

#25 指出的 MLB 參考參數可透過 [`config/customize.example.toml`](../config/customize.example.toml) 複製調整：守備先驗 400 局、每千局 SD 10、每守位 9 局資格篩選、是否允許主守位及 DH、六事件線性值、年度權重與回歸強度。兩個 MLB 命令的 `--settings` 會讀取設定；快照與報告保存實際值。自訂快照直接編輯 `model_settings`，scenario 不會覆寫它。

這些是 MLB 方法驗證的歷史範例，不是 CPBL 的資格、`min_starts` 或守備信任度設定。B 線已在 #26 提供 CPBL 紀錄資格設定，這個分支不複製另一套。

## 交接檢查與範圍

1. `projections`、`fielding`、`roster` 的 ID 存在於 `players`，守位合法。
2. 每位球員有 `n_draws` 列且 draw 完整；固定版本只有 0。`value_per_pa` 不得為空或無限。
3. 開季前版本的截止日早於開季；季中版本不晚於案例日期，均排除截止日當日。
4. 進攻、fielding、守備版本的截止日相同；守備 meta 的版本、來源、checksum 可核對。
5. 匯出結果保留使用者設定與人工假設。權重 0 與純打擊比較時須使用相同名單、資格、教練門檻與固定先發。

CPBL 資料仍走 `data/raw/rebas/`、`data/processed/` 與 `artifacts/` 的既定位置，不改用 `data/cpbl/processed/`。MLB 參考輸入／快取／報告留在 `data/customize/`。原始與生成資料不入 Git。

程式已在 `src/roster_ready/`、測試在 `tests/`、測試小樣本在 `tests/fixtures/`；從 repo 根目錄執行 `uv run pytest`。本次不開 PR、不實作 CPBL 模型或 B 線求解器，也不把既有多場 MILP 宣告為產品共用求解器。
