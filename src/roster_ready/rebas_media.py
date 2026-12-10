"""Rebas 球員頁連結與球員照片（野球革命已授權本作品使用球員照片）。

照片網址 `usermedia.rebas.tw/p/<player_id>/avatar/default_th` 是球員頁上目前那張大頭照的
120px 版本。決賽現場網路不一定穩，先用 `fetch_photos` 存到 `data/processed/player_photos/`
（不進 Git），介面優先讀本機檔，沒有才直接連 Rebas。

    uv run python -m roster_ready.rebas_media          # 下載 players.parquet 裡每位球員
    uv run python -m roster_ready.rebas_media 1i8C4    # 只下載指定球員
"""

import argparse
import base64
import re
import sys
import time
from collections.abc import Iterable
from http.client import HTTPException
from pathlib import Path
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[2]
PHOTO_SUBDIR = "data/processed/player_photos"
PHOTO_DIR = ROOT / PHOTO_SUBDIR
# Rebas 的球員 ID 是 4–5 位英數（例：03MZ、1i8C4）。
# 只看格式擋不住假資料與自訂候選人，見 has_rebas_page。
_PLAYER_ID = re.compile(r"[A-Za-z0-9]{3,8}")
USER_AGENT = "RosterReady-Rebas/1.0"
# 照片不屬 Open Data 的 ODC-By 範圍，另外標示來源；側欄與球員視窗共用。
PHOTO_CREDIT = "球員照片：野球革命 Rebas，經授權使用"


def is_rebas_id(player_id: str) -> bool:
    return bool(_PLAYER_ID.fullmatch(player_id))


def has_rebas_page(player_id: str, *, is_fake: bool, is_candidate: bool) -> bool:
    """球員視窗要不要放 Rebas 照片與球員頁連結。

    只給真實資料的名單球員。假資料 ID（FK007）也是英數；補強候選人來自人工
    `candidates.csv`，ID 可自訂（NEW01），不保證對應到同一位 Rebas 球員，都不放。
    """
    return not is_fake and not is_candidate and is_rebas_id(player_id)


def player_url(player_id: str) -> str:
    return f"https://www.rebas.tw/player/{player_id}"


def photo_url(player_id: str) -> str:
    return f"https://usermedia.rebas.tw/p/{player_id}/avatar/default_th"


def photo_path(player_id: str, folder: Path = PHOTO_DIR) -> Path:
    return folder / f"{player_id}.jpg"


def photo_src(player_id: str, folder: Path = PHOTO_DIR) -> str:
    """`<img src>` 用：有本機快取就內嵌成 data URI，否則用 Rebas 網址。"""
    path = photo_path(player_id, folder)
    if path.is_file():
        return "data:image/jpeg;base64," + base64.b64encode(path.read_bytes()).decode("ascii")
    return photo_url(player_id)


def fetch_photos(
    player_ids: Iterable[str], folder: Path = PHOTO_DIR, *, refresh: bool = False
) -> tuple[list[str], list[str]]:
    """下載照片到 `folder`，回傳（新下載, 失敗）。已存在的檔案除非 `refresh` 不重抓。"""
    folder.mkdir(parents=True, exist_ok=True)
    fetched, failed = [], []
    for pid in player_ids:
        if not is_rebas_id(pid):
            failed.append(pid)
            continue
        path = photo_path(pid, folder)
        if path.exists() and not refresh:
            continue
        request = Request(photo_url(pid), headers={"User-Agent": USER_AGENT})
        try:
            with urlopen(request, timeout=20) as response:
                kind = response.headers.get_content_type()
                data = response.read()
        except (OSError, HTTPException):
            # OSError 含 HTTPError（404）、URLError、逾時；
            # HTTPException 含讀到一半斷線的 IncompleteRead
            failed.append(pid)
            continue
        if kind != "image/jpeg" or not data:
            failed.append(pid)
            continue
        path.write_bytes(data)
        fetched.append(pid)
        time.sleep(0.2)  # 不要連續猛打 Rebas
    return fetched, failed


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="下載 Rebas 球員照片到本機快取")
    parser.add_argument("player_ids", nargs="*", help="球員 ID；省略時用 players.parquet 全部球員")
    parser.add_argument("--root", type=Path, default=ROOT, help="repo 根目錄（讀球員表、存照片）")
    parser.add_argument("--refresh", action="store_true", help="已下載的也重抓")
    args = parser.parse_args(argv)
    ids = args.player_ids
    if not ids:
        import pandas as pd

        players = args.root / "data/processed/players.parquet"
        ids = sorted(pd.read_parquet(players, columns=["player_id"])["player_id"])
    folder = args.root / PHOTO_SUBDIR
    fetched, failed = fetch_photos(ids, folder, refresh=args.refresh)
    print(f"新下載 {len(fetched)} 張，{len(failed)} 位沒抓到，存在 {folder}")
    if failed:
        note = "沒抓到（Rebas 沒有照片時回 404，介面改顯示背號或人形）："
        print(note + "、".join(failed), file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
