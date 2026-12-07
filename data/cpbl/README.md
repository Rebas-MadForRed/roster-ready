# CPBL 資料流程

此目錄留給直接讀取 Rebas Open Data 的流程。資料來源、版本與 checksum 由[資料清單](../manifests/rebas-open-data.json)管理。現有下載步驟仍使用 [`data/raw/rebas/`](../../README.md)。

## 匯入 Rebas 逐場打席（#4）

```powershell
uv run python -m roster_ready.cpbl.pa_import --download
uv run python -m roster_ready.cpbl.pa_import --extracted data/raw/rebas/extracted
```

使用其中一條指令。第一條從 manifest 下載缺少的 ZIP、核對 SHA-256，再讀取逐場檔。ZIP 已下載可省略 `--download`，或用 `--archives` 指向現有資料夾。第二條直接讀取每個 ZIP 對應的解壓縮子資料夾，檢查檔數、球季和場次唯一性。ZIP 模式以 CP950 讀取 2023 年的 Big5 檔名。兩種模式都略過季彙總檔。

`data/processed/plate_appearances.parquet` 每列保留一筆 Rebas PA 來源紀錄。用 `game_id`、`half`、`pa_index` 唯一識別，並用當場打擊與對方投手 box score 的姓名取得 Rebas ID。欄位包含原始結果 `raw_result`、打席內事件 `events_json`（JSON 陣列字串）、守備陣容，以及末次打席事件前後的出局、壘包、得分。空白與 `IGNORE` 都保留，`has_batting_result` 為 false。正式打席分類與分母由 #5 定義。

同目錄的 `plate_appearances.audit.json` 比對企畫書表 1，另列未對應姓名，以及以每場、上下半局與打者核對的 box PA 差異。資料來源：[Rebas Open Data（ODC-By 1.0）](https://github.com/rebas-tw/rebas.tw-open-data) · [PA schema](https://github.com/rebas-tw/rebas.tw-open-data/blob/main/schema/PA.md)

## 2026 CPBL preseason batting projection

```powershell
uv run python -m roster_ready.cpbl.projections --download
```

The runner verifies the pinned [Rebas Open Data manifest](../manifests/rebas-open-data.json). After downloading the archives to `data/raw/rebas/zips/`, omit `--download` to rerun offline, or point `--archives` at an existing cache. The runner writes the five-column issue #3 Parquet and companion metadata to `artifacts/projections/`. It writes the aggregate report and per-player CSV to `artifacts/evaluations/`. Use a new output directory to rerun the same model version. Generated files stay local. Source: [Rebas Open Data (ODC-By 1.0)](https://github.com/rebas-tw/rebas.tw-open-data).

### Method

- Use 2023–2025 only and freeze all inputs at the exclusive cutoff of January 1, 2026. Fixed Marcel weights the player's season counts 5:4:3, normalized to 1.0:0.8:0.6 so that the newest season has a weight of one. The model adds 200 equivalent plate appearances at the similarly weighted training league rates and subtracts the training league's expected runs per PA from each projection.
- For each of the 24 base-out states, average runs remaining in the half-inning over recorded terminal batting events in complete training halves. Use the batting team's score before and after the terminal event to count runs scored. Under the specified convention, the event value is **RE before − RE after + runs scored**. The third out has zero post-event expectancy. Events in shortened halves can receive a value using the observed post-event state, but those halves do not estimate the expectancy table. The date and league baseline stay frozen for 2026 evaluation.
- Average the training play values by six batting outcomes, then apply those values to projected outcome probabilities. The specified sign reverses the change-in-expectancy term in Rebas's published RE24. For example, the training average of BB/HBP is −0.259 using this convention. Treat the output as a score under the requested formula. [Rebas PA schema and example](https://github.com/rebas-tw/rebas.tw-open-data/blob/main/schema/PA.md)
- Official box totals furnish player PA counts. Blank and `IGNORE` play rows carry no completed batting result. Three ambiguous `H` rows in 2024 can inform the state table but are excluded from outcome-specific averages. The 2024 play feed has one extra completed row versus the official boxes. The 2026 play and box denominators reconcile for each player.
- The primary actual uses each 2026 PA's observed base-out transition and score change with the frozen table. The secondary actual applies the same training weights to the player's observed 2026 event mix, which removes the realized sequencing and base-out context. Both use the training league baseline. CSV errors are projected minus observed. Players with no pre-2026 PA appear only in evaluation with blank forecasts.

### 2026 holdout

The model produced 217 projections. The holdout contains 360 games and 27,091 PA. Of 183 batters, 161 had prior CPBL data and 22 were holdout-only.

| Matched cohort | Players | RMSE vs. observed plays | PA-weighted RMSE | RMSE vs. observed event mix |
| --- | ---: | ---: | ---: | ---: |
| All | 161 | 66.52 | 27.68 | 33.89 |
| At least 100 actual PA | 80 | 25.04 | 23.83 | 12.37 |
| At least 200 actual PA | 59 | 23.21 | 22.79 | 10.56 |
| Fewer than 200 training PA | 65 | 85.91 | 35.68 | 47.07 |

Errors are in runs per 600 PA. The proposal quotes 18.0 RMSE for 2026. Even among players with at least 200 actual PA, the observed-play RMSE here is 5.21 higher. The historical cohort and scoring calculation are unverified, so the difference is descriptive. [Proposal, page 9](../../docs/references/proposal.pdf)

Run `uv run pytest tests/test_cpbl_projections.py` for independent hand-calculated play, shrinkage, and holdout values.

## 第一層守位信任度（#21）

```powershell
uv run python -m roster_ready.cpbl.defense_trust --root "<handoff-folder>" --cutoff "<YYYY-MM-DD>" --model-version "<fixed-Marcel-version>" --purpose demo
```

讀取 `data/processed/fielding/<cutoff>.parquet`、固定 Marcel 預測及 metadata，輸出 `artifacts/defense/<defense-version>.parquet` 與 `.meta.json`。守備 metadata 綁定 cutoff、進攻版本及 fielding 的相對路徑與 SHA-256。回測用 `--purpose backtest` 產生不同版本。

先跨球隊與球季加總球員在各守位的守備打席，取 `log(1 + pa_fielded)`，不作收縮。在同守位有正守備打席的聯盟球員間計算母體 z 分數，再截斷至 ±2。守位變異為零時，已觀察球員給 0。無守備打席的配對不輸出。分數衡量守位經驗；資格、教練權重與守備品質各有不同用途。

傳入整個聯盟到截止日（不含當日）的 fielding 表。程式驗證資料的 cutoff 及球季，逐場日期由上游匯入器保證。Rebas 2023、2024 沒有可用的逐打席守備陣容。資料來源：[Rebas Open Data（ODC-By 1.0）](https://github.com/rebas-tw/rebas.tw-open-data)。
