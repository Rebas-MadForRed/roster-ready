# Customize data workflow

Supply a normalized snapshot and scenario or generate a reference snapshot with the MLB adapter. Use `input/` for local inputs, `cache/` for downloaded responses, and `generated/` for reports. Git ignores these directories. The checked-in `scenarios/` files contain coaching assumptions for the July 2025 MLB example.

See the [model guide](../../MODEL_GUIDE.md) for the snapshot contract and commands. Keep your own source identifiers consistent throughout a snapshot and scenario. MLB snapshots identify their IDs as `MLBAM`.
