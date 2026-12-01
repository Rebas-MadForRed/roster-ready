# Roster Ready lineup runner

The supported forecast is fixed Marcel. The solver maximizes expected batting and position-specific fielding contribution under roster, eligibility, availability, and workload constraints. The `customize` package is an MLB/reference workflow. The `cpbl` package is only an ingestion placeholder; the A/B handoff follows [contract #17](docs/data-contract.md). No new model or solver is introduced here. CPBL ingestion, RE24 calibration, and the defensive trust export are pending.

## Run a custom snapshot

```powershell
uv sync --locked --dev
uv run python -m roster_ready.decision_model data/customize/scenarios/custom_snapshot.example.json data/customize/scenarios/custom_scenario.example.json --output data/customize/generated/custom_report.json
uv run python -m roster_ready.customize.coach_runner
```

The desktop runner uses Tkinter where installed. It accepts the same snapshot and scenario and displays the exact command. Inputs and generated reports stay local.

A version-2 snapshot contains the `as_of` date, `end` date, `team`, modeled `positions`, dated `games` with string IDs, `players`, and six league event probabilities. Every player has a unique string `id`, name, eligible positions, a `through` date strictly before `as_of`, three historical six-event count vectors ordered newest first, a current-season count vector, and a `fielding` mapping. A missing season supplies zero observations and adds no evidence. The event order is other PA, BB/HBP, 1B, 2B, 3B, HR. Fielding rows use pre-cutoff runs and innings at the actual position. The current adapter accepts position-specific Fielding Run Value. Omit defense evidence if the source does not provide compatible run values. Put source-specific metadata in additional fields; the current model only consumes the documented features. Do not mix player ID namespaces without a crosswalk.

A scenario specifies one distinct baseline player for each modeled slot. Unavailable players, players fixed outside modeled slots, per-game exclusions, return dates, locked positions, and rolling start limits can restrict assignment. Edit `model_settings` in the **snapshot** (the scenario does not override model settings): `season_weights` (1, .8, .6), `league_prior_pa` (240), `update_prior_pa` (240), `event_values`, `defense_prior_innings` (400) and `defense_sd_runs_per_1000` (10). These settings and the illustrative linear run values are assumptions. The paired uncertainty interval describes the expected contribution difference, while actual game results have additional variation.

## MLB reference adapter and replay

```powershell
uv run python -m roster_ready.customize.mlb_data --team 147 --as-of 2025-07-01 --end 2025-07-31 --positions LF CF RF DH --output data/customize/generated/yankees_20250701.json
uv run python -m roster_ready.customize.run_coach_demo
uv run python -m roster_ready.customize.season_backtest --team 147 --year 2026 --certify --output data/customize/generated/yankees_2026_fixed
```

Add `--offline` after caching the public MLB responses. Use `--cache` on the two download commands to point at an existing cache. The July scenarios use a hypothetical absence. The season replay builds a fixed Marcel forecast from 2023–2025 history and updates it with cumulative 2026 PA strictly before the game date. Both games of a doubleheader share the same forecast. The recorded coach lineup enters evaluation only. Retrospective date-level roster snapshots can differ from actual availability at first pitch.

The fixed-only replay returned all **161** Yankees lineups. The independent exact checker certified **161/161** under the same objective and position restrictions, across **6,964,926** feasible single-game assignments. Maximum gap was **2.22e-16** model runs, below the **1e-9** tolerance. The coach comparison covered **160/161** games because of a dated roster mismatch. These checks establish that the solver reaches its stated objective. They do not establish counterfactual runs or wins.

## Research results and limits

KNN remains offline with zero effect on lineup rankings. In the BABIP-adjusted 2025 holdout for 200 low-history hitters, daily fixed scored 34.42 RMSE and tuned bat-speed KNN scored 35.63 runs per 600 PA. To reproduce the research with cached data:

```powershell
uv run python -m roster_ready.customize.bat_speed_experiment --offline --output data/customize/generated/bat_speed_holdout_2025.json
```

Historical experiments are retained in [DEVLOG.md](DEVLOG.md) and Git history only. MLB results do not establish CPBL forecast accuracy. The Rebas pipeline needs the agreed CPBL data contract and training-period run weights before delivery.

## User-selected settings and ownership

Copy `config/customize.example.toml`, edit it, and pass `--settings <your-file.toml>` to either `roster_ready.customize.mlb_data` or `roster_ready.customize.season_backtest`. The existing reference defaults reproduce old experiments; they are editable assumptions, not team-approved CPBL values. Invalid numbers and unknown keys fail before fetching data. Effective settings are saved in the snapshot or replay summary.

The importer records `model_settings` and `eligibility_settings`. Each position has its own positive `min_innings`; `allow_primary_position` and `dh_all_fielders` can be disabled. These MLB screening rules are separate from CPBL record qualification and coach `min_starts`. Regenerate a snapshot after changing eligibility; editing metadata alone does not rebuild its player list.

The season replay accepts the same event values, historical weights, league/update strengths, defensive prior innings and defensive SD. These edits parameterize the existing calculation only. A custom snapshot can set the same `model_settings` directly; desktop runs preserve them.

The #17 contract uses Rebas IDs, relative runs per PA, cutoff-exclusive data and fixed Marcel `draw = 0`. MLBAM IDs, FRV and the reference runner's uncalibrated intervals must not be relabeled as CPBL projections or defensive trust. A line owns CPBL model/export work; B line owns qualification, coach controls and its single-game solver. The existing multi-game MILP stays an extension pending that handoff.
