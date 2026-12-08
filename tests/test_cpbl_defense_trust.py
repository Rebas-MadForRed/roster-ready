import hashlib
import json
from math import log1p
from pathlib import Path
from statistics import mean, pstdev

import pandas as pd
import pytest

from roster_ready.cpbl import defense_trust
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


def test_starts_selects_the_population_and_preserves_pa_in_sample_column():
    fielding = fielding_fixture()
    fielding.loc[fielding["player_id"].eq("c"), ["games", "starts"]] = 2
    fielding.loc[fielding["player_id"].eq("b"), "starts"] = 0
    scores, groups = score_trust(fielding, CUTOFF, metric="starts")
    catcher = scores[scores["position"].eq("C")].set_index("player_id")
    assert catcher["sample_pa"].to_dict() == {"a": 3, "c": 0}
    assert catcher["score"].to_dict() == pytest.approx({"a": -1.0, "c": 1.0})
    assert groups["C"]["observed_players"] == 2


def test_explicit_seasons_and_shrinkage_match_manual_calculation():
    fielding = fielding_fixture()
    fielding.loc[fielding["player_id"].eq("c"), ["games", "pa_fielded"]] = [1, 5]
    scores, groups = score_trust(fielding, CUTOFF, seasons=[2026], shrinkage_k=5)
    catcher = scores[scores["position"].eq("C")].set_index("player_id")
    assert catcher["sample_pa"].to_dict() == {"a": 2, "b": 15, "c": 5}
    exposures = [2, 15, 5]
    prior = mean(log1p(n) for n in exposures)
    shrunk = [prior + n / (n + 5) * (log1p(n) - prior) for n in exposures]
    expected = [(x - mean(shrunk)) / pstdev(shrunk) for x in shrunk]
    assert catcher["score"].tolist() == pytest.approx(expected)
    assert catcher["shrunk"].all()
    assert not scores.loc[scores["position"].eq("SS"), "shrunk"].item()
    assert groups["C"]["prior_mean_log_experience"] == pytest.approx(prior)
    with pytest.raises(ValueError, match="seasons present"):
        score_trust(fielding, CUTOFF, seasons=[2024])


@pytest.fixture
def handoff_files(tmp_path):
    fielding = tmp_path / "data/processed/fielding" / f"{CUTOFF}.parquet"
    projection = tmp_path / "artifacts/projections/model.parquet"
    fielding.parent.mkdir(parents=True)
    projection.parent.mkdir(parents=True)
    fielding_fixture().to_parquet(fielding, index=False)
    pd.DataFrame({"player_id": ["a"], "value_per_pa": [0.0]}).to_parquet(projection)
    meta = dict(
        model_version="model",
        method="marcel",
        n_draws=1,
        train_cutoff_date=CUTOFF,
        target_season=2026,
    )
    projection.with_suffix(".meta.json").write_text(json.dumps(meta), encoding="utf-8")
    return tmp_path, fielding


def test_contract_paths_and_separate_demo_and_backtest_versions(handoff_files):
    tmp_path, fielding = handoff_files
    demo, demo_meta = export(tmp_path, CUTOFF, "model", purpose="demo")
    backtest, _ = export(tmp_path, CUTOFF, "model", purpose="backtest")
    metadata = json.loads(demo_meta.read_text(encoding="utf-8"))
    frame = pd.read_parquet(demo)
    assert list(frame.columns) == COLUMNS and demo != backtest
    assert demo.stem.startswith(f"trust-2026-demo-{CUTOFF}-")
    assert backtest.stem.startswith(f"trust-2026-backtest-{CUTOFF}-")
    assert frame["defense_version"].unique().tolist() == [demo.stem]
    assert metadata["fielding_source"] == {
        "path": f"data/processed/fielding/{CUTOFF}.parquet",
        "sha256": hashlib.sha256(fielding.read_bytes()).hexdigest(),
    }
    assert metadata["cutoff_date"] == CUTOFF and metadata["model_version"] == "model"
    assert metadata["method"]["sample_pa_column"] == "pa_fielded"
    assert len(metadata["source_sha256"]) == 64
    configured, configured_meta = export(
        tmp_path, CUTOFF, "model", purpose="demo", metric="starts", seasons=[2026], shrinkage_k=5
    )
    assert configured != demo
    configured_method = json.loads(configured_meta.read_text(encoding="utf-8"))["method"]
    assert configured_method["metric"] == "starts"
    assert configured_method["sample_pa_column"] == "pa_fielded"
    assert configured_method["seasons"] == [2026] and configured_method["shrinkage"]["k"] == 5
    with pytest.raises(FileExistsError):
        export(tmp_path, CUTOFF, "model", purpose="demo")


def test_export_without_git_and_with_a_changed_algorithm(handoff_files, monkeypatch):
    tmp_path, _ = handoff_files

    def unavailable(*args, **kwargs):
        raise FileNotFoundError("git")

    monkeypatch.setattr(defense_trust.subprocess, "check_output", unavailable)
    first, first_meta = export(tmp_path, CUTOFF, "model", purpose="demo")
    first_metadata = json.loads(first_meta.read_text(encoding="utf-8"))
    assert first_metadata["git_commit"] is None and first_metadata["git_dirty"] is None
    monkeypatch.setattr(defense_trust, "ALGORITHM_VERSION", "test-algorithm")
    second, _ = export(tmp_path, CUTOFF, "model", purpose="demo")
    assert first != second and first.exists()


@pytest.mark.parametrize(("status", "dirty"), [("", False), (" M module.py\n", True)])
def test_git_provenance_counts_tracked_changes_only(tmp_path, monkeypatch, status, dirty):
    source = tmp_path / "defense_trust.py"
    outputs = iter([f"{tmp_path.as_posix()}\nabc\n", "defense_trust.py\n", status])
    commands = []

    def check_output(command, **kwargs):
        commands.append(command)
        return next(outputs)

    monkeypatch.setattr(defense_trust.subprocess, "check_output", check_output)
    assert defense_trust.git_provenance(source) == ("abc", dirty)
    assert commands[-1] == ["git", "status", "--porcelain", "--untracked-files=no"]


def test_offseason_export_requires_explicit_target_season(handoff_files):
    tmp_path, fielding = handoff_files
    cutoff = "2025-12-01"
    meta_path = tmp_path / "artifacts/projections/model.meta.json"
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    meta["train_cutoff_date"] = cutoff
    del meta["target_season"]
    meta_path.write_text(json.dumps(meta), encoding="utf-8")
    with pytest.raises(ValueError, match="requires target_season"):
        export(tmp_path, cutoff, "model", purpose="demo")
    assert not (tmp_path / "artifacts/defense").exists()

    fielding_fixture().assign(cutoff_date=cutoff, season=2025).to_parquet(
        fielding.with_name(f"{cutoff}.parquet"), index=False
    )
    meta["target_season"] = 2026
    meta_path.write_text(json.dumps(meta), encoding="utf-8")
    exported, _ = export(tmp_path, cutoff, "model", purpose="demo")
    assert exported.stem.startswith(f"trust-2026-demo-{cutoff}-")


def test_existing_export_lock_reports_retry_path(tmp_path):
    target = tmp_path / "trust-2026-test.parquet"
    lock = tmp_path / f".{target.stem}.lock"
    lock.mkdir()
    with pytest.raises(FileExistsError, match="If no export is running") as error:
        defense_trust.write_export(pd.DataFrame(), {}, target)
    assert str(lock) in str(error.value)
    assert lock.is_dir()


def test_failed_publish_leaves_no_files_and_can_retry(handoff_files, monkeypatch):
    tmp_path, _ = handoff_files
    original = Path.replace

    def fail_parquet(self, target):
        if target.suffix == ".parquet":
            raise OSError("test write failure")
        return original(self, target)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "replace", fail_parquet)
        with pytest.raises(OSError, match="test write failure"):
            export(tmp_path, CUTOFF, "model", purpose="demo")
    assert not list((tmp_path / "artifacts/defense").iterdir())
    parquet, meta = export(tmp_path, CUTOFF, "model", purpose="demo")
    assert parquet.exists() and meta.exists()
