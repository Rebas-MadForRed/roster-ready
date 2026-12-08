"""真實缺陣案例回測：模型建議和球隊實際調度的比較（#24 的 B 線部分）。

依 docs/architecture.md「真實案例回測」，每個案例呈現三件事，這裡做第 1、3 件：

1. 模型建議與球隊實際調度是否一致（逐守位；純打擊與加權各比一次）。
2. 實際上場球員在評估期間的成績與預估的差距：評估期間與分母待決定（D12），需要缺陣後的
   比賽資料，這裡不做。
3. 在模型內比較實際調度與模型建議的預估進攻點估計差值（只計進攻；守備偏好分另列）。

界線：

- 只用缺陣日前的資料：回測的截止日就是缺陣日（呼叫端負責用截止日的交接檔建 `Inputs`）。
- 模型推薦但沒上場的球員沒有實際結果，不宣稱推薦方案實際更好，也不宣稱因果。
- 同一案例也用來校準權重（D8）時，結果標為「開發性案例演示」，不作為獨立驗證。
- 假設案例（`kind = hypothetical`）不計入回測。
- 實際上場者不在名單或沒有進攻預估時，不補造預估：模型內的進攻差值留空並說明原因。
- 實際調度若有模型判定不能排的配對（沒有資格、不可用、未達門檻），照實列出，不修改實際陣容。
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import math
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

import pandas as pd

from roster_ready import coach, eligibility, handoff, scenario
from roster_ready import solver as sv
from roster_ready.eligibility import FIELD_POSITIONS, POSITIONS

PURPOSES: tuple[str, ...] = ("backtest", "calibration", "both")  # 回測、校準權重、兩者都用
KINDS: tuple[str, ...] = ("real", "hypothetical")
CASE_COLUMNS: tuple[str, ...] = (
    "case_id",
    "team_id",
    "absence_date",
    "absent",
    "kind",
    "purpose",
    "source",
    "note",
    *POSITIONS,
)
DEV_DEMO = "開發性案例演示"

REASON_TEXT = {
    sv.ELIGIBILITY: "沒有這個守位的紀錄資格",
    sv.AVAILABILITY: "名單上不可用或缺陣",
    sv.FIXED: "和固定先發衝突",
    sv.MIN_STARTS: "未達教練先發場次門檻",
}


@dataclass(frozen=True)
class Case:
    """一個缺陣案例：缺陣日（同時是資料截止日，不含當日）、缺陣球員、球隊實際排出的九席。"""

    case_id: str
    team_id: str
    absence_date: str
    absent: tuple[str, ...]
    actual: Mapping[str, str]  # 守位 → player_id，C 到 DH
    kind: str = "real"
    purpose: str = "backtest"
    source: str = ""
    note: str = ""

    def __post_init__(self) -> None:
        try:
            dt.date.fromisoformat(self.absence_date)
        except (TypeError, ValueError) as e:
            raise ValueError(
                f"{self.case_id}：absence_date 必須是 YYYY-MM-DD，收到 {self.absence_date!r}"
            ) from e
        if self.kind not in KINDS:
            raise ValueError(f"{self.case_id}：kind 只能是 {KINDS}，收到 {self.kind!r}")
        if self.purpose not in PURPOSES:
            raise ValueError(f"{self.case_id}：purpose 只能是 {PURPOSES}，收到 {self.purpose!r}")
        if not self.absent:
            raise ValueError(f"{self.case_id}：沒有缺陣球員")
        missing = [p for p in POSITIONS if not self.actual.get(p)]
        if missing or set(self.actual) - set(POSITIONS):
            raise ValueError(f"{self.case_id}：實際調度要剛好填滿 C 到 DH，缺 {missing}")
        players = list(self.actual.values())
        dup = sorted({p for p in players if players.count(p) > 1})
        if dup:
            raise ValueError(f"{self.case_id}：實際調度同一人排了兩個守位 {dup}")
        played = sorted(set(self.absent) & set(players))
        if played:
            raise ValueError(f"{self.case_id}：缺陣球員出現在實際調度 {played}")

    @property
    def dev_demo(self) -> bool:
        """也用來校準權重：結果只能當開發性案例演示。"""
        return self.purpose in ("calibration", "both")


@dataclass(frozen=True)
class PairCheck:
    """實際調度的一個守位：模型認不認得這位球員、這個配對能不能排。"""

    position: str
    player_id: str
    known: bool  # 在名單上且有進攻預估
    reasons: tuple[str, ...]  # 模型判定不能排的原因（solver 的排除原因）；空的表示可以排

    @property
    def allowed(self) -> bool:
        return self.known and not self.reasons


@dataclass(frozen=True)
class Side:
    """一種求解方式（純打擊或加權）的建議和實際調度的比較。"""

    kind: str  # "pure" 或 "weighted"
    lineup: sv.Lineup
    same: tuple[str, ...]  # 建議和實際排同一人的守位
    batting_gap: float | None  # 建議 − 實際，每場進攻（只計進攻）；實際有未知球員時為 None
    preference_gap: float | None  # 建議 − 實際，守備偏好分（加權才有；純打擊為 None）

    @property
    def matches(self) -> bool:
        return len(self.same) == len(POSITIONS)


@dataclass(frozen=True)
class Comparison:
    case: Case
    report: scenario.Report
    pairs: tuple[PairCheck, ...]
    actual_batting: float | None
    actual_preference: float | None
    sides: tuple[Side, ...] = field(default=())  # 缺陣後無解時為空

    @property
    def feasible(self) -> bool:
        return bool(self.sides)

    @property
    def all_known(self) -> bool:
        return all(p.known for p in self.pairs)

    @property
    def violations(self) -> tuple[PairCheck, ...]:
        return tuple(p for p in self.pairs if p.known and p.reasons)

    def side(self, kind: str) -> Side:
        return next(s for s in self.sides if s.kind == kind)


def compare(report: scenario.Report, case: Case) -> Comparison:
    """比較 `report`（缺陣後）的建議和案例的實際調度。`report` 的缺陣名單要和案例相同。"""
    if case.kind != "real":
        raise ValueError(f"{case.case_id} 是假設案例，不計入回測")
    if set(report.scenario.absent) != set(case.absent):
        raise ValueError(
            f"{case.case_id}：情境的缺陣名單 {sorted(report.scenario.absent)} "
            f"和案例 {sorted(case.absent)} 不同"
        )
    inputs = report.inputs
    roster = set(inputs.roster)
    excl = report.outage.feasibility.exclusions
    pairs = []
    for pos in POSITIONS:
        pid = case.actual[pos]
        known = pid in roster and pid in inputs.value_per_pa.index
        rows = excl[(excl["position"] == pos) & (excl["player_id"] == pid)]
        reasons = tuple(sorted(set(rows["reason"].astype(str)), key=sv.REASONS.index))
        pairs.append(PairCheck(pos, pid, known, reasons if known else ()))

    actual_batting = actual_preference = None
    if all(p.known for p in pairs):
        # 用求解器同一套分數表：權重 0 的守位不讀守備分數，缺資料以 0 代理，和建議完全同一基準。
        scores = sv.build_scores(
            inputs.roster,
            inputs.value_per_pa,
            inputs.a,
            weights=report.scenario.weights,
            defense=inputs.defense,
        )
        actual_batting = math.fsum(scores.batting.at[p, case.actual[p]] for p in POSITIONS)
        actual_preference = math.fsum(
            scores.defense_preference.at[p, case.actual[p]] for p in POSITIONS
        )

    sides = []
    if report.outage.feasible:
        for kind, result in (("pure", report.outage.pure), ("weighted", report.outage.weighted)):
            best = result.best
            same = tuple(p for p in POSITIONS if best.assignment[p] == case.actual[p])
            batting_gap = None if actual_batting is None else best.batting - actual_batting
            pref_gap = None
            if kind == "weighted" and actual_preference is not None:
                pref_gap = best.defense_preference - actual_preference
            sides.append(Side(kind, best, same, batting_gap, pref_gap))
    return Comparison(case, report, tuple(pairs), actual_batting, actual_preference, tuple(sides))


# --- 案例檔 ---


def load_cases(path: Path) -> list[Case]:
    """讀案例 CSV（`CASE_COLUMNS`；多位缺陣球員以 `;` 分隔）。格式是暫定，見 PR 說明。"""
    table = pd.read_csv(path, dtype=str, keep_default_na=False)
    lacking = [c for c in CASE_COLUMNS if c not in table.columns]
    if lacking:
        raise ValueError(f"{path.name} 缺少欄位 {lacking}")
    table = table.apply(lambda c: c.str.strip())
    dup = sorted(set(table.loc[table["case_id"].duplicated(), "case_id"]))
    if dup:
        raise ValueError(f"{path.name} 的 case_id 重複 {dup}")
    cases = []
    for row in table.to_dict("records"):
        cases.append(
            Case(
                case_id=row["case_id"],
                team_id=row["team_id"],
                absence_date=row["absence_date"],
                absent=tuple(p.strip() for p in row["absent"].split(";") if p.strip()),
                actual={pos: row[pos] for pos in POSITIONS},
                kind=row["kind"],
                purpose=row["purpose"],
                source=row["source"],
                note=row["note"],
            )
        )
    return cases


def fake_case() -> Case:
    """假資料示範：假游擊缺陣那天，球隊讓假二壘去守 SS，假內野替補補 2B。"""
    from roster_ready import fake_data

    actual = {
        "C": "FK001",
        "1B": "FK003",
        "2B": "FK015",
        "3B": "FK006",
        "SS": "FK004",
        "LF": "FK008",
        "CF": "FK009",
        "RF": "FK010",
        "DH": "FK013",
    }
    return Case(
        case_id="fake-ss",
        team_id=fake_data.FAKE_TEAM_ID,
        absence_date=fake_data.FAKE_CUTOFF_DATE,
        absent=("FK005",),
        actual=actual,
        source="假資料",
        note="示範用，不是真實案例",
    )


# --- 文字 ---


def _name(pid: str, names: Mapping[str, str]) -> str:
    return names.get(pid, f"{pid}（不在名單）")


def comparison_text(
    cmp: Comparison,
    names: Mapping[str, str],
    defense_missing: frozenset[tuple[str, str]] = frozenset(),
) -> str:
    """一個案例的回測比較（純文字）。`defense_missing` 是守備分數以 0 代理的（球員, 守位）。"""
    case, sc = cmp.case, cmp.report.scenario
    title = f"案例 {case.case_id}（{case.team_id}，缺陣日 {case.absence_date}）"
    if case.dev_demo:
        title += f"：{DEV_DEMO}（這個案例也用來校準權重，不是獨立驗證）"
    lines = [title]
    lines.append(f"缺陣：{'、'.join(_name(p, names) for p in case.absent)}")
    if case.source:
        lines.append(f"實際調度來源：{case.source}")
    lines.append(
        "教練設定：" + "、".join(f"{p} {coach.LEVEL_LABELS[sc.levels[p]]}" for p in FIELD_POSITIONS)
    )
    lines.append("")

    head = "守位  實際｜模型・純打擊｜模型・加權"
    lines.append(head if cmp.feasible else "守位  實際")
    for pair in cmp.pairs:
        row = [_name(pair.player_id, names)]
        if cmp.feasible:
            row += [names[s.lineup.assignment[pair.position]] for s in cmp.sides]
        ids = {pair.player_id, *(s.lineup.assignment[pair.position] for s in cmp.sides)}
        mark = "" if len(ids) == 1 else " *"  # 依 player_id 判斷，同名不同人也標出
        lines.append(f"  {pair.position:<3} {'｜'.join(row)}{mark}")
    weights = sc.weights
    used = {(p.player_id, p.position) for p in cmp.pairs if p.known}
    used |= {(s.lineup.assignment[pos], pos) for s in cmp.sides for pos in POSITIONS}
    # 權重 0 的守位不讀守備分數，代理與否不影響比較，不列。
    proxied = sorted(
        ((pid, pos) for pid, pos in used & defense_missing if weights.get(pos, 0.0) > 0),
        key=lambda x: (POSITIONS.index(x[1]), x[0]),
    )
    if proxied:
        lines.append(
            "上表守備信任分數缺資料、以 0（同守位平均）代理："
            + "、".join(f"{pos} {_name(pid, names)}" for pid, pos in proxied)
        )
    lines.append("")

    # 1. 一致性
    if not cmp.feasible:
        lines.append("模型：缺陣後九席排不滿，沒有建議可比；不估計進攻差值。")
    else:
        for side in cmp.sides:
            label = "純打擊" if side.kind == "pure" else "加權"
            n = len(side.same)
            verdict = "完全一致" if side.matches else f"{n}／{len(POSITIONS)} 個守位一致"
            lines.append(f"一致性（{label}）：{verdict}")

    # 實際調度的配對檢查
    unknown = [p for p in cmp.pairs if not p.known]
    if unknown:
        who = "、".join(f"{p.position} {p.player_id}" for p in unknown)
        lines.append(f"實際上場者不在名單或沒有進攻預估：{who}；不補造預估，模型內差值留空。")
    for p in cmp.violations:
        why = "、".join(REASON_TEXT[r] for r in p.reasons)
        lines.append(f"模型判定不能排：{p.position} {names[p.player_id]}（{why}）")

    # 3. 模型內的預估進攻差值
    if cmp.feasible and cmp.actual_batting is not None:
        lines.append("")
        lines.append("模型內的預估進攻差值（建議 − 實際，每場，只計進攻；固定 Marcel 點估計）：")
        for side in cmp.sides:
            label = "純打擊" if side.kind == "pure" else "加權"
            text = f"- {label}：{side.batting_gap:+.3f}"
            if side.preference_gap is not None:
                text += f"；守備偏好分 {side.preference_gap:+.3f}（教練偏好，不是預估少失分）"
            lines.append(text)

    lines.append("")
    lines.append("限制：")
    lines.append("- 模型推薦但沒上場的球員沒有實際結果；不宣稱建議實際更好，也不宣稱因果。")
    lines.append("- 實際上場者在評估期間的成績比較待定（D12 評估期間與分母），這裡沒有計算。")
    lines.append("- 只用缺陣日前（不含當日）的資料；固定 Marcel 沒有可信區間。")
    return "\n".join(lines)


def _config(loader, path: Path, what: str):
    """讀設定檔；讀不了時回報檔名，不丟 traceback。"""
    try:
        return loader(path)
    except Exception as e:
        raise ValueError(f"讀不了{what} {path}：{type(e).__name__}: {e}") from e


@dataclass(frozen=True)
class RealInputs:
    """真實案例在缺陣日的輸入。`skipped_overrides`：缺陣日當天或之後才決定、沒有套用的人工覆寫。"""

    loaded: handoff.Handoff
    skipped_overrides: tuple[str, ...] = ()


def _overrides_before(
    overrides: pd.DataFrame | None, roster: set[str], cutoff: dt.date, case_id: str
) -> tuple[pd.DataFrame | None, tuple[str, ...]]:
    """只留缺陣日前決定的人工覆寫。名單球員的覆寫沒寫決定日期時無法判斷，報錯。"""
    if overrides is None or overrides.empty:
        return overrides, ()
    relevant = overrides["player_id"].isin(roster)
    dates, bad = [], []
    for row in overrides.itertuples():
        try:
            dates.append(dt.date.fromisoformat(row.decided_on))
        except ValueError:
            dates.append(None)
            if row.player_id in roster:
                bad.append(f"{row.player_id} {row.position}")
    if bad:
        raise ValueError(
            f"{case_id}：人工覆寫 {bad} 沒有 decided_on（YYYY-MM-DD），"
            "回測無法判斷是不是缺陣日前的決定"
        )
    before = pd.Series([d is not None and d < cutoff for d in dates], index=overrides.index)
    skipped = overrides[relevant & ~before]
    notes = tuple(
        f"{r.player_id} {r.position} {r.action}（{r.decided_on}）" for r in skipped.itertuples()
    )
    return overrides[before].reset_index(drop=True), notes


def load_real(
    case: Case,
    root: Path,
    model_version: str,
    defense_version: str,
    a: float,
    rule: eligibility.EligibilityRule,
) -> RealInputs:
    """讀真實案例在缺陣日的交接檔。

    資料截止日就是缺陣日（不含當日），所以模型只用缺陣前的資料。名單日期也固定是缺陣日：
    交接檢查要求名單日期不早於截止日，而晚於缺陣日的名單會帶進之後的異動（時間洩漏）。
    那天的名單裡缺陣球員還在、標為可上場，缺陣由案例決定；名單上其他不可用的人照名單套用。
    人工覆寫檔是共用的，只套用 `decided_on` 早於缺陣日的覆寫，其餘列在報告上。
    """
    if case.kind != "real":
        raise ValueError(f"{case.case_id} 是假設案例，不計入回測")
    source = handoff.Source(
        root,
        case.team_id,
        case.absence_date,
        case.absence_date,
        model_version,
        defense_version,
    )
    loaded = handoff.load(source, a, rule)
    if loaded.inputs.defense_v2_synthetic:
        raise ValueError(f"{case.case_id}：合成守備評價不計入真實案例回測")
    roster = set(loaded.inputs.roster)
    outside = sorted(set(case.absent) - roster)
    if outside:
        raise ValueError(f"{case.case_id}：缺陣球員 {outside} 不在 {source.as_of_date} 的名單上")
    clash = sorted(set(case.absent) & set(loaded.unavailable))
    if clash:
        raise ValueError(
            f"{case.case_id}：缺陣球員 {clash} 已在名單標為不可用，健康基準也不會排他；"
            "名單請標為可上場，缺陣由案例決定"
        )
    kept, skipped = _overrides_before(
        loaded.inputs.overrides,
        roster,
        dt.date.fromisoformat(case.absence_date),
        case.case_id,
    )
    inputs = dataclasses.replace(loaded.inputs, overrides=kept)
    return RealInputs(dataclasses.replace(loaded, inputs=inputs), skipped)


def main(argv: list[str] | None = None) -> int:
    """回測一個案例。

    - `--fake`：假資料示範。
    - `--cases 檔案 --case 案例`：真實案例，讀缺陣日的交接檔（資料截止日＝缺陣日）。
      每個案例的截止日不同，進攻與守備版本也不同，所以一次跑一案。
    """
    import argparse
    import sys

    root = Path(__file__).resolve().parents[2]
    parser = argparse.ArgumentParser(description="缺陣案例回測：模型建議和實際調度的比較（#24）")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--fake", action="store_true", help="用假資料示範案例")
    mode.add_argument(
        "--cases",
        type=Path,
        help="案例檔（例如 real_cases 輸出的 data/processed/outage_cases.csv）",
    )
    parser.add_argument("--case", help="案例檔裡的 case_id")
    parser.add_argument("--root", type=Path, default=root, help="交接檔所在的 repo 根目錄")
    parser.add_argument("--model-version", help="projections 的 model_version（截止日＝缺陣日）")
    parser.add_argument("--defense-version", help="defense_scores 的 defense_version")
    parser.add_argument("--a", type=float, help="每個棒次每場平均打席數（由訓練期資料計算）")
    parser.add_argument(
        "--setting", default="example_balanced", help="config/coach_settings/ 的 id"
    )
    parser.add_argument("--settings-dir", type=Path, default=root / "config/coach_settings")
    parser.add_argument("--levels", type=Path, default=root / "config/coach_levels.toml")
    parser.add_argument("--eligibility", type=Path, default=root / "config/eligibility.toml")
    args = parser.parse_args(argv)

    real_options = ("case", "model_version", "defense_version", "a")
    if args.cases is not None:
        lacking = [f"--{n.replace('_', '-')}" for n in real_options if getattr(args, n) is None]
        if lacking:
            parser.error(f"真實案例需要 {' '.join(lacking)}")
    else:
        given = [f"--{n.replace('_', '-')}" for n in real_options if getattr(args, n) is not None]
        if given:
            parser.error(f"{' '.join(given)} 只用在 --cases（真實案例）")

    try:
        scale = _config(coach.load_level_scale, args.levels, "等級換算表")
        settings = _config(coach.load_all_settings, args.settings_dir, "教練設定")
        if args.setting not in settings:
            raise ValueError(f"找不到教練設定 {args.setting!r}，可用：{sorted(settings)}")
        chosen = settings[args.setting]
        if args.fake:
            inputs = scenario.fake_inputs(root)
            case = fake_case()
            unavailable: tuple[str, ...] = ()
            fixed: dict[str, str] = {}
            missing: frozenset[tuple[str, str]] = frozenset()
            skipped: tuple[str, ...] = ()
        else:
            cases = {c.case_id: c for c in _config(load_cases, args.cases, "案例檔")}
            if args.case not in cases:
                raise ValueError(f"{args.cases} 裡沒有案例 {args.case!r}，有：{sorted(cases)}")
            case = cases[args.case]
            rule = _config(eligibility.load_rule, args.eligibility, "資格規則")
            real = load_real(
                case, args.root, args.model_version, args.defense_version, args.a, rule
            )
            loaded, skipped = real.loaded, real.skipped_overrides
            inputs, unavailable, fixed = loaded.inputs, loaded.unavailable, loaded.fixed
            missing = loaded.defense_missing
        sc = scenario.Scenario(
            dict(chosen.level),
            scale,
            dict(chosen.min_starts),
            unavailable=unavailable,
            fixed=fixed,
            absent=case.absent,
        )
        cmp = compare(scenario.run(inputs, sc), case)
    except ValueError as e:  # HandoffError 也是 ValueError
        print(f"錯誤：{e}", file=sys.stderr)
        return 2
    label = f"{chosen.setting_id}{'（範例，不是建議值）' if chosen.is_example else ''}"
    if scale.is_example:
        label += "；等級換算表為範例"
    print(f"資料：{inputs.label}")
    print(f"教練設定檔：{label}")
    if skipped:
        print(f"未套用的人工覆寫（缺陣日當天或之後才決定）：{'、'.join(skipped)}")
    print(comparison_text(cmp, inputs.names, missing))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
