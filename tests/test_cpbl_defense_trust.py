import hashlib
import json

import pandas as pd
import pytest

from roster_ready.cpbl.defense_trust import COLUMNS, export, score_trust

CUTOFF = "2026-07-02"


def fielding_fixture():
    return pd.DataFrame(
        [
            (CUTOFF, "a", "T1", 2025, "C", 1, 1, 0),
            (CUTOFF, "a", "T2", 2026, "C", 1, 2, 1),
            (CUTOFF, "b", "T1", 2026, "C", 3, 15, 1),
            (CUTOFF, "c", "T2", 2026, "C", 0, 0, 0),
            (CUTOFF, "a", "T2", 2026, "SS", 1, 5, 1),
        ],
        columns=[
            "cutoff_date",
            "player_id",
            "team_id",
            "season",
            "position",
            "games",
            "pa_fielded",
            "starts",
        ],
    )


def test_hand_calculated_positions_and_no_shrinkage():
    scores, groups = score_trust(fielding_fixture(), CUTOFF, clip=0.75)
    a, b = scores.loc[scores["position"].eq("C")].itertuples(index=False)
    assert (a.player_id, a.sample_pa, a.score) == ("a", 3, -0.75)
    assert (b.player_id, b.sample_pa, b.score) == ("b", 15, 0.75)
    assert scores.loc[scores["position"].eq("SS"), "score"].tolist() == [0]
    assert not scores["shrunk"].any() and "c" not in scores["player_id"].tolist()
    assert groups["C"]["observed_players"] == groups["C"]["clipped_players"] == 2
    assert groups["SS"]["sd"] == 0


def test_wrong_cutoff_or_future_season_is_rejected():
    with pytest.raises(ValueError, match="match the requested cutoff"):
        score_trust(fielding_fixture(), "2026-07-01")
    with pytest.raises(ValueError, match="outside the exclusive cutoff"):
        score_trust(fielding_fixture().assign(season=2027), CUTOFF)


def test_contract_paths_and_separate_demo_and_backtest_versions(tmp_path):
    fielding = tmp_path / "data/processed/fielding" / f"{CUTOFF}.parquet"
    projection = tmp_path / "artifacts/projections/model.parquet"
    fielding.parent.mkdir(parents=True)
    projection.parent.mkdir(parents=True)
    fielding_fixture().to_parquet(fielding, index=False)
    pd.DataFrame({"player_id": ["a"], "value_per_pa": [0.0]}).to_parquet(projection)
    meta = dict(model_version="model", method="marcel", n_draws=1, train_cutoff_date=CUTOFF)
    projection.with_suffix(".meta.json").write_text(json.dumps(meta), encoding="utf-8")
    demo, demo_meta = export(tmp_path, CUTOFF, "model", purpose="demo")
    backtest, _ = export(tmp_path, CUTOFF, "model", purpose="backtest")
    metadata = json.loads(demo_meta.read_text(encoding="utf-8"))
    frame = pd.read_parquet(demo)
    assert list(frame.columns) == COLUMNS and demo != backtest
    assert frame["defense_version"].unique().tolist() == [demo.stem]
    assert metadata["fielding_source"] == {
        "path": f"data/processed/fielding/{CUTOFF}.parquet",
        "sha256": hashlib.sha256(fielding.read_bytes()).hexdigest(),
    }
    assert metadata["cutoff_date"] == CUTOFF and metadata["model_version"] == "model"
    with pytest.raises(FileExistsError):
        export(tmp_path, CUTOFF, "model", purpose="demo")
