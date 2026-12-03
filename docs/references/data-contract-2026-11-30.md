> Historical record of PR #17 at 5dc8d88 (2026-11-30). Superseded locally by ../data-contract.md; not an active model plan.

# 資料交接約定（Data Contract）

> **狀態：草案 v0.1（2026-11-24）**。由 craby（A 線）與 Yoyo（B 線）在 PR 中確認後生效，對應 issue #3。標為「待決定」的項目附有建議預設值，定案後更新本文件並移除標記。

## 1. 目的與範圍

A 線（資料與模型）產出、B 線（求解與產品）讀取的資料，一律依本文件的欄位、單位與檔案位置。兩邊依此各自開發：B 線在 A 線完成前先用符合本格式的假資料，A 線產出真資料後直接替換，不需改程式。

```text
Rebas JSON ──A 線──▶ players / fielding / projections / model_versions / defense_scores ──B 線──▶ 資格矩陣 → 指派求解 → 缺陣與補強比較 → Streamlit
人工輸入（yush 確認）──▶ roster / candidates ─────────────────────────────┘
```

本文件只規範交接用的表。A 線內部的中間表（打席表、事件分類計數）與 B 線內部的衍生表（資格矩陣、求解結果）各自維護，不在此列。

## 2. 共通約定

| 項目 | 約定 |
| --- | --- |
| 球員識別碼 `player_id` | Rebas `batterBox.playerId`（5 碼字串，例如 `C5Lw5`）。**所有表都以 `player_id` 串接，不以姓名當鍵。** |
| 球隊識別碼 `team_id` | Rebas `game.awayTeamId` / `homeTeamId`（例如 `HCHks`）。 |
| 球季 `season` | 整數，例如 `2026`。只收例行賽。 |
| 比賽識別碼 `game_id` | `{season}-G{seq}`，例如 `2026-G1`。 |
| 日期 | ISO 日期字串 `YYYY-MM-DD`。Rebas `game.date` 含時間（`2026-03-28 17:06`），只取日期部分。 |
| 守位代碼 | `C`、`1B`、`2B`、`3B`、`SS`、`LF`、`CF`、`RF`、`DH`。不含投手。 |
| 模型版本 `model_version` | `{method}-{target_season}-{label}`，例如 `marcel-2026-v1`、`bayes-2026-v1`。 |
| 檔案格式 | 表格用 Parquet；人工輸入用 UTF-8 CSV；Bayesian 完整後驗用 NetCDF（僅 A 線內部使用）。 |
| 不可變 | 同一個 `model_version` 的檔案產出後不再修改；要改就發新版本。 |
| 截止日 | `train_cutoff_date` 與 `cutoff_date` 一律表示「只用此日之前的比賽，不含當日」。季中回測的截止日即缺陣日。 |

## 3. 交接表

### 3.1 `players`：球員基本資料

A 線產出。路徑：`data/processed/players.parquet`

| 欄位 | 型別 | 說明 |
| --- | --- | --- |
| `player_id` | string | 主鍵 |
| `player_name` | string | 最近一季使用的姓名，畫面顯示用 |
| `name_aliases` | list[string] | 曾用過的姓名（企畫書 3.3：有 4 名球員曾更名），供守備陣容姓名對應 |
| `bats` | string | `L` / `R` / `S`，取自打席的 `batterHand` |
| `first_season` / `last_season` | int | 資料中出現的第一季與最後一季 |

### 3.2 `fielding`：各守位守備經驗

A 線產出。路徑：`data/processed/fielding/{cutoff_date}.parquet`。B 線據此產生守位資格矩陣（#9）與教練門檻（3.8）。

依截止日產出，只計 `cutoff_date` 之前的比賽：展示版本用最新資料日；季中回測用缺陣日，才不會用到缺陣後的守備紀錄。

一列代表「一位球員 × 一個守位 × 一季」。

| 欄位 | 型別 | 說明 |
| --- | --- | --- |
| `cutoff_date` | string | 截止日，與路徑相同 |
| `player_id` | string | |
| `team_id` | string | 該季所屬球隊；同季效力兩隊時各一列 |
| `season` | int | 2025、2026（2023、2024 無守備陣容欄位） |
| `position` | string | 守位代碼，不含 `DH` |
| `games` | int | 至少有一個打席守該位置的場次 |
| `pa_fielded` | int | 守該位置的打席數 |
| `starts` | int | 第一個打席就守該位置的場次 |

規則：

- 守備陣容來自打席的 `fielderNames`（長度 9，索引 1–8 對應 C 到 RF），以姓名記錄，A 線須對應到 `player_id`；對不上的另列清單，不丟棄。
- 2025 個別守位為空值的打席不計入該守位。
- `DH` 不在 `fielderNames` 中。指定打擊經驗不列入本表；所有野手預設可擔任 DH（見待決定 D5）。
- 人工新增或移除的資格不寫進本表，由 B 線的資格覆寫設定處理並記錄理由。

### 3.3 `projections`：進攻能力預估

A 線產出。路徑：`artifacts/projections/{model_version}.parquet`

一列代表「一個模型版本 × 一位球員 × 一個抽樣」。傳統 Marcel 與 Bayesian Marcel 用同一格式。

| 欄位 | 型別 | 說明 |
| --- | --- | --- |
| `model_version` | string | |
| `player_id` | string | |
| `target_season` | int | 預測的球季 |
| `draw` | int | 抽樣編號，從 0 起算。傳統 Marcel 只有 `draw = 0` |
| `value_per_pa` | float | 每打席進攻價值，單位為「得分」，相對聯盟平均（見待決定 D1） |

規則：

- **同一個 `draw` 編號代表同一組全域參數**（年度權重、聯盟群體參數）。B 線比較不同球員或不同陣容時，必須逐 `draw` 對齊計算差值，再取分位數；不可以把各球員各自的分位數拼在一起（企畫書附錄 B）。
- 每位球員的 `draw` 數相同，皆為 `model_versions.n_draws`。
- 沒有資料的球員不出現在本表。B 線遇到不在表中的球員，視為「能力未知」，只能用人工假設（見 3.6）。
- `value_per_pa` 不得為空值。
- 這裡的抽樣描述**潛在能力**（可信區間）。未來有限打席的**預測區間**另行處理（見待決定 D4）。

### 3.4 `model_versions`：模型版本紀錄

A 線產出。路徑：`artifacts/projections/{model_version}.meta.json`

| 欄位 | 說明 |
| --- | --- |
| `model_version` | |
| `method` | `marcel` 或 `bayes` |
| `train_seasons` | 訓練用的球季，例如 `[2023, 2024, 2025]` |
| `train_cutoff_date` | 訓練資料截止日；先驗、年度權重、RE24、聯盟基準都不得使用此日之後的資料 |
| `target_season` | |
| `n_draws` | |
| `seed` | 隨機種子 |
| `git_commit` | 產出時的程式 commit |
| `data_manifest` | 使用的資料 manifest 路徑與 sha256 |
| `diagnostics` | Bayesian 版本填 `rhat_max`、`ess_bulk_min`、`divergences`；傳統 Marcel 留空 |
| `created_at` | ISO 時間 |

### 3.5 `roster`：名單快照

人工輸入，yush 確認。路徑：`data/manual/roster_{team_id}_{as_of_date}.csv`

| 欄位 | 說明 |
| --- | --- |
| `team_id` | |
| `as_of_date` | 名單日期 |
| `player_id` | |
| `status` | `available`（可用）或 `unavailable`（不可用，例如已知傷兵） |
| `fixed_position` | 選填。教練指定的固定先發守位 |
| `note` | 選填。來源或理由 |

A 線可先從比賽紀錄產生預設名單（該隊截至 `as_of_date` 有出賽的野手，見待決定 D6），再由 yush 人工確認後存成此檔。名單不宣稱等同當日一軍登錄。

### 3.6 `candidates`：補強候選人

人工輸入，yush 與 Yoyo 確認。路徑：`data/manual/candidates.csv`

| 欄位 | 說明 |
| --- | --- |
| `candidate_id` | 有 Rebas 資料者用 `player_id`；沒有者用 `X-` 開頭的自訂代碼 |
| `name` | |
| `positions` | 可守位置，以 `;` 分隔，例如 `2B;3B;SS` |
| `positions_source` | `record`（依 `fielding`）或 `assumed`（人工假設） |
| `value_per_pa` | 選填。沒有 `projections` 的候選人才填，視為人工假設 |
| `note` | 假設的理由 |

畫面上凡是 `assumed` 的資格或能力，都要明確標示為假設。

### 3.7 `defense_scores`：守備分數

A 線產出。路徑：`artifacts/defense/{defense_version}.parquet`。依 2026-11-24 Office Hour 回饋新增，定義見 [architecture.md](architecture.md)「守備分數」。

一列代表「一個版本 × 一位球員 × 一個守位」。

| 欄位 | 型別 | 說明 |
| --- | --- | --- |
| `defense_version` | string | `{tier}-{target_season}-{label}`，例如 `trust-2026-v1` |
| `player_id` | string | |
| `position` | string | 守位代碼，不含 `DH` |
| `tier` | string | `trust`（第一層守位信任度）或 `conversion`（第二層轉換率，延伸） |
| `score` | float | 守備分數，單位見待決定 D9 |
| `sample_pa` | int | 計算用的守備打席數，供介面判斷是否標示低樣本 |
| `shrunk` | bool | 是否因樣本少而向同守位平均收縮 |

每個版本另有 `artifacts/defense/{defense_version}.meta.json`：

| 欄位 | 說明 |
| --- | --- |
| `defense_version`、`tier` | |
| `cutoff_date` | 只用此日之前的守備資料 |
| `model_version` | 搭配使用的進攻版本；其 `train_cutoff_date` 須等於本版的 `cutoff_date` |
| `fielding_source` | 使用的 `fielding` 檔案路徑與 sha256 |
| `method` | D10 定案的計算方式與參數（例如收縮的 k） |
| `standardization` | 各守位標準化用的平均、標準差、母群人數，以及截斷範圍 |
| `git_commit`、`created_at` | |

規則：

- 只用 `cutoff_date` 之前的守備資料；回測版本與展示版本分開產出。
- 沒有守備紀錄的球員×守位不出現在本表；B 線視為同守位平均（`score = 0`）並標示「無守備紀錄」。這是平均代理的假設，不授予守位資格。
- 第一層衡量經驗與信任，不是守備品質；欄位名稱與畫面文字都不得寫成「守備能力」。

### 3.8 `coach_settings`：教練設定

不同教練對各守位的守備要求不同，因此守備權重與門檻是**教練的輸入**，不是模型的輸出，也沒有唯一正確值。B 線維護格式與範例設定，使用者在介面上調整。路徑：`config/coach_settings/{setting_id}.toml`

| 欄位 | 說明 |
| --- | --- |
| `setting_id` | 設定名稱，例如 `example_offense`、`example_balanced`、`example_defense` |
| `is_example` | 是否為團隊提供的範例設定；範例在畫面上標示「範例」，不稱為建議值 |
| `level.{C…RF}` | 各守位的守備重視等級：`offense`（重打擊）、`balanced`（平衡）、`defense`（重守備） |
| `min_starts.{C…RF}` | 選填。該守位的最低先發場次；未達門檻的球員不得排在該守位 |
| `note` | 設定者與理由 |

規則：

- 等級依 D8 的換算表轉成守備權重 `w_p`；`DH` 固定為 0。所有守位都選 `offense` 時權重全為 0，在相同名單、資格、門檻與固定先發下，最佳值與配置須與純打擊一致（同分處理見 architecture.md「求解規格」）。
- `min_starts` 是硬限制，與紀錄上的守位資格分開保存與顯示（「教練門檻」vs「紀錄資格」）。門檻造成無法排滿時，回報無解與受影響的守位（包含數個守位共用可行人選不足的情況，見 architecture.md「求解規格」），不自動放寬。
- 介面可從範例設定開始，再逐守位調整；匯出結果時一併記錄所用的設定。

#### 建議值（D8、D11；第一層守備信任分數 #21 產出後校準）

**單位**：進攻換算成每場得分＝`value_per_pa` × `a`，`a` 是每個棒次每場平均打席數，由訓練期資料計算（以下用 4.2 只是示例）。守備信任度依 D9 在同守位內標準化，並截斷在 ±2；±2 是截斷前標準化分數的尺度，截斷後標準差不一定仍為 1。權重 `w` 表示「為了守備信任度高 1 個標準差，教練願意每場少打多少分」。這是偏好，不是預估少失幾分。

| 等級 | `w`（每場得分／每 1 標準差） |
| --- | --- |
| `offense`（重打擊） | 0 |
| `balanced`（平衡） | 0.03 |
| `defense`（重守備） | 0.06 |

**換算**（`a` = 4.2、一季 120 場）：

| 等級 | 每場／1 標準差 | 每打席／1 標準差 | 信任度相差 2 標準差，一季合計 | 截斷兩端相差 4 標準差，一季合計 |
| --- | --- | --- | --- | --- |
| `balanced` | 0.03 | 約 0.0071 | 7.2 分 | 14.4 分 |
| `defense` | 0.06 | 約 0.0143 | 14.4 分 | 28.8 分 |

這些數字是偏好假設，沒有中職或 MLB 實證依據；簡報中須如此說明。重守備在信任度兩端的球員之間，願意交換一季約 29 分進攻，量級可能偏大，D8 定案時請確認可接受的進攻犧牲量。

**範例設定**：

| 守位 | `example_offense` | `example_balanced` | `example_defense` |
| --- | --- | --- | --- |
| C | offense | defense | defense |
| SS | offense | defense | defense |
| 2B | offense | balanced | defense |
| CF | offense | balanced | defense |
| 3B | offense | offense | balanced |
| RF | offense | offense | balanced |
| 1B、LF | offense | offense | offense |
| `min_starts` | 不設 | 不設 | C 至少 10 |

**門檻尺度**：`min_starts` 直接使用 `fielding.starts`，把 2025 起各季、各隊在該守位的先發場次加總，只算截止日之前（回測為缺陣日之前），不換算成信任度。累計窗口（2025 起全部或只算近一季）待 D11 定案；累計數不能當作單季比例解讀。介面選項：不設（預設）、至少 10 場、至少 30 場（中職一季 120 場），另可自行輸入。

**校準**（結果交 Yoyo、yush 確認，不自動定案）：#21 產出後，在固定名單、資格與後驗平均下逐案記錄：

1. **權重效果**：門檻全部不設，只改權重等級。C、SS 人選是否改變；沒改變時記錄原因（只有一名可行者、固定先發、打擊與信任排序一致，或權重不夠大）。沒有翻轉本身不代表權重太小。
2. **交換量**：每次換人犧牲的進攻（每場得分，附可信區間）與換來的信任度差（標準差）。
3. **門檻效果**：權重不變，只加上 `example_defense` 的捕手門檻，看可行集合與人選如何改變。

校準用的案例與回測（#24）的案例盡量分開，例如用 2025 案例校準、2026 案例回測；無法分開時，回測結果標為「開發性案例演示」。範例演示（#14）須先確認 `example_defense` 的捕手門檻在 Demo 案例中是排得出陣容，或刻意示範無解。

## 4. 檔案位置總覽

| 路徑 | 內容 | 進 Git |
| --- | --- | --- |
| `data/processed/players.parquet` | 3.1 | 否 |
| `data/processed/fielding/{cutoff_date}.parquet` | 3.2 | 否 |
| `artifacts/projections/{model_version}.parquet` | 3.3 | 否 |
| `artifacts/projections/{model_version}.meta.json` | 3.4 | 否 |
| `artifacts/posteriors/{model_version}.nc` | Bayesian 完整後驗（A 線內部） | 否 |
| `artifacts/defense/{defense_version}.parquet`、`.meta.json` | 3.7 | 否 |
| `config/coach_settings/*.toml` | 3.8 | 是（範例設定） |
| `data/manual/*.csv` | 3.5、3.6 人工輸入 | 是（檔案小、需要追蹤修改；資料依 ODC-By 標示來源） |

`data/manual/` 目前不在 `.gitignore` 的排除範圍內，可直接提交。

## 5. 交接檢查

A 線產出後、B 線讀取前，都執行同一組檢查（實作放在 `src/roster_ready/`，並有 pytest）：

1. `projections`、`fielding`、`roster` 中的 `player_id` 都存在於 `players`。
2. `position` 都在守位代碼清單內。
3. 每位球員在同一個 `model_version` 下恰有 `n_draws` 列，`draw` 為 `0` 到 `n_draws - 1`。
4. `value_per_pa` 沒有空值或無限值。
5. 開季前預測版本：`train_cutoff_date` 早於 `target_season` 開季。
6. 季中案例版本（回測、缺陣日）：`train_cutoff_date` 不晚於案例日期。
7. 一起使用的 `projections`、`fielding`、`defense_scores`：`train_cutoff_date`、`cutoff_date` 相同，且 `defense_scores` meta 的 `model_version` 與 `fielding_source` 對得上。

## 6. 給 B 線的假資料

A 線完成前，B 線使用 `data/processed/fake/` 下符合本格式的假資料：1 支球隊、15 名野手、3 名候選人，`projections` 含 100 個 draw，`defense_scores` 含第一層守位信任度。產生假資料的程式與本文件一起在 #3 完成。

## 7. 資料檢視時發現的事項

以 2026 例行賽資料檢視（2026-11-24）：

- 打席結果欄位實際名稱是 `result`，Rebas schema 文件寫成 `results`。
- 2026 共 27,268 個打席，與企畫書表 1 一致；結果代碼 22 種，其中 177 個打席的 `result` 為空字串，事件分類（#5）須決定如何處理。
- 打席表只有打者、投手、捕手與守備員的**姓名**，沒有識別碼；`player_id` 只出現在 `batterBox`。姓名對應是 A 線的必要步驟。
- 打席有 Rebas 提供的 `RE` 與 `RE24` 欄位，但計算期間不明，直接使用可能造成時間洩漏（見待決定 D2）。

## 8. 待決定

| 編號 | 問題 | 建議預設 | 決定者 |
| --- | --- | --- | --- |
| D1 | `value_per_pa` 相對聯盟平均，還是絕對值？ | 相對聯盟平均（平均打者為 0），缺陣差距直接可讀 | craby、Yoyo |
| D2 | RE24 事件得分怎麼來？ | 只用訓練期打席自行計算；Rebas 的 `RE24` 欄位只用於核對 | craby |
| D3 | Bayesian 版本的 `n_draws`？ | 1,000；畫面載入太慢再降到 500 | craby、Yoyo |
| D4 | 預測區間（固定打席數下的未來成績）由誰產生？ | 首版畫面只呈現能力的可信區間；第二週 A 線另提供每 draw 的事件機率，B 線依打席數模擬 | craby、Yoyo |
| D5 | 指定打擊資格怎麼定？ | 所有野手皆可擔任 DH | Yoyo（yush 提供意見） |
| D6 | 預設名單怎麼產生？ | 該隊截至 `as_of_date` 當季有出賽的野手，再由 yush 人工確認 | craby、yush |
| D7 | 姓名對應不到或同名時怎麼處理？ | 依「球隊＋球季」縮小範圍；仍無法唯一對應的列入清單由 yush 人工確認 | craby |
| D8 | 守備重視等級怎麼換算成權重？範例設定長什麼樣子？ | 見 3.8「建議值」：重打擊 0、平衡 0.03、重守備 0.06（每場得分／每 1 標準差），三組範例設定；先確認可接受的進攻犧牲量，#21 產出後依校準步驟檢查 | Yoyo、yush |
| D9 | 守備分數的單位？ | 第一層先用標準化分數（同守位平均為 0、標準差為 1），權重再換算成得分；第二層才以 RE24 換算成每打席得分，屆時另訂與第一層權重的換算 | craby、Yoyo |
| D10 | 第一層守位信任度怎麼算？ | 待選：(a) 該守位守備打席數取對數後標準化；(b) 該守位守備打席占本人總守備打席的比例，加 k 個打席向同守位平均比例收縮後標準化；(c) 該守位先發場次取對數後標準化（與 `min_starts` 同源）。順序：原始量 → 收縮（如有）→ 在同守位、截止日前有紀錄的球員中標準化 → 截斷 ±2；同守位標準差為 0 時全設 0。craby 提出、團隊確認 | craby（yush 提供意見） |
| D11 | 教練門檻用什麼尺度？ | 見 3.8「建議值」：直接用該守位先發場次 `min_starts`（不設／10／30／自訂）；只有 `example_defense` 設 C 至少 10 場。另需決定累計窗口（2025 起全部或近一季），以及人工覆寫資格的球員是否仍受門檻限制 | Yoyo、yush |
| D12 | 回測怎麼評估？ | 校準與回測案例盡量分開（例如 2025 校準、2026 回測），無法分開時標為開發性案例演示；評估期間為缺陣後 N 場或 M 打席，N、M 待定 | Yoyo、yush |
| D13 | 同分時是否加入次級偏好（少移防、多經驗）？ | 首版不加：主分數不取整，完全同分取固定輸入順序的結果。若要加入，移防基準可用名單 `fixed_position`，沒有時用截止日前該球員先發最多的守位；但不得用取整或小量懲罰混入主目標，並需同時設計對應的翻轉求法（architecture.md「求解規格」） | Yoyo |
