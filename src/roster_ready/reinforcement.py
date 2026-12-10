"""補強比較（architecture.md「缺陣與補強比較」）。

情境沿用缺陣測試：同一份名單、教練設定與缺陣球員。每位候選人分別加入名單後重新求解，
和「不補強」比較。候選人來自資料交接約定 3.6 的 `candidates`：

- `positions_source = record`：守位依 `fielding` 與同一套紀錄資格門檻判斷；`positions` 欄只作對照，
  列出但紀錄未達門檻的守位不給資格，畫面另外提示。
- `positions_source = assumed`：守位照 `positions` 欄，標示為假設。
- `value_per_pa`：projections 有此人時用 projections；沒有時才用候選人表填的值，標示為假設；
  兩者都沒有就報錯，不補造預測。
- 守備信任分數：沒有資料的守位給 0（資料交接約定的平均代理），畫面標示缺資料。
- 先發場次門檻照樣適用；沒有紀錄的候選人先發場數為 0，設了門檻的守位就不能排。

加入一名可選球員不會降低最佳配置分數（求解器測試已涵蓋），所以「回升」以配置分數衡量時不為負；
但只看進攻時，加權推薦可能為了守備偏好而讓進攻下降，畫面照實顯示。
"""

from __future__ import annotations

import dataclasses
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

from roster_ready import scenario
from roster_ready import solver as sv
from roster_ready.eligibility import FIELD_POSITIONS, POSITIONS

CANDIDATE_COLUMNS = (
    "candidate_id",
    "name",
    "positions",
    "positions_source",
    "value_per_pa",
    "note",
)
SOURCES = ("record", "assumed")


def validate_candidates(table: pd.DataFrame) -> pd.DataFrame:
    """檢查 `candidates` 表並回傳標準化的副本（`positions` 轉成守位 tuple）。"""
    missing = [c for c in CANDIDATE_COLUMNS if c not in table.columns]
    if missing:
        raise ValueError(f"candidates 缺少欄位 {missing}")
    out = table[list(CANDIDATE_COLUMNS)].copy()
    ids = out["candidate_id"]
    if ids.isna().any() or (ids.astype(str).str.strip() == "").any():
        raise ValueError("candidate_id 不可為空")
    if ids.duplicated().any():
        raise ValueError(f"candidate_id 重複 {sorted(ids[ids.duplicated()])}")
    bad = sorted(set(out["positions_source"]) - set(SOURCES))
    if bad:
        raise ValueError(f"positions_source 必須是 {SOURCES}，收到 {bad}")

    def parse(text: object) -> tuple[str, ...]:
        if not isinstance(text, str) or not text.strip():
            return ()
        positions = tuple(p.strip() for p in text.split(";") if p.strip())
        wrong = sorted(set(positions) - set(FIELD_POSITIONS))
        if wrong:
            raise ValueError(f"positions 有不合法的守位 {wrong}（以 ; 分隔，不含 DH）")
        return positions

    out["positions"] = out["positions"].map(parse)
    assumed = out["positions_source"] == "assumed"
    empty = out.loc[assumed & (out["positions"].map(len) == 0), "candidate_id"]
    if not empty.empty:
        raise ValueError(f"假設守位的候選人必須列出 positions：{sorted(empty)}")
    out["note"] = out["note"].map(lambda v: "" if pd.isna(v) else str(v))
    out["name"] = out["name"].astype(str)
    out["value_per_pa"] = pd.to_numeric(out["value_per_pa"], errors="raise")
    values = out["value_per_pa"]
    infinite = out.loc[values.notna() & ~np.isfinite(values.astype(float)), "candidate_id"]
    if not infinite.empty:
        raise ValueError(f"value_per_pa 必須是有限數（空白表示用 projections）：{sorted(infinite)}")
    return out.reset_index(drop=True)


def load_candidates(path: Path) -> pd.DataFrame:
    return validate_candidates(pd.read_csv(path, dtype={"candidate_id": str}))


@dataclass(frozen=True)
class CandidateInfo:
    """一位候選人在介面上需要標示的來源資訊。"""

    candidate_id: str
    name: str
    positions: tuple[str, ...]
    positions_assumed: bool
    value_assumed: bool
    value_per_pa: float
    defense_missing: tuple[str, ...]  # 守備信任分數缺資料（以 0 代理）的守位
    listed_not_eligible: tuple[str, ...]  # 列出但最終沒有資格的守位（紀錄未達門檻或人工移除）
    eligible_positions: tuple[str, ...]  # 最終有資格的八個守位（不含 DH），求解實際使用
    note: str


@dataclass(frozen=True)
class Option:
    """加入一位候選人（或不補強，`candidate` 為 None）後的缺陣情境結果。"""

    candidate: CandidateInfo | None
    report: scenario.Report

    @property
    def plan(self) -> scenario.Plan:
        return self.report.outage

    @property
    def feasible(self) -> bool:
        return self.plan.feasible

    def lineup(self, weighted: bool = True) -> sv.Lineup:
        return (self.plan.weighted if weighted else self.plan.pure).best

    def position_of_candidate(self, weighted: bool = True) -> str | None:
        if self.candidate is None or not self.feasible:
            return None
        for pos, pid in self.lineup(weighted).assignment.items():
            if pid == self.candidate.candidate_id:
                return pos
        return None


@dataclass(frozen=True)
class Comparison:
    base: Option
    options: tuple[Option, ...]  # 依加權配置分數由高到低；無解的排最後；同分依輸入順序
    healthy: scenario.Plan

    def ranked(self) -> tuple[Option, ...]:
        return self.options

    def summary(self, weighted: bool = True) -> pd.DataFrame:
        """每列一個選項（第一列為不補強），數值單位都是每場得分。"""
        base_bat = self.base.lineup(weighted).batting if self.base.feasible else None
        healthy_bat = None
        if self.healthy.feasible:
            healthy_bat = (self.healthy.weighted if weighted else self.healthy.pure).best.batting
        rows = []
        for opt in (self.base, *self.options):
            row: dict[str, object] = {
                "candidate_id": opt.candidate.candidate_id if opt.candidate else None,
                "feasible": opt.feasible,
                "fills_gap": opt.candidate is not None and opt.feasible and not self.base.feasible,
            }
            if opt.feasible:
                lu = opt.lineup(weighted)
                moves = (
                    scenario.diff_moves(self.base.lineup(weighted), lu)
                    if (self.base.feasible and opt.candidate is not None)
                    else []
                )
                row |= {
                    "starts_at": opt.position_of_candidate(weighted),
                    "score": lu.score,
                    "batting": lu.batting,
                    "preference": lu.defense_preference,
                    "recovered": None if base_bat is None else lu.batting - base_bat,
                    "gap_to_healthy": None if healthy_bat is None else healthy_bat - lu.batting,
                    "moves": len(moves),
                }
            rows.append(row)
        return pd.DataFrame(rows)


def assumption_flags(inputs: scenario.Inputs, cand: pd.Series) -> tuple[bool, bool]:
    """（守位是否假設, 能力是否假設）。有模型預估就用模型；沒有時用候選人表填的值，算假設。"""
    return (
        bool(cand["positions_source"] == "assumed"),
        str(cand["candidate_id"]) not in inputs.value_per_pa.index,
    )


def _with_candidate(
    inputs: scenario.Inputs, cand: pd.Series
) -> tuple[scenario.Inputs, CandidateInfo]:
    cid = str(cand["candidate_id"])
    if cid in inputs.roster:
        raise ValueError(f"候選人 {cid} 已在名單中")
    assumed_pos, value_assumed = assumption_flags(inputs, cand)
    if not value_assumed:
        value = float(inputs.value_per_pa[cid])
    elif pd.notna(cand["value_per_pa"]):
        value = float(cand["value_per_pa"])
    else:
        raise ValueError(f"候選人 {cid} 沒有 projections，也沒有填 value_per_pa；不補造預測")

    defense = inputs.defense
    if cid in defense.index:
        missing = tuple(p for p in FIELD_POSITIONS if pd.isna(defense.at[cid, p]))
        row = defense.loc[cid].fillna(0.0)
    else:
        missing = FIELD_POSITIONS
        row = pd.Series(0.0, index=defense.columns)
    defense = pd.concat([defense.drop(index=cid, errors="ignore"), row.to_frame(cid).T])

    players = pd.concat(
        [inputs.players, pd.DataFrame({"player_id": [cid], "player_name": [str(cand["name"])]})],
        ignore_index=True,
    )
    vpa = pd.concat([inputs.value_per_pa.drop(index=cid, errors="ignore"), pd.Series({cid: value})])
    assumed = dict(inputs.assumed_positions)
    if assumed_pos:
        assumed[cid] = tuple(cand["positions"])
    new = dataclasses.replace(
        inputs, players=players, value_per_pa=vpa, defense=defense, assumed_positions=assumed
    )

    _, elig = scenario.eligibility_matrix(new)
    eligible_positions = tuple(p for p in FIELD_POSITIONS if elig.at[cid, p])
    listed_not = tuple(p for p in cand["positions"] if not elig.at[cid, p])
    # 依最終資格提示守備缺資料：求解實際可能用到 0 代理的守位都要列出。
    shown_missing = tuple(p for p in missing if p in eligible_positions)
    info = CandidateInfo(
        candidate_id=cid,
        name=str(cand["name"]),
        positions=tuple(cand["positions"]),
        positions_assumed=bool(assumed_pos),
        value_assumed=value_assumed,
        value_per_pa=value,
        defense_missing=shown_missing,
        listed_not_eligible=listed_not,
        eligible_positions=eligible_positions,
        note=str(cand["note"]),
    )
    return new, info


def compare(
    inputs: scenario.Inputs,
    sc: scenario.Scenario,
    candidates: pd.DataFrame,
    chosen: Iterable[str] | None = None,
) -> Comparison:
    """逐一加入 `chosen`（預設全部）候選人，和不補強比較。"""
    table = validate_candidates(candidates)
    if chosen is not None:
        chosen = list(chosen)
        unknown = sorted(set(chosen) - set(table["candidate_id"]))
        if unknown:
            raise ValueError(f"候選人表沒有 {unknown}")
        table = table[table["candidate_id"].isin(chosen)]
    base_report = scenario.run(inputs, sc)
    base = Option(None, base_report)
    options = []
    for _, cand in table.iterrows():
        new_inputs, info = _with_candidate(inputs, cand)
        options.append(Option(info, scenario.run(new_inputs, sc)))
    order = sorted(
        range(len(options)),
        key=lambda i: (
            not options[i].feasible,
            -(options[i].lineup().score if options[i].feasible else 0.0),
            i,
        ),
    )
    return Comparison(base, tuple(options[i] for i in order), base_report.healthy)


REASON_TEXT = {
    sv.ELIGIBILITY: "沒有守位資格",
    sv.AVAILABILITY: "當天不可用",
    sv.FIXED: "已由固定先發佔用",
    sv.MIN_STARTS: "未達先發場次門檻",
}


def not_starting_reason(option: Option, weighted: bool = True) -> str:
    """候選人在 `weighted` 指定的推薦中沒有先發時的說明；有先發時回傳空字串。

    九席（含 DH）都被硬限制擋住時，列出各守位的原因；還有可排的位置時，才說是分數比不過。
    """
    cand = option.candidate
    if cand is None or not option.feasible or option.position_of_candidate(weighted) is not None:
        return ""
    feas = option.plan.feasibility
    cid = cand.candidate_id
    reasons = {pos: feas.reasons(cid, pos) for pos in POSITIONS}
    playable = [pos for pos, r in reasons.items() if not r]
    mode = "目前教練設定" if weighted else "純打擊"
    if playable:
        return f"可以排 {'、'.join(playable)}，但在{mode}下分數不如現有人選（同分時依固定輸入順序）"
    groups: dict[str, list[str]] = {}
    for pos, r in reasons.items():
        key = "、".join(REASON_TEXT[x] for x in r)
        groups.setdefault(key, []).append(pos)
    return "沒有可排的位置：" + "；".join(f"{'、'.join(ps)} {why}" for why, ps in groups.items())
