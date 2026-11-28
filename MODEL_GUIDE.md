# MLB coaching decision model

This reconstruction moves from a static ranking to a constrained schedule of position-player assignments. It is an executable research prototype, not a validated prediction of wins. Public MLB data now supplies the input; custom team data can later implement the same snapshot contract.

## What the coach is deciding

| Decision | Short absence: next game to about 14 days | Longer absence: several weeks to months |
|---|---|---|
| Primary question | Who covers the missing player's work now? | Which feasible allocation covers the whole schedule? |
| Action | Direct replacement or several linked position changes | Daily assignments, planned rest, return-date alternatives; later, eligible call-up scenarios |
| Information emphasis | Current roster, position readiness, near-term opportunity and uncertainty | Same talent forecast plus accumulating workload, availability and schedule constraints |
| Model output | First-game assignment, alternatives, batting/defense tradeoff | Full schedule, start totals, baseline difference, return/rest sensitivity |
| Validation | Next 7/14-day batting predictions and legal decision replays | Next 90-day batting predictions, workload feasibility and re-planning |

Those day ranges define prototype evaluation windows, not a scientific dividing line. A different time horizon alone should **not** reverse a ranking. With unchanged talent, availability and playing-time assumptions, the same lineup can remain best. Changes need an identifiable cause such as rest or a returning player.

In-game pinch-hitting, pinch-running and defensive substitutions are a separate decision problem: inning, score, bases, outs, batting order, removed-player restrictions, remaining bench and opponent responses matter. The present executable does not simulate those game states or claim a win-probability gain.

## Model and evidence

1. **Freeze inputs before the decision.** Batting history uses three completed seasons and current-season game logs strictly before `as_of`. Bayesian training uses an earlier three-season input window and the following completed season. Candidate IDs do not overlap the training cohort. Current-season future outcomes enter only the separate evaluation process.
2. **Keep a transparent benchmark.** The fixed model weights prior seasons 1, .8 and .6 and adds 240 league-average PA. Its current-season update combines that preseason mean with observed PA using a 240-PA preseason strength. This is Marcel-inspired; it does not include a fitted age correction and should not be presented as a full implementation of original Marcel.
3. **Compare an experimental hierarchical model.** The existing Gibbs/Metropolis model learns season weights and population concentrations from real historical MLB event counts. Four chains forecast six event categories. The prior center now comes from the real pre-cutoff league. Current PA updates a mixture of Dirichlet distributions; convergence and effective-sample diagnostics must accompany results. It is not automatically preferred over the simpler benchmark.
4. **Translate batting probabilities into a run proxy.** Six exhaustive categories are other PA, BB/HBP, single, double, triple, HR. The inherited linear values are `[0, .55, .72, 1.01, 1.28, 1.65]`. Subtract the prior-year league rate and multiply by expected PA. These are illustrative fixed values, not a freshly calibrated RE24 model, wOBA or WAR. Sacrifices, reached-on-error and other non-hit outcomes are grouped in the first category.
5. **Treat defense separately.** Use position-specific Savant Fielding Run Value with outs converted to innings (`outs / 3`). Never add OAA to total FRV. Historical performance is shrunk toward the position-average zero with an assumed 400-inning prior. The uncertainty prior has SD 10 runs per 1,000 innings. These defensive assumptions need heldout calibration. Missing FRV produces an explicit prior-only estimate; observed innings and positional eligibility remain separate fields.
6. **Optimize a complete assignment for each game.** A player occupies at most one modeled slot; every modeled slot is filled. Fixed starters elsewhere are excluded. Coach-specified availability, locked positions and rolling calendar rest limits are hard constraints. An exact mixed-integer solver maximizes expected batting-plus-fielding contribution under these constraints. The baseline is the feasible schedule closest to the supplied coach lineup, breaking ties by expected contribution.
7. **Explain the comparison.** Report batting and defensive differences, paired 90% uncertainty intervals, probability of a positive expected-contribution difference, and the cost of forcing alternative first-game choices. Shared players cancel in paired comparisons. These intervals do not describe the distribution of actual runs scored in a few games. No unvalidated runs-to-wins conversion is supplied.

The system separates **prediction**, **feasibility**, and **choice**. A good hitter is not useful at a position he cannot currently cover. A legal lineup is not necessarily the highest-value lineup. A small estimated edge is not strong evidence for a coaching change.

## Lasting improvement and comparable players

The meeting transcript and prior discussion support testing a comparable-player approach; they do not establish that it works. The production ranking therefore keeps KNN disabled.

The next model should use historical **player-months**, with age/experience, preseason forecast, prior skill level, recent skill change and denominators. Candidate signals are chase per outside-zone pitch, in-zone contact per swing, strikeouts per PA, hard-hit per tracked batted ball and barrels per PA. Match level **and change**, shrink noisy changes, standardize using training years only, and handle missing tracking explicitly. A short run of hits is weak evidence without a supported process change.

The target is the player's next-90-day batting forecast error **after** the base Marcel model, avoiding double counting the same recent performance. Every neighbor's label window must finish before the query date; purge overlapping train/test windows. Keep demoted and low-PA players in the cohort and mark zero-PA labels unobserved. Evaluate 7/14-day and 90-day performance separately, especially sparse-history players. Learn neighbor count, distance weights and residual adjustment strength on earlier seasons; enable the correction only after an untouched later-season test improves the intended use case and uncertainty calibration.

Do not invent player-development gains merely to make the long-term model different. Development, aging, platoon effects, park effects and opponent-pitch mix require separate fitted components and ablation tests.

## Data contract and limits

`mlb_data.py` obtains dated active roster, MLB hitting totals, game logs, fielding experience, schedule, and prior-year position-specific FRV. Raw responses are cached by URL hash with retrieval timestamps and content hashes; normalized snapshots carry provenance. `--offline` reconstructs from that cache. Full-season current-year totals and realized future starting pitchers are excluded from model inputs.

Historical endpoints are retrieved retrospectively, so this is not an archived reconstruction of every fact known before first pitch. Later schedule corrections, same-day transactions and retrospective stat revisions can remain. A deployable replay needs timestamped roster/lineup/probable-pitcher archives and transaction-effective times. Publicly accessible MLB data is not automatically unrestricted open-licensed data; preserve source terms and attribution.

Eligibility currently screens primary position or at least nine recent historical innings. That threshold is a prototype assumption, not an MLB rule or proof of readiness. Public data cannot settle an individual's health, warmup status or a coach's private workload limits. Scenario constraints represent those inputs explicitly.

Forecasts stay frozen over each planning run. To simulate a coach responding to new evidence, obtain a new dated snapshot and solve again; never let future simulated outcomes or observed historical choices leak backward into the earlier decision. A return-date sensitivity is an assumed scenario, not an injury-duration prediction. The active roster stays fixed: call-up/option/40-man feasibility and future transactions are not implemented.

## Run the real-data example

From this directory, use Python with NumPy and SciPy installed:

```powershell
python mlb_data.py --team 147 --as-of 2025-07-01 --end 2025-07-31 --positions LF CF RF DH --output data/yankees_20250701.json
python build_coach_scenarios.py
python decision_model.py data/yankees_20250701.json data/short_scenario.json --output data/short_fixed_report.json
python decision_model.py data/yankees_20250701.json data/long_scenario.json --output data/long_fixed_report.json
python decision_model.py data/yankees_20250701.json data/short_scenario.json --method bayesian --output data/short_bayesian_report.json
python decision_model.py data/yankees_20250701.json data/long_scenario.json --method bayesian --output data/long_bayesian_report.json
python decision_model.py data/yankees_20250701.json data/return_scenario.json --output data/return_fixed_report.json
python -m unittest discover -v
```

Use `--offline` on the import command after downloading. The bundled examples use the real July 1, 2025 Yankees roster and July schedule with a **hypothetical** Bellinger absence. Five other starting positions are held fixed; four slots are optimized. The three-game and 25-game scenarios compare a supplied baseline with alternatives. The long scenario adds explicitly assumed coach rest limits; a third scenario assumes a July 15 return. None is a claim that Bellinger was injured then or that the Yankees actually chose the supplied baseline.

## Validation before coaching deployment

Software tests check no-lookahead cutoffs, counts, assignment uniqueness, fixed exclusions, rest across calendar days and doubleheaders, missing defense, and coherent paired comparisons. Those tests establish implementation behavior, not forecast accuracy.

The separate historical batting evaluation compares the frozen forecast with subsequent actual PA. Report PA-weighted error, player counts, PA counts and zero-opportunity players. It cannot reveal what an unchosen hitter would have done in another player's PA. Matching a manager's lineup is descriptive agreement, not proof of optimality; observed wins and RBI cannot establish the causal effect of the recommended substitution.

Before a production claim, run rolling-origin replays across multiple seasons and teams, calibrate predictive intervals, compare fixed/league-only/preseason-only/hierarchical baselines, and test low-PA and prior-only defensive subsets. Quantify posterior Monte Carlo stability and perform sensitivity to prior strengths, defense uncertainty, playing time and eligibility. Fit game-state transition models separately before claiming tactical or win-probability improvements.

## Sources and meeting alignment

- The November 24 mentor meeting prioritized explanations, defensible missing-data assumptions and complete dated examples.
- [Bayesian Marcel, PyMC Labs](https://www.pymc-labs.com/blog-posts/bayesian-marcel): hierarchical projection reference. Its hard-hit example does not by itself validate this multinomial extension.
- [Statcast CSV documentation](https://baseballsavant.mlb.com/csv-docs): event, pitch and tracking fields for the future skill-change experiment.
- [pybaseball fielding documentation](https://github.com/jldbc/pybaseball/blob/master/docs/statcast_fielding.md): public leaderboards and position-specific FRV access.
- [MLB Fielding Run Value definition](https://www.mlb.com/glossary/statcast/fielding-run-value): integrated defensive metric; avoid duplicate components.
- [MLB roster glossary](https://www.mlb.com/glossary/transactions/26-man-roster): roster eligibility context; a future call-up optimizer needs versioned transaction rules.

The commands generate plans in `data/*_report.json`, the observed Phillies choices in `data/phillies_actual_comparison.json`, and the Yankees batting holdout in `data/replay_evaluation.json`. Generate the snapshots and cache locally before running the replays.

To reproduce the holdout and the documented absence from the existing cache:

```powershell
python run_coach_demo.py --draws 4800 --warmup 4000
python evaluate_replay.py --snapshot data/yankees_20250701.json --fixed-report data/short_fixed_report.json --bayesian-report data/short_bayesian_report.json
python mlb_data.py --team 143 --as-of 2023-09-05 --end 2023-09-06 --positions SS 3B --output data/phillies_20230905_public.json
python run_phillies_case.py
```

The Bayesian fit still flagged convergence and low effective sample size at these settings. `residual_knn.py` is a separate walk-forward experiment and has yet to be evaluated on real MLB skill features.
