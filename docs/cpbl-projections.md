# 2026 CPBL preseason batting projection

```powershell
uv run python -m roster_ready.cpbl.projections --download
```

The runner verifies the pinned [Rebas Open Data manifest](../data/manifests/rebas-open-data.json). After downloading the archives, omit `--download` to run offline or use `--archives` to point to an existing cache. The runner writes the issue #3 projection Parquet and metadata to `artifacts/projections/`, and a summary JSON and per-player CSV to `artifacts/evaluations/`. Use a new `--output` directory to reproduce an existing version. Source data and generated artifacts stay local. Data source is Rebas Open Data (ODC-By 1.0). [Source repository](https://github.com/rebas-tw/rebas.tw-open-data)

## Method

- Train on 2023–2025 with an exclusive cutoff of January 1, 2026. Fixed Marcel weights player event counts 5:4:3 from newest to oldest, normalized to 1.0:0.8:0.6. Add 200 PA at the similarly weighted training league rates. Subtract the training league’s expected runs per PA from each projection.
- Estimate runs remaining for all 24 base-out states from training half-innings that reached three outs. Score a completed batting event as **RE after − RE before + runs scored**. The third out has zero post-event expectancy. Walk-offs and other shortened halves use their observed post-event state and contribute nothing to the expectancy table.
- Average training play values by six batting outcomes and apply them to the projected outcome probabilities. The corrected formula produces a mean value of +0.314 runs for walks and hit-by-pitches before subtracting the league baseline. The version is `cpbl-2026-marcel-200pa-re24-after-before-v2`. [Rebas PA schema](https://github.com/rebas-tw/rebas.tw-open-data/blob/main/schema/PA.md)
- Use official box PA for player counts. Blank and `IGNORE` rows have no completed batting result. Three ambiguous 2024 `H` rows inform the expectancy table and are excluded from outcome-specific averages. The 2024 play feed has one extra completed row. The 2026 play and box denominators match for each player.

## 2026 holdout

The model produced 217 preseason projections. The holdout has 360 games and 27,091 PA. Of 183 batters, 161 had prior CPBL data and 22 appear only in the evaluation.

| Matched cohort | Players | Observed-play RMSE | PA-weighted RMSE | Event-mix RMSE |
| --- | ---: | ---: | ---: | ---: |
| All | 161 | 63.73 | 27.23 | 58.10 |
| At least 100 actual PA | 80 | 24.46 | 21.53 | 19.86 |
| At least 200 actual PA | 59 | 19.62 | 19.04 | 15.60 |
| Fewer than 200 training PA | 65 | 75.54 | 38.17 | 71.69 |

Errors are in runs per 600 PA. Observed-play RE24 applies the frozen matrix to the actual 2026 base-out transitions and runs. Event-mix actuals apply the training outcome weights to the observed 2026 outcome counts. Both subtract the training league baseline. CSV errors are projected minus observed.

The proposal’s 18.0 RMSE is 1.62 lower than the observed-play RMSE for the 200+ PA cohort. The proposal’s cohort and scoring calculation are unverified, so this is a descriptive comparison. [Proposal, page 9](references/proposal.pdf)

Run `uv run pytest tests/test_cpbl_projections.py` to check hand-calculated event, shrinkage, and holdout results.
