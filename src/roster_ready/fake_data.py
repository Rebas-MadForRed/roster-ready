"""B 線開發用的假資料（資料交接約定第 6 節）。

A 線的 `fielding` 完成前，B 線用這裡產生、格式相同的假資料開發與測試。數字是手寫的固定值，
不是隨機抽樣，也不對應任何真實球員；每位球員的設計用意寫在 `_PROFILES` 的註解裡。
"""

from __future__ import annotations

from pathlib import Path

import pandas as pd

FAKE_TEAM_ID = "FAKE1"
FAKE_CUTOFF_DATE = "2026-07-01"
FAKE_AS_OF_DATE = FAKE_CUTOFF_DATE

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


if __name__ == "__main__":
    for name, path in write_fake_data(Path("data/processed/fake")).items():
        print(f"{name}: {path}")
