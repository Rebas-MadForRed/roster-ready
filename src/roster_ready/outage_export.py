"""Serialize the outage report and the assumptions behind its lineups."""

import json
from dataclasses import asdict

from roster_ready.eligibility import validate_overrides
from roster_ready.scenario import Report
from roster_ready.solver import SolveResult

# Rebas Open Data 公開使用須標示來源並註明授權（docs/sources.md）。
REBAS_SOURCE = {
    "source": {
        "name": "Rebas Open Data",
        "url": "https://github.com/rebas-tw/rebas.tw-open-data",
    },
    "license": {
        "name": "ODC-By 1.0",
        "url": "https://opendatacommons.org/licenses/by/1-0/",
    },
    "attribution": "資料來源：Rebas Open Data，採 ODC-By 1.0 授權。",
    "note": None,
}
SYNTHETIC_SOURCE = {
    "source": None,
    "license": None,
    "attribution": None,
    "note": "合成示範資料，不是 Rebas Open Data，不附資料授權聲明。",
}

# 缺陣情境是假設還是實際發生過（#11：假設的雙人案例要在 demo 與匯出資料標明）。
CASE_KINDS = {"hypothetical": "假設情境", "real": "真實缺陣案例"}


def _result(result: SolveResult) -> dict:
    if result.infeasibility is not None:
        return {
            "feasible": False,
            "shortages": [asdict(shortage) for shortage in result.infeasibility.shortages],
            "coach_excluded": result.infeasibility.coach_excluded.to_dict("records"),
        }
    return {
        "feasible": True,
        "lineup": result.best.table(result.scores).drop(columns="score").to_dict("records"),
        "batting_runs_per_game": result.best.batting,
        "defense_preference": result.best.defense_preference,
    }


def export_json(report: Report, case_kind: str = "hypothetical") -> str:
    inputs, scenario = report.inputs, report.scenario
    if case_kind not in CASE_KINDS:
        raise ValueError(f"case_kind 必須是 {'、'.join(CASE_KINDS)} 之一，收到 {case_kind!r}")
    if inputs.is_fake and case_kind == "real":
        raise ValueError("假資料的缺陣只能是假設情境")
    overrides = inputs.overrides
    payload = {
        "schema_version": 1,
        "data": {
            "label": inputs.label,
            "synthetic": inputs.is_fake or inputs.defense_v2_synthetic,
            **(SYNTHETIC_SOURCE if inputs.is_fake else REBAS_SOURCE),
            "cutoff_date": report.eligibility.cutoff_date,
            "roster": report.names,
        },
        "assumptions": {
            "plate_appearances_per_lineup_slot_per_game": inputs.a,
            "coach_levels": dict(scenario.levels),
            "level_weights": dict(scenario.scale.weights),
            "position_weights": scenario.weights,
            "min_starts": dict(scenario.min_starts),
            "eligibility_rule": asdict(inputs.rule),
            "eligibility_overrides": (
                []
                if overrides is None
                else validate_overrides(overrides)
                .loc[lambda rows: rows["player_id"].isin(inputs.roster)]
                .to_dict("records")
            ),
            "assumed_positions": dict(inputs.assumed_positions),
            "unavailable": scenario.unavailable,
            "fixed": dict(scenario.fixed),
            "absent": scenario.absent,
            "case_kind": case_kind,
            "batting_unit": "runs per game relative to league average",
            "defense_preference_unit": "coach preference points",
        },
        "healthy": {
            "pure": _result(report.healthy.pure),
            "weighted": _result(report.healthy.weighted),
        },
        "outage": {
            "pure": _result(report.outage.pure),
            "weighted": _result(report.outage.weighted),
        },
        "cost": {"pure": report.cost(False), "weighted": report.cost(True)},
        "moves": {
            "pure": [asdict(move) for move in report.moves(False)],
            "weighted": [asdict(move) for move in report.moves(True)],
        },
        "depth": report.depth().to_dict("records"),
    }
    if method := inputs.defense_v2_method:
        synthetic = method["synthetic"]
        payload["data"]["defense_rating"] = {
            "rating_source": method["ratings_source"],
            "ratings_cutoff": method["ratings_cutoff"],
            "synthetic": synthetic,
            "license": None,
            "note": (
                ("合成示範評價。" if synthetic else "評價資料的授權須依來源另行確認。")
                + (" 頂層授權只涵蓋 Rebas Open Data。" if not inputs.is_fake else "")
            ),
        }
        payload["assumptions"]["defense_v2_method"] = {
            key: method[key]
            for key in (
                "algorithm",
                "experience_weight",
                "quality_weight",
                "shrink_innings",
                "clip",
            )
        }
    return json.dumps(payload, ensure_ascii=False, allow_nan=False, indent=2) + "\n"
