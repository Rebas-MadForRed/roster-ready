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
| `data/manual/eligibility_overrides.csv` | `player_id`, `position`, `action`, `reason`, `decided_by`, `decided_on` | B／人工確認 |
| `data/manual/candidates_{team_id}_{as_of_date}.csv` | `candidate_id`, `name`, `positions`, `positions_source`, `value_per_pa`, `note`；多守位以 `;` 分隔 | 人工確認 |
| `artifacts/defense/{defense_version}.parquet` | `defense_version`, `player_id`, `position`, `tier`, `score`, `sample_pa`, `shrunk` | A |
| `artifacts/defense/{defense_version}.meta.json` | `defense_version`, `tier`, `cutoff_date`, `model_version`, `fielding_source`, `method`, `standardization`, `git_commit`, `created_at` | A |
| `config/coach_settings/{setting_id}.toml` | `setting_id`, `is_example`, `level.{C…RF}`, `min_starts.{C…RF}`, `note` | B／使用者 |

### `projections`：進攻點估計

每個版本一份 Parquet。每列對應「抽樣 × 球員 × 目標季」，主鍵為 `(model_version, draw, player_id, target_season)`。同檔的版本與目標季各只有一個值，與同名的 `.meta.json` 一致。

| 欄位 | Parquet 型別 | 意義 |
| --- | --- | --- |
| `model_version` | string | 模型版本識別碼，與檔名及 meta 相同 |
| `draw` | integer | 抽樣索引。固定 Marcel 每人只有一列，保留 `draw = 0` 表示唯一點估計 |
| `player_id` | string | Rebas `batterBox.playerId`，連接 `players`、`roster` 及 `fielding` |
| `target_season` | integer | 預測對象的球季，由四位數西元年表示 |
| `value_per_pa` | float64 | 以訓練期 RE24 換算的相對聯盟平均進攻得分／打席。0 代表聯盟平均，可為負值，須為有限數值 |

meta 記錄 `method = "marcel"`、`n_draws = 1`、訓練球季、排除當日的訓練截止日及上表的版本和目標季。正式版本保存來源與程式 commit。固定點估計的 `diagnostics` 可為 JSON `null`，不提供能力可信區間。B 線用 `a × value_per_pa` 轉為每場進攻貢獻。名單球員缺列時，要求補齊交接資料或提供明確標記的人工假設，不能把缺列補成 0。

### `fielding`：守備經驗與資格來源

每個截止日一份 Parquet，`cutoff_date` 是 ISO 字串並與檔名一致。檔內主鍵是 `(player_id, team_id, season, position)`。同季轉隊保留各隊的紀錄，交由 B 線按設定的球季與指標累計。守備場次、打席與先發計數均為非負整數。

| 欄位 | Parquet 型別 | 意義 |
| --- | --- | --- |
| `cutoff_date` | string | 只包含此日前的比賽 |
| `player_id`, `team_id` | string | Rebas 球員與紀錄當時的隊伍 ID |
| `season` | integer | 守備紀錄球季 |
| `position` | string | 八個守備位置之一，不含 DH |
| `games` | integer | 在該守位至少守備一個打席的比賽數 |
| `pa_fielded` | integer | 在該守位的守備打席數 |
| `starts` | integer | 開局守備配置在該守位且有該守位守備紀錄的場次 |

現有 `roster_ready.eligibility.build_eligibility()` 已將 `fielding`、名單、`config/eligibility.toml` 與人工覆寫合成「球員 × 九席」資格表。`table` 同時保留 `record_eligible`、最終 `eligible`、`basis`（`record`、`override_add`、`override_remove`、`dh_default`、`below_threshold`、`no_record`），以及 `override_reason`、`override_by`、`override_on`。人工覆寫的 `action` 為 `add` 或 `remove`，每個球員守位最多一筆，必填理由與決定者，日期由維護方記錄。`matrix()` 只回傳最終布林值供求解器使用。人工決定留在 UTF-8 CSV，以免更動原始守備計數。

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

## B 線假資料

在 repo 根目錄執行，指定一個尚未建立的測試根目錄，避免覆寫正式資料。

```sh
uv run python -m roster_ready.fake_data --contract-root data/processed/issue3-fixture
```

測試根目錄下會按上表的相對路徑產生 `players`、`fielding`、`projections`／meta、名單與人工覆寫。球隊為 `FAKE1`，名單／截止日為 `2026-07-01`，模型版本為 `marcel-2026-fake`。15 位虛構球員包含有兩季紀錄的位置、低樣本守位、沒有守備紀錄的 `FK014`、以及給 `FK014` 的游擊人工新增與理由。所有投影都是手寫測試值，並在 meta 標記 `synthetic: true`。此核心交接樣本不含 #21 的守備信任檔，完整加權 CLI 的測試組由 [#36](https://github.com/Rebas-MadForRed/roster-ready/pull/36) 提供。

| 測試情境 | 預期結果 |
| --- | --- |
| 15 人全可用 | 九席可排滿 |
| `FK001`、`FK002` 同時缺陣 | 捕手無可行人選 |
| 查詢 `FK014` 的 SS 資格 | 原始紀錄無資格，套用人工新增後有資格，保留覆寫理由 |

```sh
uv run python -X utf8 -m roster_ready.eligibility \
  --fielding data/processed/issue3-fixture/data/processed/fielding/2026-07-01.parquet \
  --roster data/processed/issue3-fixture/data/manual/roster_FAKE1_2026-07-01.csv \
  --overrides data/processed/issue3-fixture/data/manual/eligibility_overrides.csv \
  --out data/processed/issue3-fixture/eligibility.csv
```
