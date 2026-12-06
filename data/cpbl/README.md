# CPBL 資料流程

此目錄留給直接讀取 Rebas Open Data 的流程。資料來源、版本與 checksum 由[資料清單](../manifests/rebas-open-data.json)管理。現有下載步驟仍使用 [`data/raw/rebas/`](../../README.md)。

交接位置依 [#17 資料契約](../../docs/data-contract.md)：`data/processed/`、`artifacts/projections/` 與 `artifacts/defense/`。模型由 A 線維護，資格與求解由 B 線維護。原始資料和生成資料留在本機。

## 2026 CPBL preseason batting projection

```powershell
uv run python -m roster_ready.cpbl.projections --download
```

The runner verifies the pinned [Rebas Open Data manifest](../manifests/rebas-open-data.json). After downloading the archives to `data/raw/rebas/`, omit `--download` to rerun offline, or point `--archives` at an existing cache. The runner writes the five-column issue #3 Parquet and companion metadata to `artifacts/projections/`. It writes the aggregate report and per-player CSV to `artifacts/evaluations/`. Use a new output directory to rerun the same model version. Generated files stay local. Source: [Rebas Open Data (ODC-By 1.0)](https://github.com/rebas-tw/rebas.tw-open-data).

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
