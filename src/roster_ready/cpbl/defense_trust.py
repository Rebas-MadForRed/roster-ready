"""Export standardized CPBL position experience as first-tier defensive trust."""

import argparse
import hashlib
import json
import re
import subprocess
from datetime import UTC, date, datetime
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import pandas as pd

from roster_ready.eligibility import validate_fielding

METRICS = {"defensive-pa": "pa_fielded", "starts": "starts"}
ALGORITHM_VERSION = "log-experience-v2"
COLUMNS = ["defense_version", "player_id", "position", "tier", "score", "sample_pa", "shrunk"]


def score_trust(
    fielding, cutoff, *, metric="defensive-pa", clip=2.0, seasons=None, shrinkage_k=0.0
):
    """Use equal-weighted observed player-position totals for each position's reference group."""
    day = date.fromisoformat(cutoff)
    if not np.isfinite(clip) or clip <= 0:
        raise ValueError("The score cap must be finite and positive")
    if not np.isfinite(shrinkage_k) or shrinkage_k < 0:
        raise ValueError("Shrinkage k must be finite and nonnegative")
    if metric not in METRICS:
        raise ValueError(f"Unknown experience metric: {metric}")
    metric_column = METRICS[metric]
    fielding = validate_fielding(fielding)
    if fielding.empty or not fielding["cutoff_date"].astype(str).eq(cutoff).all():
        raise ValueError("Fielding must be nonempty and match the requested cutoff")
    if fielding["season"].gt(day.year).any() or (
        (day.month, day.day) == (1, 1) and fielding["season"].eq(day.year).any()
    ):
        raise ValueError("Fielding includes a season outside the exclusive cutoff")
    for column in ("player_id", "team_id"):
        if (
            not fielding[column]
            .map(lambda value: isinstance(value, str) and bool(value.strip()))
            .all()
        ):
            raise ValueError(f"{column} must contain nonempty Rebas IDs")
    if seasons is not None:
        selected = set(seasons)
        missing = sorted(selected - set(fielding["season"]))
        if not selected or missing:
            raise ValueError(f"Select one or more seasons present in fielding; missing: {missing}")
        fielding = fielding.loc[fielding["season"].isin(selected)]
    counts = fielding.groupby(["player_id", "position"], as_index=False)[
        ["pa_fielded", "starts"]
    ].sum()
    observed = counts.loc[counts[metric_column].gt(0)].copy()
    if observed.empty:
        raise ValueError(f"No observed player-position pairs with positive {metric_column}")
    observed["log_experience"] = np.log1p(observed[metric_column])
    observed["shrunk"] = False
    summary = {}
    for pos, group in observed.groupby("position", sort=True):
        values = group["log_experience"]
        prior_mean = float(values.mean())
        if shrinkage_k:
            units = group[metric_column]
            reliability = units / (units + shrinkage_k)
            observed.loc[group.index, "shrunk"] = values.ne(prior_mean)
            values = prior_mean + reliability * (values - prior_mean)
        mean, sd = float(values.mean()), float(values.std(ddof=0))
        if values.nunique() == 1:
            sd = 0.0
        z = (values - mean) / sd if sd else pd.Series(0.0, index=group.index)
        observed.loc[group.index, "score"] = z.clip(-clip, clip)
        summary[pos] = dict(
            mean=mean,
            sd=sd,
            observed_players=len(group),
            clipped_players=int(z.abs().gt(clip).sum()),
            prior_mean_log_experience=prior_mean if shrinkage_k else None,
        )
    observed["tier"] = "trust"
    return observed.rename(columns={"pa_fielded": "sample_pa"}), summary


def git_provenance(source):
    """Report the source checkout when Git can identify the installed module."""
    git_args = dict(text=True, encoding="utf-8", stderr=subprocess.DEVNULL)
    try:
        root, commit = subprocess.check_output(
            ["git", "rev-parse", "--show-toplevel", "HEAD"], cwd=source.parent, **git_args
        ).splitlines()
        root = Path(root)
        relative = source.relative_to(root).as_posix()
        subprocess.check_output(
            ["git", "ls-files", "--error-unmatch", "--", relative], cwd=root, **git_args
        )
        status = subprocess.check_output(
            ["git", "status", "--porcelain", "--untracked-files=no"], cwd=root, **git_args
        )
    except (OSError, ValueError, subprocess.CalledProcessError):
        return None, None
    return commit, bool(status.strip())


def write_export(scores, metadata, target, *, columns=COLUMNS):
    """Stage the pair before publishing it, with one writer per version."""
    target_meta = target.with_suffix(".meta.json")
    target.parent.mkdir(parents=True, exist_ok=True)
    lock = target.parent / f".{target.stem}.lock"
    try:
        lock.mkdir()
    except FileExistsError as exc:
        raise FileExistsError(
            f"Defense export is locked at {lock}. Wait for the running export. "
            "If no export is running, remove the stale lock directory and retry."
        ) from exc
    try:
        if target.exists() or target_meta.exists():
            raise FileExistsError(f"Defense version already exists: {target.stem}")
        with TemporaryDirectory(dir=target.parent) as temp:
            staged = Path(temp) / target.name
            staged_meta = staged.with_suffix(".meta.json")
            scores[columns].to_parquet(staged, index=False)
            staged_meta.write_text(
                json.dumps(metadata, indent=2, allow_nan=False) + "\n", encoding="utf-8"
            )
            staged_meta.replace(target_meta)
            try:
                staged.replace(target)
            except OSError:
                target_meta.unlink(missing_ok=True)
                raise
    finally:
        lock.rmdir()
    return target, target_meta


def read_source(root, cutoff, model_version):
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", model_version):
        raise ValueError("Model version must be a filename stem")
    day = date.fromisoformat(cutoff)
    if day.isoformat() != cutoff:
        raise ValueError("Cutoff must use YYYY-MM-DD")
    fielding = root / "data/processed/fielding" / f"{cutoff}.parquet"
    projection = root / "artifacts/projections" / f"{model_version}.parquet"
    meta = json.loads(projection.with_suffix(".meta.json").read_text(encoding="utf-8"))
    if (
        meta.get("model_version") != model_version
        or meta.get("train_cutoff_date") != cutoff
        or meta.get("method") != "marcel"
        or type(meta.get("n_draws")) is not int
        or meta["n_draws"] != 1
    ):
        raise ValueError("Projection metadata must match the model, cutoff, and fixed Marcel")
    target_season = meta.get("target_season")
    if type(target_season) is not int or not 1000 <= target_season <= 9999:
        raise ValueError("Projection metadata requires target_season as a four-digit year")
    with fielding.open("rb") as file:
        digest = hashlib.file_digest(file, "sha256").hexdigest()
        file.seek(0)
        table = pd.read_parquet(file)
    with projection.open("rb") as file:
        projection_sha = hashlib.file_digest(file, "sha256").hexdigest()
    return table, target_season, fielding.relative_to(root).as_posix(), digest, projection_sha


def export(
    root,
    cutoff,
    model_version,
    *,
    purpose,
    metric="defensive-pa",
    clip=2.0,
    seasons=None,
    shrinkage_k=0.0,
):
    if purpose not in ("demo", "backtest"):
        raise ValueError("Purpose must be demo or backtest")
    table, target_season, fielding_path, digest, projection_sha = read_source(
        root, cutoff, model_version
    )
    seasons = tuple(seasons) if seasons is not None else None
    scores, groups = score_trust(
        table, cutoff, metric=metric, clip=clip, seasons=seasons, shrinkage_k=shrinkage_k
    )
    source = Path(__file__).resolve()
    source_sha = hashlib.sha256(source.read_text(encoding="utf-8").encode("utf-8")).hexdigest()
    commit, dirty = git_provenance(source)
    settings = dict(
        algorithm_version=ALGORITHM_VERSION,
        formula="log1p",
        metric=METRICS[metric],
        sample_pa_column="pa_fielded",
        shrinkage=(
            dict(
                k=shrinkage_k, prior="position mean log experience", weight="metric / (metric + k)"
            )
            if shrinkage_k
            else None
        ),
        seasons=sorted(set(seasons))
        if seasons is not None
        else sorted(map(int, table["season"].unique())),
        population="CPBL players with positive selected experience at the same position",
        clip=[-clip, clip],
        ddof=0,
    )
    fingerprint = hashlib.sha256(
        json.dumps(
            [cutoff, target_season, model_version, digest, projection_sha, source_sha, settings],
            sort_keys=True,
        ).encode()
    ).hexdigest()[:12]
    version = f"trust-{target_season}-{purpose}-{cutoff}-{fingerprint}"
    scores["defense_version"] = version
    target = root / "artifacts/defense" / f"{version}.parquet"
    metadata = dict(
        defense_version=version,
        tier="trust",
        purpose=purpose,
        target_season=target_season,
        cutoff_date=cutoff,
        model_version=model_version,
        fielding_source=dict(path=fielding_path, sha256=digest),
        projection_sha256=projection_sha,
        method=settings,
        standardization=dict(
            unit="position-standardized log experience before clipping",
            clip=settings["clip"],
            groups=groups,
        ),
        git_commit=commit,
        git_dirty=dirty,
        source_sha256=source_sha,
        created_at=datetime.now(UTC).isoformat(),
        attribution="Rebas Open Data (ODC-By 1.0)",
    )
    return write_export(scores, metadata, target)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("."))
    parser.add_argument("--cutoff", required=True, help="Exclusive cutoff, YYYY-MM-DD")
    parser.add_argument("--model-version", required=True)
    parser.add_argument("--purpose", required=True, choices=("demo", "backtest"))
    parser.add_argument("--metric", choices=METRICS, default="defensive-pa")
    parser.add_argument("--clip", type=float, default=2.0)
    parser.add_argument(
        "--seasons", type=int, nargs="+", help="Include only these fielding seasons"
    )
    parser.add_argument(
        "--shrinkage-k", type=float, default=0.0, help="Prior weight in metric units"
    )
    args = parser.parse_args()
    for path in export(
        args.root,
        args.cutoff,
        args.model_version,
        purpose=args.purpose,
        metric=args.metric,
        clip=args.clip,
        seasons=args.seasons,
        shrinkage_k=args.shrinkage_k,
    ):
        print(path)


if __name__ == "__main__":
    main()
