# League-wide Rebas defense catalog

The catalog stores regular-season position UZR and catcher FRV for every team. Catcher FRV sums Rebas framing, throwing and blocking runs at the same season, source cutoff and catcher innings. All three components must be present. The existing defense scorer converts both inputs to position-relative standardized rates and applies the fixed 80% quality and 20% experience coefficients.

The combined CSV uses the existing `uzr` column for cumulative defensive runs, including FRV at catcher. Use the season-specific file for scoring. The archive-wide CSV is for inspection. The catalog records exact source timestamps, omissions and SHA-256 hashes. Raw downloads, normalized CSVs and generated cases are local data.

## Build and use

The catcher source directory has a subdirectory per season (e.g. `2025/framing.json`, `2025/throwing.json`, `2025/blocking.json`). The three site JSON paths are `/api/catcher_framing`, `/api/catcher_throwing`, and `/api/catcher_blocking`, each with `season_id` from the [source manifest](../data/manifests/rebas-defense-sources.json). The UZR directory contains the normalized per-season exports and their collection manifest. Optional game archives verify that multi-team catcher stints do not overlap.

```powershell
uv run python -m roster_ready.cpbl.defense_catalog build --catcher-dir <raw-catcher-dir> --uzr-dir <uzr-dir> --output <catalog-dir>
uv run python -m roster_ready.cpbl.defense_catalog list --catalog <catalog-dir>/catalog.json --cutoff 2026-10-26
uv run python -m roster_ready.cpbl.defense_v2 --root <handoff-dir> --cutoff 2026-10-26 --model-version <model-version> --quality-catalog <catalog-dir>/catalog.json --rating-season 2025 --purpose demo
```

Use `--rating-kind uzr` to explicitly choose an earlier UZR-only snapshot. The exporter verifies file integrity, cutoff eligibility and the selected season. It generates the same handoff artifacts used by the outage CLI and Streamlit.

The December 9 capture makes 2023–2025 combined files eligible on October 21, 2026 and the 2026 combined file eligible on December 10, 2026. The older UZR-only files are eligible from September 24. Dates reflect both the ratings and the league baseline publication in Taiwan time. This catalog gives no combined snapshot for the 2026 regular-season backtest. Later postseason scenarios still require a dated roster and the normal handoff inputs.

