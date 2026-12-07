"""B 線開發用的假資料（資料交接約定第 6 節）。

A 線的 `fielding` 完成前，B 線用這裡產生、格式相同的假資料開發與測試。數字是手寫的固定值，
不是隨機抽樣，也不對應任何真實球員；每位球員的設計用意寫在 `_PROFILES` 的註解裡。
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import pandas as pd

FAKE_TEAM_ID = "FAKE1"
FAKE_CUTOFF_DATE = "2026-07-01"
FAKE_AS_OF_DATE = FAKE_CUTOFF_DATE
FAKE_MODEL_VERSION = "marcel-2026-fake"

# player_id -> (player_name, {position: (2025 出賽場次, 2026 出賽場次)})
_PROFILES: dict[str, tuple[str, dict[str, tuple[int, int]]]] = {
    "FK001": ("假捕手甲", {"C": (95, 40)}),  # 主戰捕手
    "FK002": ("假捕手乙", {"C": (25, 12), "1B": (6, 2)}),  # 備位捕手，偶爾守一壘
    "FK003": ("假一壘", {"1B": (100, 45)}),
    "FK004": ("假二壘", {"2B": (90, 42), "SS": (8, 3)}),
    "FK005": ("假游擊", {"SS": (110, 50)}),  # 缺陣壓力測試的主角
    "FK006": ("假三壘", {"3B": (105, 44), "1B": (3, 0)}),
    "FK007": ("假工具人", {"2B": (30, 15), "3B": (25, 10), "SS": (20, 9)}),
    "FK008": ("假左外", {"LF": (100, 40), "RF": (10, 2)}),
    "FK009": ("假中外", {"CF": (115, 48)}),
    "FK010": ("假右外", {"RF": (95, 41), "CF": (5, 4)}),
    "FK011": ("假外野替補", {"LF": (20, 8), "CF": (12, 6), "RF": (15, 5)}),
    "FK012": ("假救火游擊", {"3B": (40, 20), "SS": (0, 1)}),  # 只救火一場游擊（#13 的例子）
    "FK013": ("假指定打擊", {"1B": (4, 0)}),  # 幾乎只當 DH
    "FK014": ("假新人", {}),  # 截止日前沒有守備紀錄
    "FK015": ("假內野替補", {"2B": (10, 6), "1B": (8, 3)}),
}

_SEASONS = (2025, 2026)

# player_id -> 背號。只給介面的背號頭像用（照片來源確定前的佔位），不進任何計算。
# 假背號，不對應真實球員；外部補強候選人（X-）沒有背號。
FAKE_JERSEY_NO: dict[str, int] = {
    "FK001": 2,
    "FK002": 27,
    "FK003": 34,
    "FK004": 4,
    "FK005": 6,
    "FK006": 5,
    "FK007": 13,
    "FK008": 24,
    "FK009": 1,
    "FK010": 23,
    "FK011": 31,
    "FK012": 9,
    "FK013": 44,
    "FK014": 61,
    "FK015": 15,
    "FK101": 66,
}

# 求解器（#10）示範用的每場平均打席數 a；真實值由訓練期資料計算（architecture.md「目標函數」）。
FAKE_PA_PER_GAME = 4.2

# player_id -> value_per_pa（每打席得分、相對聯盟平均）。手寫的假數字，只為讓示範有取捨可看。
_VALUE_PER_PA: dict[str, float] = {
    "FK001": -0.010,  # 守備型捕手，打擊偏弱
    "FK002": -0.020,
    "FK003": 0.030,
    "FK004": 0.005,
    "FK005": 0.025,  # 主力游擊，缺陣時損失最大
    "FK006": 0.015,
    "FK007": -0.005,
    "FK008": 0.020,
    "FK009": 0.010,
    "FK010": 0.018,
    "FK011": -0.008,
    "FK012": 0.012,  # 打擊不錯，但游擊紀錄不足門檻
    "FK013": 0.035,  # 打擊最好，只能當 DH
    "FK014": 0.000,  # 新人：無資料時給聯盟平均
    "FK015": -0.012,
}


# (player_id, position) -> 第一層守備信任分數（標準化，#21 完成前的假數字）。沒列出的配對給 0：
# 資料交接約定以 0 作平均代理並標示缺資料，不因此取得資格（資格另由可行矩陣決定）。
_DEFENSE: dict[tuple[str, str], float] = {
    ("FK001", "C"): 1.5,  # 守備型捕手
    ("FK002", "C"): -0.5,
    ("FK003", "1B"): 0.5,
    ("FK004", "2B"): 0.5,
    ("FK004", "SS"): -0.5,  # 二壘手偶爾守游擊，信任度低
    ("FK005", "SS"): 1.2,
    ("FK006", "3B"): 0.8,
    ("FK007", "2B"): 0.0,
    ("FK007", "3B"): -0.3,
    ("FK007", "SS"): 0.6,  # 工具人游擊經驗比 FK004 多
    ("FK008", "LF"): 0.3,
    ("FK009", "CF"): 1.4,
    ("FK010", "RF"): 0.7,
    ("FK011", "CF"): -0.6,
    ("FK012", "3B"): -0.4,
    ("FK015", "2B"): 2.0,  # 守備型內野替補：重視二壘守備時會連鎖移防（#22 示範）
}


def fake_defense() -> pd.DataFrame:
    """`defense_scores` 的假資料：球員 × 八守位的守備信任分數，沒有紀錄為 0。"""
    from roster_ready.eligibility import FIELD_POSITIONS

    table = pd.DataFrame(0.0, index=list(_PROFILES), columns=list(FIELD_POSITIONS))
    for (pid, pos), value in _DEFENSE.items():
        table.at[pid, pos] = value
    return table


def fake_defense_missing() -> frozenset[tuple[str, str]]:
    """`fake_defense` 裡以 0 代理的（球員, 守位）配對，也就是沒寫在 `_DEFENSE` 的組合。

    資料交接約定：無紀錄者用 0 作平均代理並標示缺資料。求解照樣用 0，介面用這份標示「沒有資料」。
    """
    from roster_ready.eligibility import FIELD_POSITIONS

    return frozenset(
        (pid, pos) for pid in _PROFILES for pos in FIELD_POSITIONS if (pid, pos) not in _DEFENSE
    )


def fake_players() -> pd.DataFrame:
    """`players` 的最小假資料（只含 player_id、player_name）。"""
    return pd.DataFrame(
        [(pid, name) for pid, (name, _) in _PROFILES.items()],
        columns=["player_id", "player_name"],
    )


def fake_fielding() -> pd.DataFrame:
    """符合資料交接約定 3.2 的 `fielding` 假資料。

    先發場次取出賽場次的 85%（無條件捨去），守備打席數取出賽場次 × 4。
    """
    rows = []
    for pid, (_, positions) in _PROFILES.items():
        for position, games_by_season in positions.items():
            for season, games in zip(_SEASONS, games_by_season, strict=True):
                if games == 0:
                    continue
                rows.append(
                    {
                        "cutoff_date": FAKE_CUTOFF_DATE,
                        "player_id": pid,
                        "team_id": FAKE_TEAM_ID,
                        "season": season,
                        "position": position,
                        "games": games,
                        "pa_fielded": games * 4,
                        "starts": games * 85 // 100,
                    }
                )
    return pd.DataFrame(rows)


def fake_value_per_pa() -> pd.Series:
    """`projections` 固定 Marcel 版（`draw = 0`）的 `value_per_pa` 假資料，索引為 player_id。"""
    return pd.Series(_VALUE_PER_PA, name="value_per_pa")


def fake_roster() -> pd.DataFrame:
    """符合資料交接約定 3.5 的 `roster` 假資料，15 名野手全部可用。"""
    return pd.DataFrame(
        {
            "team_id": FAKE_TEAM_ID,
            "as_of_date": FAKE_AS_OF_DATE,
            "player_id": list(_PROFILES),
            "status": "available",
            "fixed_position": "",
            "note": "假資料",
        }
    )


# --- 補強候選人（資料交接約定 3.6 `candidates`） ---
#
# FK101 有 Rebas 紀錄（守位依 fielding、能力依 projections）；X- 開頭的兩位沒有紀錄，守位與能力
# 都是人工假設。設計成游擊缺陣時三人各自落在不同結果：FK101 以守備取代工具人守游擊、X-003 以打擊
# 取代工具人、X-002 只會補到右外。

FAKE_CANDIDATE_FIELDING: dict[str, dict[str, tuple[int, int]]] = {
    "FK101": {"SS": (12, 10), "2B": (6, 2)},  # 二軍游擊，一軍出賽不多
}
FAKE_CANDIDATE_VALUE_PER_PA: dict[str, float] = {"FK101": -0.005}
FAKE_CANDIDATE_DEFENSE: dict[tuple[str, str], float] = {("FK101", "SS"): 1.0}


def fake_candidates() -> pd.DataFrame:
    """`candidates` 的假資料。`value_per_pa` 只有沒有 projections 的人才填（人工假設）。"""
    return pd.DataFrame(
        [
            ("FK101", "假二軍游擊", "SS;2B", "record", None, "假資料：二軍守備型游擊"),
            (
                "X-002",
                "假外部外野手",
                "LF;RF",
                "assumed",
                0.020,
                "假資料：外部自由球員，守位與能力為假設",
            ),
            (
                "X-003",
                "假外部工具人",
                "2B;3B;SS",
                "assumed",
                0.008,
                "假資料：外部工具人，守位與能力為假設",
            ),
        ],
        columns=["candidate_id", "name", "positions", "positions_source", "value_per_pa", "note"],
    )


def fake_candidate_fielding() -> pd.DataFrame:
    """有紀錄的候選人的 `fielding` 假資料，格式同 `fake_fielding`。"""
    rows = []
    for pid, positions in FAKE_CANDIDATE_FIELDING.items():
        for position, games_by_season in positions.items():
            for season, games in zip(_SEASONS, games_by_season, strict=True):
                if games:
                    rows.append(
                        {
                            "cutoff_date": FAKE_CUTOFF_DATE,
                            "player_id": pid,
                            "team_id": FAKE_TEAM_ID,
                            "season": season,
                            "position": position,
                            "games": games,
                            "pa_fielded": games * 4,
                            "starts": games * 85 // 100,
                        }
                    )
    return pd.DataFrame(rows)


def write_fake_data(root: Path) -> dict[str, Path]:
    """把假資料寫到 `root`（通常是 `data/processed/fake/`），回傳各表的路徑。"""
    paths = {
        "players": root / "players.parquet",
        "fielding": root / "fielding" / f"{FAKE_CUTOFF_DATE}.parquet",
        "roster": root / f"roster_{FAKE_TEAM_ID}_{FAKE_AS_OF_DATE}.csv",
    }
    paths["fielding"].parent.mkdir(parents=True, exist_ok=True)
    fake_players().to_parquet(paths["players"], index=False)
    fake_fielding().to_parquet(paths["fielding"], index=False)
    fake_roster().to_csv(paths["roster"], index=False)
    return paths


def write_contract_fixture(root: Path) -> dict[str, Path]:
    """Write the two core handoff tables and supporting inputs under a new test root."""
    from roster_ready.eligibility import OVERRIDE_COLUMNS

    root.mkdir(parents=True, exist_ok=False)
    processed = root / "data/processed"
    manual = root / "data/manual"
    projections = root / "artifacts/projections" / f"{FAKE_MODEL_VERSION}.parquet"
    meta = projections.with_suffix(".meta.json")
    paths = {
        "players": processed / "players.parquet",
        "fielding": processed / "fielding" / f"{FAKE_CUTOFF_DATE}.parquet",
        "projections": projections,
        "projections_meta": meta,
        "roster": manual / f"roster_{FAKE_TEAM_ID}_{FAKE_AS_OF_DATE}.csv",
        "overrides": manual / "eligibility_overrides.csv",
    }
    for path in paths.values():
        path.parent.mkdir(parents=True, exist_ok=True)

    vpa = fake_value_per_pa()
    target_season = int(FAKE_CUTOFF_DATE[:4])
    players = fake_players()
    players.assign(
        name_aliases=[[name] for name in players["player_name"]],
        bats="R",
        first_season=[
            target_season if pid == "FK014" else _SEASONS[0] for pid in players["player_id"]
        ],
        last_season=target_season,
    ).to_parquet(paths["players"], index=False)
    fake_fielding().to_parquet(paths["fielding"], index=False)
    fake_roster().to_csv(paths["roster"], index=False)
    pd.DataFrame(
        [("FK014", "SS", "add", "測試無紀錄時的人工新增", "fixture", FAKE_AS_OF_DATE)],
        columns=OVERRIDE_COLUMNS,
    ).to_csv(paths["overrides"], index=False)

    pd.DataFrame(
        {
            "model_version": FAKE_MODEL_VERSION,
            "player_id": vpa.index,
            "target_season": target_season,
            "draw": 0,
            "value_per_pa": vpa.to_numpy(),
        }
    ).to_parquet(projections, index=False)
    meta.write_text(
        json.dumps(
            {
                "model_version": FAKE_MODEL_VERSION,
                "method": "marcel",
                "train_seasons": [2023, 2024, 2025],
                "train_cutoff_date": FAKE_CUTOFF_DATE,
                "target_season": target_season,
                "n_draws": 1,
                "seed": None,
                "git_commit": None,
                "data_manifest": None,
                "diagnostics": None,
                "created_at": None,
                "synthetic": True,
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    return paths


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--contract-root", type=Path, help="寫入新的測試目錄，保留正式目錄結構")
    args = parser.parse_args()
    if args.contract_root is None:
        paths = write_fake_data(Path("data/processed/fake"))
    else:
        try:
            paths = write_contract_fixture(args.contract_root)
        except FileExistsError:
            parser.error("--contract-root 必須是一個尚未建立的測試目錄")
    for name, path in paths.items():
        print(f"{name}: {path}")


if __name__ == "__main__":
    main()
