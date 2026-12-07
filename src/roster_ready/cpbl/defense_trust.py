"""Export standardized CPBL position experience as first-tier defensive trust."""

import argparse
import hashlib
import json
import re
import subprocess
from datetime import UTC, date, datetime
from pathlib import Path

import numpy as np
import pandas as pd

from roster_ready.eligibility import validate_fielding

METRICS = {"defensive-pa": "pa_fielded", "starts": "starts"}
COLUMNS = ["defense_version", "player_id", "position", "tier", "score", "sample_pa", "shrunk"]


def score_trust(fielding, cutoff, *, metric="defensive-pa", clip=2.0):
    """Use equal-weighted observed player-position totals for each position's reference group."""
    day = date.fromisoformat(cutoff)
    if not np.isfinite(clip) or clip <= 0:
        raise ValueError("The score cap must be finite and positive")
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
    counts = fielding.groupby(["player_id", "position"], as_index=False)[
        ["pa_fielded", "starts"]
    ].sum()
    observed = counts.loc[counts["pa_fielded"].gt(0)].copy()
    if observed.empty:
        raise ValueError("No observed player-position pairs with defensive plate appearances")
    observed["log_experience"] = np.log1p(observed[METRICS[metric]])
    summary = {}
    for pos, group in observed.groupby("position", sort=True):
        values = group["log_experience"]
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
        )
    observed["tier"] = "trust"
    observed["shrunk"] = False
    return observed.rename(columns={"pa_fielded": "sample_pa"}), summary


def export(root, cutoff, model_version, *, purpose, metric="defensive-pa", clip=2.0):
    if purpose not in ("demo", "backtest"):
        raise ValueError("Purpose must be demo or backtest")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", model_version):
        raise ValueError("Model version must be a filename stem")
    if date.fromisoformat(cutoff).isoformat() != cutoff:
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
    with fielding.open("rb") as file:
        digest = hashlib.file_digest(file, "sha256").hexdigest()
        file.seek(0)
        table = pd.read_parquet(file)
    scores, groups = score_trust(table, cutoff, metric=metric, clip=clip)
    with projection.open("rb") as file:
        projection_sha = hashlib.file_digest(file, "sha256").hexdigest()
    settings = dict(
        formula="log1p",
        metric=METRICS[metric],
        shrinkage=None,
        seasons=[int(year) for year in sorted(table["season"].unique())],
        population="all observed CPBL players at the same position, aggregated across teams",
        clip=[-clip, clip],
        ddof=0,
    )
    fingerprint = hashlib.sha256(
        json.dumps(
            [cutoff, model_version, digest, projection_sha, settings], sort_keys=True
        ).encode()
    ).hexdigest()[:12]
    version = f"trust-{purpose}-{cutoff}-{fingerprint}"
    scores["defense_version"] = version
    target = root / "artifacts/defense" / f"{version}.parquet"
    target_meta = target.with_suffix(".meta.json")
    if target.exists() or target_meta.exists():
        raise FileExistsError(f"Defense version already exists: {version}")
    commit = subprocess.check_output(
        ["git", "rev-parse", "HEAD"], cwd=Path(__file__).resolve().parents[3], text=True
    ).strip()
    metadata = dict(
        defense_version=version,
        tier="trust",
        purpose=purpose,
        cutoff_date=cutoff,
        model_version=model_version,
        fielding_source=dict(path=fielding.relative_to(root).as_posix(), sha256=digest),
        projection_sha256=projection_sha,
        method=settings,
        standardization=dict(
            unit="position-standardized log experience before clipping",
            clip=settings["clip"],
            groups=groups,
        ),
        git_commit=commit,
        created_at=datetime.now(UTC).isoformat(),
        attribution="Rebas Open Data (ODC-By 1.0)",
    )
    target.parent.mkdir(parents=True, exist_ok=True)
    scores[COLUMNS].to_parquet(target, index=False)
    target_meta.write_text(json.dumps(metadata, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    return target, target_meta


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("."))
    parser.add_argument("--cutoff", required=True, help="Exclusive cutoff, YYYY-MM-DD")
    parser.add_argument("--model-version", required=True)
    parser.add_argument("--purpose", required=True, choices=("demo", "backtest"))
    parser.add_argument("--metric", choices=METRICS, default="defensive-pa")
    parser.add_argument("--clip", type=float, default=2.0)
    args = parser.parse_args()
    for path in export(
        args.root,
        args.cutoff,
        args.model_version,
        purpose=args.purpose,
        metric=args.metric,
        clip=args.clip,
    ):
        print(path)


if __name__ == "__main__":
    main()
