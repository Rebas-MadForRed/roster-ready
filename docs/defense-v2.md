# CPBL defensive valuation v2

V2 combines measured UZR and experience at the same position. The coefficients are fixed at 80% quality and 20% experience. The coach’s existing position weights still determine how much the composite score affects the lineup objective.

## Scoring

- Convert cumulative UZR and defensive outs to UZR per 1,080 innings. Standardize those rates within each position using the league snapshot, weighted by defensive outs. Clip the standardized value to ±2, then shrink it toward zero by the fraction `innings / (innings + k)`. The provisional default is `k = 500 innings`.
- Use the existing position-specific `log1p(defensive PA)` score for experience. Add the two weighted contributions. A missing player rating contributes zero quality and keeps its weighted experience contribution. A position with no usable league reference contributes zero overall.
- The Parquet includes each component, quality reliability, defensive outs, and whether the case has a measured player rating or a usable league reference. The terminal report, player profile, and reason cards flag missing measured quality. Outage JSON identifies the UZR source and synthetic flag separately from the Rebas Open Data inputs. The composite is a standardized index for the coach’s objective.

## Supply a league rating snapshot

Create a UTF-8 CSV using the following columns. The values below are synthetic examples.

```csv
cutoff_date,player_id,position,uzr,defensive_outs
2026-06-30,FK001,C,-12,2700
2026-06-30,FK002,C,4,1350
```

- Use Rebas player IDs and one row per player and position per snapshot. Export a league-wide snapshot with comparable measurement windows for each position. If one player has multiple team rows at the same position, sum UZR and defensive outs for the nonoverlapping stints first.
- Supply cumulative UZR in runs and a whole number of defensive outs. Baseball innings notation such as `100.1` means 301 outs.
- `cutoff_date` is the exclusive cutoff for the rating and its comparison baseline. All evidence used in a snapshot must have been available before that date. The exporter takes the latest snapshot on or before the lineup cutoff as a single league cohort.
- Rebas displays UZR, UZR/120, defensive innings, and position splits on its public leaderboard. Rebas says coverage starts in 2023. The ODC-By 1.0 Open Data release provides game records and its schema lists no UZR table. Use a separately authorized UZR snapshot for this project, with a cutoff that can be verified independently of the leaderboard's latest update. [Rebas UZR leaderboard](https://www.rebas.tw/newstats/uzr) · [Open Data schema](https://github.com/rebas-tw/rebas.tw-open-data/blob/main/schema/README.md) · [Open Data license](https://github.com/rebas-tw/rebas.tw-open-data/blob/main/README.md) · [Rebas data access](https://www.rebas.tw/cooperations)

## Export and use it

Run from `roster-ready-def-v2` and point `--root` at an existing A/B handoff with a players table, dated fielding, and a matching fixed-Marcel projection.

```powershell
uv run python -m roster_ready.cpbl.defense_v2 --root artifacts/case --cutoff 2026-07-01 `
  --model-version "<fixed-Marcel-version>" --quality-csv "data/manual/quality.csv" `
  --rating-source "Rebas UZR, dated league export" --purpose demo
```

Set `--synthetic` when using invented ratings. Synthetic inputs are accepted for demos and rejected in backtest mode. The command prints the Parquet and companion metadata paths. Pass the new Parquet filename stem as `--defense-version` to the outage CLI.

```powershell
uv run python -X utf8 -m roster_ready.outage --root artifacts/case --team "<Rebas team ID>" `
  --as-of 2026-07-01 --cutoff 2026-07-01 --model-version "<fixed-Marcel-version>" `
  --defense-version "<new defense version>" --a 4.18 --setting example_balanced --absent "<player ID>"
```

Run `uv run pytest tests/test_cpbl_defense_v2.py` for the synthetic export and lineup checks. The same handoff options work in the Streamlit app after `streamlit run src/roster_ready/app.py --`. The app displays the rating source and flags synthetic ratings. A real CPBL evaluation requires a dated league UZR export. The fixed weights and the 500-inning shrinkage setting still need to be evaluated on held-out games. Regenerate earlier v2 exports that used other weights.
