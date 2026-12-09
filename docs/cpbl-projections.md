# 2026 CPBL preseason batting projection

```powershell
uv run python -m roster_ready.cpbl.projections --download
```

The runner verifies the pinned [Rebas Open Data manifest](../data/manifests/rebas-open-data.json). After downloading the archives, omit `--download` to run offline or use `--archives` to point to an existing cache. The runner writes the issue #3 projection Parquet and metadata to `artifacts/projections/`, and a summary JSON and per-player CSV to `artifacts/evaluations/`. Use a new `--output` directory to reproduce an existing version. Source data and generated artifacts stay local. Data source is Rebas Open Data (ODC-By 1.0). [Source repository](https://github.com/rebas-tw/rebas.tw-open-data)

## Method

- Train on 2023–2025 with an exclusive cutoff of January 1, 2026. Fixed Marcel weights player event counts 5:4:3 from newest to oldest, normalized to 1.0:0.8:0.6. Add 200 PA at the similarly weighted training league rates. Subtract the training league’s expected runs per PA from each projection.
- Estimate runs remaining for all 24 base-out states from every recorded observation in training half-innings that reached three outs. Runner-only events such as a caught stealing contribute their observed state and runs remaining. Batter totals and batting-event weights use completed batting events. Score each completed batting event as **RE after − RE before + runs scored**. The third out has zero post-event expectancy. Walk-offs and other shortened halves use their observed post-event state and contribute nothing to the expectancy table.
- Average training play values by six batting outcomes and apply them to the projected outcome probabilities. Walks and hit-by-pitches have a mean value of +0.312 runs before subtracting the league baseline. The version is `cpbl-2026-marcel-200pa-re24-runner-states-v3`. [Rebas PA schema](https://github.com/rebas-tw/rebas.tw-open-data/blob/main/schema/PA.md)
- Use official box PA for player counts. Blank and `IGNORE` rows have no completed batting result. Three ambiguous 2024 `H` rows inform the expectancy table and are excluded from outcome-specific averages. The 2024 play feed has one extra completed row. The 2026 play and box denominators match for each player.

## 2026 holdout through v3

The model produced 217 preseason projections. The holdout has 360 games and 27,091 PA. Of 183 batters, 161 had prior CPBL data and 22 appear only in the evaluation.

| Matched cohort | Players | Observed-play RMSE v2 | Observed-play RMSE v3 | PA-weighted RMSE v3 | Event-mix RMSE v3 |
| --- | ---: | ---: | ---: | ---: | ---: |
| All | 161 | 63.73 | 63.63 | 27.20 | 58.02 |
| At least 100 actual PA | 80 | 24.46 | 24.40 | 21.48 | 19.84 |
| At least 200 actual PA | 59 | 19.62 | 19.58 | 18.99 | 15.58 |
| Fewer than 200 training PA | 65 | 75.54 | 75.41 | 38.15 | 71.59 |

Errors are in runs per 600 PA. Observed-play RE24 applies the frozen matrix to the actual 2026 base-out transitions and runs. Event-mix actuals apply the training outcome weights to the observed 2026 outcome counts. Both subtract the training league baseline. CSV errors are projected minus observed.

V3 adds 424 training observations without batting results. For two outs and a runner on first, 239 added observations changed expected runs from 0.2034 to 0.1941. Both versions use the same players and actual PA. The table uses each version’s expectancy matrix for its observed-play target. On the same corrected v3 target, RMSE for the 200+ PA cohort is 19.587 with the v2 forecast and 19.581 with the v3 forecast.

The proposal’s 18.0 RMSE is 1.58 lower than the v3 observed-play RMSE for the 200+ PA cohort. The proposal’s cohort and scoring calculation are unverified, so this is a descriptive comparison. [Proposal, page 9](references/proposal.pdf)

Run `uv run pytest tests/test_cpbl_projections.py` to check hand-calculated event, shrinkage, and holdout results.

## V4 runner attribution

Version `cpbl-2026-marcel-200pa-re24-runner-credit-v4` introduced runner attribution. It uses the same fixed Marcel projection with 200 PA of shrinkage. Its training expectancy excludes unchanged placeholder rows. A separately identifiable steal, caught stealing, or pickoff is credited to the runner when the feed supports the transition. Shared final-pitch rules are:

| Shared final pitch | RE24 attribution |
| --- | --- |
| Walk and steal | Entire play to the batter |
| Strikeout and successful steal | Entire play to the runner |
| Strikeout and caught stealing or pickoff | Batter gets the strikeout with bases held fixed. Runner gets the remaining transition. |
| Other shared combinations | Retain the team value and official PA. Leave the player allocations blank and exclude them from batting RE24 valuation. |

The 2026 runner audit CSV records team, batter, and runner values. Of 173 shared final pitches in training, six are unallocated. Of 61 in the holdout, one is unallocated, leaving 27,090 of 27,091 holdout PA in the observed batting RE24 denominator.

| Matched cohort | Players | Observed-play RMSE v3 | Observed-play RMSE v4 |
| --- | ---: | ---: | ---: |
| All | 161 | 63.626 | 62.995 |
| At least 100 actual PA | 80 | 24.402 | 24.372 |
| At least 200 actual PA | 59 | 19.581 | 19.501 |
| Fewer than 200 training PA | 65 | 75.407 | 75.503 |

Errors are in runs per 600 PA. With both forecasts scored against the same v4 actuals, the 200+ PA RMSE is 19.505 for v3 and 19.501 for v4.


## V5 strikeout and successful steal

The current version is `cpbl-2026-marcel-200pa-re24-runner-credit-v5`. A strikeout and single successful steal now split at the same intermediate state used for caught stealing and pickoffs. First add the batter's out with the original runners still in place, then attribute the change from that state to the observed final state to the runner. When the strikeout makes the third out, the intermediate state has zero expectancy.

This change affects 92 shared plays in 2023–2025 and 39 in the 2026 holdout. The 60 allocated holdout plays still reconcile to team RE24. The six unallocated training plays and one unallocated holdout play retain their official PA. Fixed Marcel retains its 200 PA shrinkage.

| Matched cohort | Players | Observed-play RMSE v4 | Observed-play RMSE v5 |
| --- | ---: | ---: | ---: |
| All | 161 | 62.995 | 62.979 |
| At least 100 actual PA | 80 | 24.372 | 24.461 |
| At least 200 actual PA | 59 | 19.501 | 19.524 |
| Fewer than 200 training PA | 65 | 75.503 | 75.488 |

Errors are in runs per 600 PA. Scoring both forecasts against the same v5 actuals gives 19.521 for v4 and 19.524 for v5 in the 200+ PA cohort.
