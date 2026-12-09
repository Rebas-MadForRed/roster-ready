"""Build a CPBL defensive index from dated position-level UZR and fielding experience."""

import argparse
import hashlib
import json
from datetime import UTC, date, datetime
from io import BytesIO
from pathlib import Path

import numpy as np
import pandas as pd

from roster_ready.cpbl import defense_catalog, defense_trust
from roster_ready.eligibility import FIELD_POSITIONS

KEY = ["player_id", "position"]
RATING_COLUMNS = ["cutoff_date", *KEY, "uzr", "defensive_outs"]
DETAIL_COLUMNS = [
    "quality_status",
    "uzr_per_120",
    "defensive_outs",
    "quality_z",
    "quality_reliability",
    "experience_z",
    "quality_contribution",
    "experience_contribution",
]
ALGORITHM = "uzr-experience-v2"
EXPERIENCE_WEIGHT = 0.20
QUALITY_WEIGHT = 0.80
DEFAULT_SHRINK_INNINGS = 500.0
CLIP = 2.0
MEASURED = "measured"
MISSING_PLAYER = "player_unmeasured"
MISSING_POSITION = "position_unmeasured"
QUALITY_NOTES = {
    MISSING_PLAYER: "缺球員評價，品質部分採同守位平均",
    MISSING_POSITION: "缺聯盟基準，守備指數採 0",
}


def read_snapshot(contents, cutoff):
    """Select the latest complete league snapshot available before the case."""
    table = pd.read_csv(
        BytesIO(contents),
        dtype={column: "string" for column in RATING_COLUMNS},
        keep_default_na=False,
    )
    if missing := set(RATING_COLUMNS) - set(table.columns):
        raise ValueError(f"Ratings CSV is missing columns: {', '.join(sorted(missing))}")
    dates = table["cutoff_date"]
    if not dates.str.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", na=False).all():
        raise ValueError("Ratings cutoff_date must use YYYY-MM-DD")
    pd.to_datetime(dates, format="%Y-%m-%d", errors="raise")
    available = dates[dates.le(cutoff)]
    if available.empty:
        raise ValueError(f"No rating snapshot is available by {cutoff}")
    selected = str(available.max())
    ratings = table.loc[dates.eq(selected), RATING_COLUMNS].copy()
    players = ratings["player_id"]
    if players.isna().any() or players.str.strip().ne(players).any() or players.eq("").any():
        raise ValueError(
            "Rating player_id must contain a nonempty Rebas ID without spaces at the ends"
        )
    if not ratings["position"].isin(FIELD_POSITIONS).all():
        raise ValueError("Ratings must specify an individual fielding position from C to RF")
    if ratings.duplicated(KEY).any():
        raise ValueError("Ratings contain duplicate player-position records in one snapshot")

    ratings["uzr"] = pd.to_numeric(ratings["uzr"], errors="coerce").astype(float)
    outs = pd.to_numeric(ratings["defensive_outs"], errors="coerce")
    if (
        not np.isfinite(ratings["uzr"]).all()
        or outs.isna().any()
        or not np.isfinite(outs).all()
        or not outs.between(1, np.iinfo(np.int32).max).all()
        or outs.mod(1).ne(0).any()
    ):
        raise ValueError("UZR must be finite and defensive_outs must be a positive integer")
    ratings["defensive_outs"] = outs.astype("int64")
    ratings["uzr_per_120"] = ratings["uzr"] / ratings["defensive_outs"] * 3240
    if not np.isfinite(ratings["uzr_per_120"]).all():
        raise ValueError("UZR per 120 games is out of range")
    return ratings, selected


def standardize_quality(ratings, shrink_innings):
    scored = []
    references = {}
    for position, group in ratings.groupby("position", sort=True):
        group = group.copy()
        rates = group["uzr_per_120"]
        outs = group["defensive_outs"]
        mean = float(np.average(rates, weights=outs))
        sd = (
            float(np.sqrt(np.average((rates - mean) ** 2, weights=outs)))
            if rates.nunique() > 1
            else 0.0
        )
        if not np.isfinite([mean, sd]).all():
            raise ValueError(f"Quality ratings at {position} are out of range")
        references[position] = {"players": len(group), "mean_uzr_per_120": mean, "sd": sd}
        if len(group) < 2 or not sd:
            continue
        group["quality_z"] = ((rates - mean) / sd).clip(-CLIP, CLIP)
        innings = outs / 3
        group["quality_reliability"] = innings / (innings + shrink_innings)
        scored.append(
            group[[*KEY, "uzr_per_120", "defensive_outs", "quality_z", "quality_reliability"]]
        )
    if not scored:
        raise ValueError("Ratings need at least one league position with two distinct rates")
    return pd.concat(scored, ignore_index=True), references


def score_defense(fielding, ratings, cutoff, *, shrink_innings):
    if not np.isfinite(shrink_innings) or shrink_innings < 0:
        raise ValueError("Shrinkage innings must be finite and nonnegative")
    experience, _ = defense_trust.score_trust(fielding, cutoff, clip=CLIP)
    experience = experience[[*KEY, "sample_pa", "score"]].rename(columns={"score": "experience_z"})
    quality, references = standardize_quality(ratings, shrink_innings)
    combined = experience.merge(quality, on=KEY, how="outer", validate="one_to_one")
    comparable = combined["position"].isin(quality["position"])
    measured = combined["quality_z"].notna()
    combined["quality_status"] = np.select(
        [measured, comparable], [MEASURED, MISSING_PLAYER], default=MISSING_POSITION
    )
    combined["sample_pa"] = combined["sample_pa"].fillna(0).astype("int64")
    combined["experience_z"] = combined["experience_z"].fillna(0.0)
    combined["quality_reliability"] = combined["quality_reliability"].fillna(0.0)
    combined["quality_contribution"] = (
        QUALITY_WEIGHT * combined["quality_z"].fillna(0.0) * combined["quality_reliability"]
    )
    combined["experience_contribution"] = EXPERIENCE_WEIGHT * combined["experience_z"].where(
        comparable, 0.0
    )
    combined["score"] = combined["quality_contribution"] + combined["experience_contribution"]
    combined["shrunk"] = measured & combined["quality_reliability"].lt(1.0)
    return combined.sort_values(KEY, ignore_index=True), references


def export(
    root,
    cutoff,
    model_version,
    quality_csv,
    *,
    rating_source,
    synthetic,
    purpose,
    shrink_innings=DEFAULT_SHRINK_INNINGS,
):
    if purpose not in ("demo", "backtest"):
        raise ValueError("Purpose must be demo or backtest")
    if synthetic and purpose == "backtest":
        raise ValueError("Synthetic ratings are for demo runs")
    if not rating_source.strip():
        raise ValueError("Name the provider and rating edition with --rating-source")
    if date.fromisoformat(cutoff).isoformat() != cutoff:
        raise ValueError("Cutoff must use YYYY-MM-DD")
    fielding, season, fielding_path, fielding_hash, projection_hash = defense_trust.read_source(
        root, cutoff, model_version
    )
    contents = quality_csv.read_bytes()
    ratings, snapshot = read_snapshot(contents, cutoff)
    scores, references = score_defense(
        fielding,
        ratings,
        cutoff,
        shrink_innings=shrink_innings,
    )
    players_path = root / "data/processed/players.parquet"
    with players_path.open("rb") as file:
        players_hash = hashlib.file_digest(file, "sha256").hexdigest()
        file.seek(0)
        known = set(pd.read_parquet(file, columns=["player_id"])["player_id"])
    scores = scores.loc[scores["player_id"].isin(known)].copy()
    if not scores["quality_status"].eq(MEASURED).any():
        raise ValueError("No comparable measured ratings match the handoff player IDs")
    settings = {
        "algorithm": ALGORITHM,
        "experience_weight": EXPERIENCE_WEIGHT,
        "quality_weight": QUALITY_WEIGHT,
        "shrink_innings": shrink_innings,
        "clip": CLIP,
        "ratings_cutoff": snapshot,
        "ratings_source": rating_source,
        "ratings_sha256": hashlib.sha256(contents).hexdigest(),
        "synthetic": synthetic,
    }
    source = Path(__file__).resolve()
    code_hash = hashlib.sha256(source.read_text(encoding="utf-8").encode()).hexdigest()
    trust_source = Path(defense_trust.__file__)
    trust_hash = hashlib.sha256(trust_source.read_text(encoding="utf-8").encode()).hexdigest()
    fingerprint = hashlib.sha256(
        json.dumps(
            [
                cutoff,
                season,
                model_version,
                fielding_hash,
                projection_hash,
                players_hash,
                code_hash,
                trust_hash,
                settings,
            ],
            sort_keys=True,
        ).encode()
    ).hexdigest()[:12]
    version = f"trust-{season}-v2-{purpose}-{cutoff}-{fingerprint}"
    scores["defense_version"] = version
    scores["tier"] = "trust"
    commit, dirty = defense_trust.git_provenance(source)
    metadata = {
        "defense_version": version,
        "tier": "trust",
        "purpose": purpose,
        "cutoff_date": cutoff,
        "target_season": season,
        "model_version": model_version,
        "fielding_source": {"path": fielding_path, "sha256": fielding_hash},
        "projection_sha256": projection_hash,
        "method": settings,
        "standardization": {"unit": "defense preference index", "quality_reference": references},
        "coverage": {
            "exported_status_counts": scores["quality_status"].value_counts().to_dict(),
            "rating_player_ids_outside_handoff": sorted(set(ratings["player_id"]) - known),
        },
        "git_commit": commit,
        "git_dirty": dirty,
        "source_sha256": code_hash,
        "experience_source_sha256": trust_hash,
        "created_at": datetime.now(UTC).isoformat(),
    }
    return defense_trust.write_export(
        scores,
        metadata,
        root / "artifacts/defense" / f"{version}.parquet",
        columns=[*defense_trust.COLUMNS, *DETAIL_COLUMNS],
    )


def rating_method(metadata, columns, version):
    method = metadata.get("method")
    details = set(DETAIL_COLUMNS)
    if not isinstance(method, dict) or method.get("algorithm") != ALGORITHM:
        if "-v2-" in version or details.intersection(columns):
            raise ValueError(f"Defense v2 metadata requires method.algorithm = {ALGORITHM}")
        return None
    if missing := details.difference(columns):
        raise ValueError(f"Defense v2 scores are missing columns: {sorted(missing)}")
    experience = method.get("experience_weight")
    quality = method.get("quality_weight")
    if (
        type(experience) not in (int, float)
        or type(quality) not in (int, float)
        or experience != EXPERIENCE_WEIGHT
        or quality != QUALITY_WEIGHT
    ):
        raise ValueError("Defense v2 requires fixed 80% quality and 20% experience weights")
    source = method.get("ratings_source")
    if (
        type(method.get("synthetic")) is not bool
        or not isinstance(source, str)
        or not source.strip()
    ):
        raise ValueError("Defense v2 metadata requires the rating source and synthetic flag")
    shrink = method.get("shrink_innings")
    clip = method.get("clip")
    if type(shrink) not in (float, int) or not np.isfinite(shrink) or shrink < 0 or clip != CLIP:
        raise ValueError("Defense v2 metadata contains an invalid shrinkage or clip setting")
    try:
        snapshot = date.fromisoformat(method["ratings_cutoff"])
    except (KeyError, TypeError, ValueError) as error:
        raise ValueError("Defense v2 metadata requires a valid ratings cutoff") from error
    if (
        snapshot.isoformat() != method["ratings_cutoff"]
        or method["ratings_cutoff"] > metadata["cutoff_date"]
    ):
        raise ValueError("Defense v2 ratings cutoff must be on or before the case cutoff")
    return method


def describe(method):
    experience = method["experience_weight"]
    quality = method["quality_weight"]
    source = "合成守備評價（示範）" if method["synthetic"] else method["ratings_source"]
    return (
        f"守備 v2：評價 {quality:.0%}、經驗 {experience:.0%}，"
        f"來源 {source}（截止 {method['ratings_cutoff']}）"
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--cutoff", required=True)
    parser.add_argument("--model-version", required=True)
    quality = parser.add_mutually_exclusive_group(required=True)
    quality.add_argument("--quality-csv", type=Path)
    quality.add_argument("--quality-catalog", type=Path)
    parser.add_argument("--rating-source")
    parser.add_argument("--rating-season", type=int)
    parser.add_argument("--rating-kind", choices=("combined", "uzr"))
    parser.add_argument("--synthetic", action="store_true")
    parser.add_argument("--purpose", choices=("demo", "backtest"), required=True)
    parser.add_argument("--shrink-innings", type=float, default=DEFAULT_SHRINK_INNINGS)
    args = parser.parse_args()
    try:
        if args.quality_catalog:
            if args.rating_season is None or args.rating_source is not None:
                raise ValueError(
                    "--quality-catalog requires --rating-season and supplies its own source"
                )
            quality_csv, rating_source = defense_catalog.resolve_snapshot(
                args.quality_catalog,
                args.cutoff,
                args.rating_season,
                args.rating_kind or "combined",
            )
        else:
            if (
                not args.rating_source
                or args.rating_season is not None
                or args.rating_kind is not None
            ):
                raise ValueError(
                    "--quality-csv requires --rating-source and only accepts catalog options with --quality-catalog"
                )
            quality_csv, rating_source = args.quality_csv, args.rating_source
        paths = export(
            args.root,
            args.cutoff,
            args.model_version,
            quality_csv,
            rating_source=rating_source,
            args.quality_csv,
            rating_source=args.rating_source,
            synthetic=args.synthetic,
            purpose=args.purpose,
            shrink_innings=args.shrink_innings,
        )
    except (OSError, ValueError) as error:
        parser.exit(2, f"{error}\n")
    for path in paths:
        print(path)


if __name__ == "__main__":
    main()
