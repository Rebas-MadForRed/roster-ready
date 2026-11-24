# 2026-11-24 — Short-term replacement lineups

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
