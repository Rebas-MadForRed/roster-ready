import json
from pathlib import Path

import pandas as pd
import pytest

from roster_ready import eligibility, fake_data, solver

ROOT = Path(__file__).resolve().parents[1]


def test_core_handoff_fixture_round_trip(tmp_path):
    root = tmp_path / "fixture"
    paths = fake_data.write_contract_fixture(root)
    projections = pd.read_parquet(paths["projections"])
    fielding = pd.read_parquet(paths["fielding"])
    players = pd.read_parquet(paths["players"])
    roster = pd.read_csv(paths["roster"], dtype=str, keep_default_na=False)
    meta = json.loads(paths["projections_meta"].read_text(encoding="utf-8"))

    assert paths["projections"].relative_to(root).as_posix() == (
        "artifacts/projections/marcel-2026-fake.parquet"
    )
    assert paths["fielding"].relative_to(root).as_posix() == (
        "data/processed/fielding/2026-07-01.parquet"
    )
    assert set(projections["player_id"]) == set(players["player_id"]) == set(roster["player_id"])
    assert not projections["player_id"].duplicated().any()
    assert projections["model_version"].unique().tolist() == [meta["model_version"]]
    assert projections["target_season"].unique().tolist() == [meta["target_season"]]
    assert projections["draw"].unique().tolist() == [0]
    assert meta["n_draws"] == 1 and meta["method"] == "marcel" and meta["synthetic"]
    assert fielding["cutoff_date"].unique().tolist() == [meta["train_cutoff_date"]]
    assert fielding["season"].nunique() == 2 and "FK014" not in set(fielding["player_id"])
    pd.testing.assert_series_equal(
        projections.set_index("player_id")["value_per_pa"].sort_index(),
        fake_data.fake_value_per_pa().sort_index(),
        check_index_type=False,
        check_names=False,
    )

    rule = eligibility.load_rule(ROOT / "config/eligibility.toml")
    overrides = eligibility.load_overrides(paths["overrides"])
    result = eligibility.build_eligibility(fielding, roster["player_id"], rule, overrides)
    row = result.table.set_index(["player_id", "position"]).loc[("FK014", "SS")]
    assert not row["record_eligible"] and row["eligible"]
    assert (
        row["basis"] == eligibility.OVERRIDE_ADD
        and row["override_reason"] == overrides.at[0, "reason"]
    )

    scores = solver.build_scores(
        roster["player_id"],
        projections.set_index("player_id")["value_per_pa"],
        fake_data.FAKE_PA_PER_GAME,
    )
    assert solver.solve(
        solver.build_feasibility(roster["player_id"], result.matrix()), scores
    ).feasible
    out = solver.build_feasibility(
        roster["player_id"], result.matrix(), unavailable=("FK001", "FK002")
    )
    assert not solver.solve(out, scores).feasible

    with pytest.raises(FileExistsError):
        fake_data.write_contract_fixture(root)
