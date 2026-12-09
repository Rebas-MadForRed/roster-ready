"""球員資訊視窗的資料（點球場圖或表格裡的球員時顯示）。

只整理已經算好的數字：進攻價值、守位資格與累計先發、目前守位的守備信任與教練設定。
不另外估計新數字；畫面在 `app.py` 的 `st.dialog`。
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass

from roster_ready import coach, scenario
from roster_ready import solver as sv
from roster_ready.cpbl.defense_v2 import QUALITY_NOTES
from roster_ready.eligibility import DH_DEFAULT, OVERRIDE_ADD, RECORD

# 守位資格的來源，顯示在可守守位表的「來源」欄
BASIS_LABELS = {RECORD: "紀錄", OVERRIDE_ADD: "人工新增", DH_DEFAULT: "DH 預設"}


@dataclass(frozen=True)
class EligibleRow:
    position: str
    starts: int | None  # 累計先發場次；沒有紀錄（假設守位）為 None
    source: str
    quality_note: str = ""


@dataclass(frozen=True)
class Profile:
    player_id: str
    name: str
    role: str  # 先發 SS／板凳／缺陣／補強候選人
    position: str | None  # 今天守的位置（先發才有）
    jersey_no: int | None
    offense_per_game: float
    offense_source: str  # 模型／假設
    defense_trust: float | None  # 目前守位的守備信任分數；DH、板凳、缺資料為 None
    level: str | None  # 目前守位的教練設定（重打擊／平衡／重守備）；DH、板凳為 None
    eligible: tuple[EligibleRow, ...]
    note: str = ""
    quality_note: str = ""

    @property
    def is_candidate(self) -> bool:
        return self.role == "補強候選人"


def profile(
    report: scenario.Report,
    player_id: str,
    lineup: sv.Lineup | None,
    jersey: Mapping[str, int] | None = None,
    candidate: object | None = None,
) -> Profile:
    """`report` 是求解用的報告（補強時用加入候選人後的報告）；`lineup` 是畫面上那套配置。

    `candidate` 為 `reinforcement.CandidateInfo` 時，守位與能力來源依候選人表。
    """
    inputs, sc = report.inputs, report.scenario
    names = inputs.names
    position = None
    if lineup is not None:
        position = next((p for p, pid in lineup.assignment.items() if pid == player_id), None)
    if candidate is not None and getattr(candidate, "candidate_id", None) == player_id:
        role = "補強候選人"
    elif player_id in sc.absent:
        role = "缺陣"
    elif position:
        role = f"先發 {position}"
    else:
        role = "板凳"

    trust = None
    level = None
    if position and position != "DH":
        level = coach.LEVEL_LABELS[sc.levels[position]]
        # 缺資料的守位在求解時以 0 代理；這裡回報「沒有資料」，不把 0 當成模型結果。
        # 名單球員看 `inputs.defense_missing`，補強候選人看候選人表的 `defense_missing`。
        missing = (player_id, position) in inputs.defense_missing or (
            role == "補強候選人" and position in candidate.defense_missing
        )
        if player_id in inputs.defense.index and not missing:
            value = float(inputs.defense.at[player_id, position])
            trust = None if math.isnan(value) else value

    def quality_note(pos: str | None) -> str:
        pair = (player_id, pos)
        if inputs.defense_v2_method and pair in inputs.defense_missing:
            return "缺守備指數，採 0"
        return QUALITY_NOTES.get(inputs.defense_quality_status.get(pair, ""), "")

    if candidate is not None and role == "補強候選人":
        src = "假設" if candidate.positions_assumed else "紀錄"
        rows = tuple(
            EligibleRow(
                pos,
                None if candidate.positions_assumed else _starts(report, player_id, pos),
                src,
                quality_note(pos),
            )
            for pos in candidate.eligible_positions
        )
        offense_source = "假設" if candidate.value_assumed else "模型"
        note = candidate.note
        name = candidate.name
    else:
        t = report.eligibility.table
        mine = t[(t["player_id"] == player_id) & t["eligible"] & (t["position"] != "DH")]
        rows = tuple(
            EligibleRow(
                r.position,
                _starts(report, player_id, r.position),
                _source(r.basis),
                quality_note(r.position),
            )
            for r in mine.itertuples()
        )
        offense_source = "模型"
        note = ""
        name = names.get(player_id, player_id)

    return Profile(
        player_id=player_id,
        name=name,
        role=role,
        position=position,
        jersey_no=(jersey or {}).get(player_id),
        offense_per_game=float(inputs.value_per_pa[player_id]) * inputs.a,
        offense_source=offense_source,
        defense_trust=trust,
        level=level,
        eligible=rows,
        note=note,
        quality_note=quality_note(position),
    )


def _starts(report: scenario.Report, player_id: str, position: str) -> int | None:
    starts = report.starts
    if player_id not in starts.index or position not in starts.columns:
        return None
    return int(starts.at[player_id, position])


def _source(basis: str) -> str:
    return BASIS_LABELS.get(basis, basis)
