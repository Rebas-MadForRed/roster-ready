# Development record

## 2026-12-01 — Issue #25 packaging and contract settings

Reviewed issue #25 and PR #17, including their discussion. The earlier `b183f18` commit already moved runtime modules to `src/roster_ready/`, tests to `tests/`, and small fixtures to `tests/fixtures/`. This follow-up preserves that layout and verifies pytest discovery. Work is isolated on `codex/issue25-contract-settings`, based on current main plus the packaged reference branch; concurrent CPBL work is excluded.

The MLB importer and season replay now accept `--settings` with a user-edited TOML file. Historical example values remain 400 defensive prior innings, SD 10 runs per 1,000 innings, nine innings per position, primary-position/DH allowances, the six linear event values, season weights and regression strengths. They are editable assumptions, not human-approved CPBL defaults. Inputs are validated, and effective settings are recorded in snapshots/replay reports. Custom snapshots already support `model_settings`; the guide now correctly distinguishes them from scenario settings.

The active contract summary preserves #17's Rebas IDs, units, cutoff-exclusive semantics and file paths. Fixed Marcel exports use `draw = 0`, `n_draws = 1`. CPBL coach weights, trust-score choices and `min_starts` remain user/team decisions with A/B ownership; no new CPBL model, exporter, coach-settings implementation or solver was added. Existing core model and solver files were not modified. The MLB replay changes only wire settings into its existing calculation.

Bayesian prediction is retired from active architecture and roadmap. The November experiment below, the original proposal and the archived #17 draft are historical records only. Its convergence/calibration limitations were not resolved, and no further design depends on it. Existing MLB uncertainty simulations are retained as uncalibrated research outputs, not CPBL posterior exports.

No PR, issue comment or push was requested or performed. New commits use Conventional Commits; old shared history is not rewritten.

Validation in the isolated worktree: `uv sync --locked --offline --dev`, Ruff check and format check passed; pytest discovered and passed 127 tests plus 63 subtests. Three existing NumPy warnings occur in the eligibility tests that deliberately supply infinity. The source distribution and wheel built successfully and contain the expected runtime modules, tests and example configuration. The custom snapshot CLI smoke test completed and wrote a local report. On Windows, the workflow tests need Git Bash and the existing local `jq.exe` on PATH; the sandbox initially blocked Git Bash, so the successful full run used normal process permissions. No guard or test was skipped or disabled.

## Historical entries (commands and plans may be superseded)

### 2026-12-01 follow-up — remove the hidden jq test dependency

The user reproduced partial pytest failures on the normal PATH: the main workflow tests exited 127 with `jq: command not found`. The earlier successful run depended on a temporary PATH adjustment and did not fix that prerequisite. The guard workflow now parses the event and PR JSON with Python's standard library, preserving the merged-main-PR filter, repository check, retries and force-push detection. Test shell stubs use explicit LF endings and the test's own Python interpreter; local shell functions ensure `gh` and `sleep` cannot fall through to real commands. A failing `jq` stub exercises the actual workflow body and guards against reintroducing the dependency. The focused three workflow tests and four subtests pass without a jq PATH adjustment. An independent agent reviewed the change and found no actionable issues. The user has now authorized opening the issue #25 PR; model and solver scope remains unchanged.

### 2026-11-24 — Short-term replacement lineups

The coaching decision is who starts while a position player is unavailable. Rank complete assignments across the specified positions, including the option to move another starter. Positions omitted from a snapshot are assumed fixed and their occupants must be excluded from the candidate pool. Each candidate can occupy one slot.

Run from this directory with Python 3.10 or later:

    python lineup.py phillies_20230905.json
    python lineup.py example.json
    python -m unittest discover

The Phillies replay freezes a two-candidate SS decision for Sept 5–6, 2023. All other starters are held fixed. It uses 2022 regular-season totals only. Using season totals makes the first example reproducible and avoids accidentally importing September 2023 outcomes. A fuller replay should include all pregame 2023 appearances and the active roster. The second fixture is fictional and exercises a two-position reshuffle.

Batting inputs approximate runs above average as (player wOBA minus league wOBA) times PA divided by the wOBA scale. The 2022 league inputs are .310 and 1.259. Sosa had .282 over 190 PA and Castro had .314 over 278 PA. SS fielding inputs use Defensive Runs Saved and decimal innings. Baseball's 282.2 denotes 282 and two thirds. Use consistent metrics across candidates.

Sources: [Sosa batting](https://baseballsavant.mlb.com/savant-player/624641), [Castro batting](https://baseballsavant.mlb.com/savant-player/666801), [league constants](https://www.fangraphs.com/tools/guts?type=cn), [2022 NL shortstop fielding](https://www.baseball-reference.com/leagues/NL/2022-specialpos_ss-fielding.shtml), [Phillies transaction](https://www.mlb.com/press-release/press-release-phillies-place-turner-on-paternity-list-recall-wilson).

The baseline uses recency-weighted totals and zero runs above average as the prior mean. Current year and three previous years have weights 1, .8, .6, .4. History rows must describe disjoint periods within a season. The demonstration priors of 200 PA and 400 innings are assumptions. Four PA and nine defensive innings per start are planning assumptions too. Scores use the same lineup each scheduled game. Extending the window scales the run difference without changing the order until matchups, rest, or player availability vary by game. Point estimates do not include calibrated intervals.

Defense uses only eligible positions with observed innings. The transfer experiment tests whether a player's source-position performance improves a target-position forecast. Supply one CSV per ordered position pair and one observation per player and target year. The columns are player_id, target_year, history_through_year, source_runs_per_1000, baseline_runs_per_1000, target_runs and target_innings. Both predictors must be computed from data before the target year. For a player with no target history, the baseline rate is zero above position average. Run:

    python transfer.py ss_to_3b.csv --first-test-year 2024

The fit estimates a ridge-shrunk correction to the baseline. Held-out error is innings-weighted RMSE in runs per 1,000 innings. Keep the correction experimental pending a multi-season MLB backtest, including checks for players with few prior target innings. Restrict interpretation to players who actually received opportunities at the destination.

## 2026-11-25 — Bayesian Marcel and offline lineup comparison

Open lineup_dashboard.html directly in a browser. To generate another reproducible synthetic league, run `uv run python build_dashboard.py --seed 43 --output alternate.html` from the project checkout. The generator uses NumPy and SciPy. Run the focused checks with `python -m unittest test_model test_marcel`.

We used the proposal's multinomial extension of [Bayesian Marcel](https://www.pymc-labs.com/blog-posts/bayesian-marcel). Each player-season has six event probabilities under a common Dirichlet distribution. Log concentrations have normal priors centered on the synthetic league. A Dirichlet(5,4,3) prior gives more initial weight to the newest year. Subsequent-season event counts for 36 training hitters update those weights. Forecast-player histories also inform league parameters, and forecast-year outcomes are excluded. Zero PA gives a prior-only season. A NumPy/SciPy sampler implements Gibbs event allocation and Metropolis updates for the weights and population concentrations. Four independently seeded chains retain 600 draws each after 500 warmup iterations. Formal convergence and real-league calibration remain outstanding.

The dashboard ranks lineups using posterior mean batting runs and the existing defensive estimate. It compares each fixed lineup against the same replacement lineup on paired draws. Intervals describe uncertainty in expected batting contribution, conditional on fixed fielding, linear event values and playing time. The synthetic schedule includes off days. A longer window scales the same assignments. The Turner replay and original fixture retain their original baseline model.

### Defensive research and intended validation

For MLB, use position-specific Fielding Run Value as the defensive outcome, with range, throwing and double-play components where applicable. Catchers have additional components. Use the underlying opportunities or innings as exposure. Adding OAA to total FRV would duplicate its range component. The historical Turner fixture uses DRS. [MLB definition](https://www.mlb.com/glossary/statcast/fielding-run-value) · [Savant leaderboard](https://baseballsavant.mlb.com/leaderboard/fielding-run-value)

For sparse samples, partially pool a player's rate toward the league and position distribution. Show opportunities, uncertainty and the observed position history. A player with no target-position history receives a prior-only estimate and requires independent evidence of eligibility. Fit the shrinkage on earlier seasons, then compare held-out errors and 90% interval coverage by exposure. Assess prior-only and cross-position candidates separately. [Bayesball fielding research](https://arxiv.org/abs/0802.4317)

For CPBL, first audit batted-ball zone, trajectory and defender attribution on both hits and outs. If a responsible defender cannot be identified reliably, show positional experience or group-level expected outs. A CPBL individual fielding model requires local calibration. [Rebas plate appearance schema](https://github.com/rebas-tw/rebas.tw-open-data/blob/main/schema/PA.md)
