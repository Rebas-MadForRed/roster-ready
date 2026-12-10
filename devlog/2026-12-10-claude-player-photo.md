# 2026-12-10 球員照片、Rebas 連結、重視列去圓點

- 作者：Claude Code
- Branch／PR：`claude/player-photo`／#57
- Roadmap 階段：12/05–12/11

## 做了什麼

- 新增 `src/roster_ready/rebas_media.py`：Rebas 球員頁網址、照片網址、本機照片快取與下載 CLI
  （`uv run python -m roster_ready.rebas_media [--root …] [player_id …]`）。
- 球員資訊視窗：真實資料時頭像疊上 Rebas 球員照片（本機快取優先，內嵌 data URI；沒有快取才直接連 Rebas），
  名字下方加「在 Rebas 看完整數據 ↗」連結（新分頁）。假資料不顯示照片與連結。
- 頭像人形改成 CSS 背景圖：原本內嵌的 `<svg>` 會被 `st.html` 消毒拿掉，真實資料（沒有背號）頭像是空圓。
  照片載入失敗時露出人形。
- 側欄「各守位重視什麼」：選中段拿掉圓點，只保留偏好色字。圓點讓選中段變寬，各列軌道寬度與左緣不一致。
- `docs/sources.md` 補照片來源與授權。
- 照片來源標示（使用者 12/10 決定要標）：真實資料時側欄加「球員照片：野球革命 Rebas，經授權使用。」，
  球員視窗連結下方同一句小字（`rebas_media.PHOTO_CREDIT`）。假資料不標。
- Codex review 後修正：
  - 補強候選人不放照片與連結（`has_rebas_page`）。候選人來自人工 `candidates.csv`，ID 可自訂（如 `NEW01`），可能對到別的 Rebas 球員。
  - 下載時讀到一半斷線（`IncompleteRead`）記為失敗、繼續下一位，不再中止整批。

## 驗證結果

- `uv run ruff check .`、`uv run ruff format --check .` 通過；`uv run pytest -m "not slow"` 832 passed（review 修正後）。
- 新增 `test_app_real_data_dialog_links_rebas_and_credits_photo`：真實資料時側欄與視窗都有照片來源、視窗有照片與 Rebas 連結。
  順手修正視窗 HTML 的篩選條件：原本以 `"rr-who"` 找會先抓到主題 CSS，假資料那條斷言實際沒驗到視窗。
- 新增 `tests/test_rebas_media.py`（不連網，mock 404／非 JPEG／讀取中斷／逾時，及自訂候選人 ID）；`test_app_opens_player_dialog_and_simulates_absence` 加檢查：假資料視窗沒有照片與 Rebas 連結。
- 瀏覽器實測（hThSB 2026-07-27 真實資料）：8 列重視軌道左緣與寬度相同（185px）；林佳緯視窗顯示照片（本機快取）、
  連結 `https://www.rebas.tw/player/7TPaU` 開新分頁；把照片換成 404 網址時顯示人形。
- 下載：`players.parquet` 258 人抓到 220 張，38 人 Rebas 回 404（本來就沒照片）。

## 決策與假設

- 照片網址用 `avatar/default_th`（120px）：實測與球員頁 og:image 是同一張（`default_s` 與帶時間戳的 `_s` 檔案相同），
  不用逐頁爬 og:image。頭像顯示 64px，120px 足夠 2x 螢幕。
- 照片授權依團隊告知「野球革命已授權使用球員照片」；照片檔不進 Git。
- 照片快取放程式所在 repo 的 `data/processed/player_photos/`，不跟 `--root`；用 `--root` 指向別的資料夾時要另外下載或連網。

## 待決定（需人類拍板）

- 介面已標照片來源；簡報用到球員照片時也要標同一句（簡報不在本 PR）。

## 卡關與風險

- 沒下載快取時照片直接連 Rebas，決賽現場網路不穩會退回人形；Demo 前先跑一次下載。

## 下一步

- 真實資料的背號可從 Open Data `batterBox.playerNumber` 取得，沒照片的球員可改顯示背號。
