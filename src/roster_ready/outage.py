"""命令列的缺陣壓力測試（#11）。

指定球隊、名單日期與缺陣球員，印出：

- 健康基準、缺陣後純打擊、缺陣後加權三套陣容；
- 移防鏈（純打擊、加權各一）；
- 相對健康基準的每場進攻差距（只計進攻；守備偏好分另列，不寫成失分）；
- 缺陣後各守位還能排的人數，只剩一人標「單點依賴」；
- 九席排不滿時列出缺位與只因門檻被排除的人，不估計進攻代價。

範例：

    uv run python -m roster_ready.outage --fake --absent FK005
    uv run python -m roster_ready.outage --team <team_id> --as-of 2026-06-01 \\
        --cutoff 2026-06-01 --model-version <v> --defense-version <v> --a <a> --absent <player_id>

真實資料的檔案位置與檢查見 `handoff.py`。進攻是固定 Marcel 點估計，沒有可信區間。
"""

from __future__ import annotations

import argparse
import dataclasses
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path

from roster_ready import coach, eligibility, handoff, scenario
from roster_ready import solver as sv
from roster_ready.eligibility import FIELD_POSITIONS, POSITIONS

ROOT = Path(__file__).resolve().parents[2]


def resolve_players(tokens: Sequence[str], names: Mapping[str, str]) -> tuple[str, ...]:
    """把 player_id 或完全相同的姓名換成 player_id；找不到或同名多人時報錯。"""
    out = []
    for token in tokens:
        if token in names:
            out.append(token)
            continue
        hits = [pid for pid, name in names.items() if name == token]
        if len(hits) != 1:
            why = "找不到" if not hits else f"同名多人 {hits}，請改用 player_id"
            raise ValueError(f"缺陣球員 {token!r} {why}")
        out.append(hits[0])
    return tuple(dict.fromkeys(out))


def _who(pid: str, names: Mapping[str, str]) -> str:
    return f"{names[pid]}（{pid}）"


def _move(m: scenario.Move, names: Mapping[str, str]) -> str:
    who = names[m.player_id]
    if m.absent:
        return f"{who} 缺陣（原守 {m.before}）"
    if not m.before:
        return f"{who} 進入先發，守 {m.after}"
    if not m.after:
        return f"{who} 退出先發（原守 {m.before}）"
    return f"{who}：{m.before} → {m.after}"


def _batting(loss: float) -> str:
    if abs(loss) <= sv.TOLERANCE:
        return "和健康時相同"
    return f"{'少' if loss > 0 else '多'}打 {abs(loss):.3f} 分"


def _infeasible(result: sv.SolveResult, names: Mapping[str, str], title: str) -> list[str]:
    lines = [f"{title}：九席排不滿，沒有推薦陣容，不估計進攻代價。"]
    for s in result.infeasibility.shortages:
        if s.kind == sv.NO_CANDIDATE:
            lines.append(f"- {s.positions[0]}：沒有任何可行人選")
        else:
            who = "、".join(names[p] for p in s.candidates) or "（無）"
            lines.append(f"- {'、'.join(s.positions)}：可行人選只有 {who}，還缺 {s.missing} 人")
    coach_only = result.infeasibility.coach_excluded
    if not coach_only.empty:
        lines.append("只因先發場次門檻被排除：")
        lines += [f"- {r.position}：{names[r.player_id]}" for r in coach_only.itertuples()]
    return lines


def report_text(
    report: scenario.Report,
    setting_label: str,
    notes: Sequence[str] = (),
    defense_missing: frozenset[tuple[str, str]] = frozenset(),
) -> str:
    """缺陣壓力測試的純文字報告。`defense_missing` 是守備分數以 0 代理的（球員, 守位）。"""
    names = report.names
    sc = report.scenario
    inputs = report.inputs
    lines = ["陣容有備：缺陣壓力測試", f"資料：{inputs.label}"]
    lines.append(f"進攻：固定 Marcel 點估計，沒有可信區間；a = {inputs.a:g}（每個棒次每場打席數）")
    healthy_pos = (
        {pid: pos for pos, pid in report.healthy.weighted.best.assignment.items()}
        if report.healthy.feasible
        else {}
    )
    absent = "；".join(
        _who(p, names) + (f"，健康時守 {healthy_pos[p]}" if p in healthy_pos else "，健康時不先發")
        for p in sc.absent
    )
    lines.append(f"缺陣：{absent}")
    if sc.unavailable:
        lines.append(f"名單上當天不可用：{'、'.join(_who(p, names) for p in sc.unavailable)}")
    if sc.fixed:
        lines.append(
            "固定先發："
            + "、".join(
                f"{pos} {names[pid]}" + ("（缺陣，未套用）" if pid in sc.absent else "")
                for pos, pid in sc.fixed.items()
            )
        )
    lines.append(
        f"教練設定：{setting_label}｜"
        + "、".join(f"{p} {coach.LEVEL_LABELS[sc.levels[p]]}" for p in FIELD_POSITIONS)
    )
    gates = "、".join(f"{p} ≥ {n} 場" for p, n in sc.min_starts.items()) or "不設"
    lines.append(f"先發場次門檻：{gates}")
    lines += [f"注意：{n}" for n in notes]
    lines.append("")

    if not report.healthy.feasible:
        lines += _infeasible(report.healthy.pure, names, "健康基準")
        return "\n".join(lines)

    h, o = report.healthy, report.outage
    if not o.feasible:
        lines.append("健康基準（加權）：")
        lines += [f"  {pos:<3} {names[pid]}" for pos, pid in h.weighted.best.assignment.items()]
        lines.append("")
        lines += _infeasible(o.pure, names, "缺陣後")
    else:
        lines.append("守位  健康基準（加權）｜缺陣後・純打擊｜缺陣後・加權")
        hb, op, ow = h.weighted.best, o.pure.best, o.weighted.best
        for pos in POSITIONS:
            row = [names[x.assignment[pos]] for x in (hb, op, ow)]
            mark = " *" if len(set(row)) > 1 else ""
            lines.append(f"  {pos:<3} {'｜'.join(row)}{mark}")
        lines.append("  （* 和健康基準不同，或純打擊與加權排法不同）")
        used = {
            (pid, pos)
            for lineup in (hb, op, ow)
            for pos, pid in lineup.assignment.items()
            if pos != "DH"
        }
        proxied = sorted(used & defense_missing, key=lambda x: POSITIONS.index(x[1]))
        if proxied:
            lines.append(
                "上表守備信任分數缺資料、以 0（同守位平均）代理："
                + "、".join(f"{pos} {names[pid]}" for pid, pos in proxied)
            )
        lines.append("")
        for title, weighted in (("加權", True), ("純打擊", False)):
            moves = report.moves(weighted=weighted)
            lines.append(f"移防鏈（{title}）：")
            lines += [f"- {_move(m, names)}" for m in moves] or ["- 無"]
        lines.append("")
        pure, weighted = report.cost(weighted=False), report.cost(weighted=True)
        pref = weighted["preference_outage"] - weighted["preference_healthy"]
        lines.append("相對健康基準的每場進攻差距（只計進攻）：")
        lines.append(f"- 純打擊：{_batting(pure['batting_loss'])}")
        lines.append(
            f"- 加權：{_batting(weighted['batting_loss'])}；守備偏好分 "
            f"{weighted['preference_healthy']:+.3f} → {weighted['preference_outage']:+.3f}"
            f"（{pref:+.3f}，教練偏好，不是預估少失分）"
        )
    lines.append("")
    lines.append("缺陣後各守位還能排的人數：")
    depth = report.depth()
    for r in depth.itertuples():
        who = "、".join(names[p] for p in r.players) or "（無）"
        tag = "　← 單點依賴" if r.single_point else ""
        lines.append(f"  {r.position:<3} {r.count} 人：{who}{tag}")
    single = [
        f"{r.position}（只剩{names[r.players[0]]}）" for r in depth.itertuples() if r.single_point
    ]
    lines.append(f"單點依賴：{'、'.join(single) if single else '無'}")
    return "\n".join(lines)


def _config(loader, path: Path, what: str):
    """讀設定檔；檔案不存在、是目錄、格式或欄位不對時回報檔名，不丟 traceback。"""
    try:
        return loader(path)
    except Exception as e:
        raise ValueError(f"讀不了{what} {path}：{type(e).__name__}: {e}") from e


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="缺陣壓力測試（#11）：健康基準、缺陣後陣容、移防鏈、進攻差距、單點依賴"
    )
    parser.add_argument("--absent", nargs="+", required=True, help="缺陣球員（player_id 或姓名）")
    parser.add_argument("--fake", action="store_true", help="用假資料名單")
    parser.add_argument("--root", type=Path, default=ROOT, help="交接檔所在的 repo 根目錄")
    parser.add_argument("--team", help="Rebas team_id")
    parser.add_argument("--as-of", help="名單日期 YYYY-MM-DD")
    parser.add_argument("--cutoff", help="資料截止日 YYYY-MM-DD（不含當日）")
    parser.add_argument("--model-version", help="projections 的 model_version")
    parser.add_argument("--defense-version", help="defense_scores 的 defense_version")
    parser.add_argument("--a", type=float, help="每個棒次每場平均打席數（由訓練期資料計算）")
    parser.add_argument(
        "--setting", default="example_balanced", help="config/coach_settings/ 的 id"
    )
    parser.add_argument("--settings-dir", type=Path, default=ROOT / "config/coach_settings")
    parser.add_argument("--levels", type=Path, default=ROOT / "config/coach_levels.toml")
    parser.add_argument("--eligibility", type=Path, default=ROOT / "config/eligibility.toml")
    args = parser.parse_args(argv)

    try:
        rule = _config(eligibility.load_rule, args.eligibility, "資格規則")
        if args.fake:
            inputs = dataclasses.replace(scenario.fake_inputs(ROOT), rule=rule)
            unavailable, fixed, notes = (), {}, ("假資料，不是真實球隊。",)
            missing: frozenset[tuple[str, str]] = frozenset()
        else:
            needed = ("team", "as_of", "cutoff", "model_version", "defense_version", "a")
            lacking = [f"--{n.replace('_', '-')}" for n in needed if getattr(args, n) is None]
            if lacking:
                parser.error(f"真實資料需要 {' '.join(lacking)}（或改用 --fake）")
            source = handoff.Source(
                args.root,
                args.team,
                args.as_of,
                args.cutoff,
                args.model_version,
                args.defense_version,
            )
            loaded = handoff.load(source, args.a, rule)
            inputs, unavailable, fixed = loaded.inputs, loaded.unavailable, loaded.fixed
            notes, missing = (), loaded.defense_missing
        absent = resolve_players(args.absent, inputs.names)
        clash = sorted(set(absent) & set(unavailable))
        if clash:
            raise ValueError(f"{clash} 已在名單標為不可用，健康基準也不會排他，不能當缺陣測試")
        scale = _config(coach.load_level_scale, args.levels, "等級換算表")
        settings = _config(coach.load_all_settings, args.settings_dir, "教練設定")
        if args.setting not in settings:
            raise ValueError(f"找不到教練設定 {args.setting!r}，可用：{sorted(settings)}")
        chosen = settings[args.setting]
        sc = scenario.Scenario(
            dict(chosen.level),
            scale,
            min_starts=dict(chosen.min_starts),
            unavailable=unavailable,
            fixed=fixed,
            absent=absent,
        )
        report = scenario.run(inputs, sc)
    except ValueError as e:  # HandoffError 也是 ValueError
        print(f"錯誤：{e}", file=sys.stderr)
        return 2
    label = f"{chosen.setting_id}{'（範例，不是建議值）' if chosen.is_example else ''}"
    if scale.is_example:
        label += "；等級換算表為範例"
    print(report_text(report, label, notes, missing))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
