# 2026-12-07 真實缺陣案例轉成回測案例檔（#12 → #24）

- 作者：Claude Code
- Branch／PR：`claude/real-case-lineups`／#48
- Roadmap 階段：12/05–12/11

## 做了什麼

- yush 上傳的 `docs/testdata.xlsx`（8 個真實缺陣案例）轉成文字檔 `data/manual/outage_cases.csv`：
  - 每案一列：球季、球隊、缺陣球員、守位、傷停起訖日、用途、備註。
  - 守位號碼改成守位代碼，例如 6 → SS。
  - 傷停期間改成 ISO 日期，「例行賽結束」或「?」留空。
- 新增 `src/roster_ready/real_cases.py`：到 Rebas 逐場 JSON 還原每案的實際調度，輸出回測（`backtest.load_cases`）的案例檔。
  - 缺陣球員的 `player_id`：取傷停開始日前，該隊打擊成績表上同名的球員。必須剛好一位，否則報錯。
  - 實際調度：取傷停開始日當天或之後，該隊第一場有打席紀錄的比賽的先發九席。
    - C 到 RF 取自對手第一個打席的 `fielderNames`。
    - DH 是先發打序中不在守備陣容（含投手）的那一位。
  - `absence_date`（資料截止日，不含當日）取傷停開始日。
  - 還原不了就跳過並寫原因：2023–2024 沒有 `fielderNames`；傷停期間或該季剩下的日子沒有比賽時也跳過，不跨到下一季。
  - 缺陣球員出現在第一場先發時，視為日期有誤，報錯，不改用下一場。
- `python -m roster_ready.real_cases`：
  - 預設讀 `data/raw/rebas/extracted`，寫 `data/processed/outage_cases.csv`（不進 Git）。
  - 會印出每案的九席。
- `tests/test_real_cases.py`：14 個測試，比賽紀錄都是測試裡造的。

## 驗證結果

- `uv run ruff check .`、`uv run ruff format --check .`、`uv run pytest` 全過（742 passed）。
- 用本機 Rebas 資料跑 8 個案例：
  - 6 個寫出，2 個 2024 案例跳過（沒有 `fielderNames`）。
  - 輸出用 `backtest.load_cases` 讀回 6 個案例，沒有錯誤。
- 和 yush 表上的替補對照：
  - case03 LF 曾頌恩、case06 C 陳統恩，是表上場次最多的替補。
  - case04 2B 陳重廷、case05 3B 郭阜林、case07 LF 陳傑憲，都在表上。
  - case08 第一場 LF 蔡佳諺、CF 林哲瑄，是表上次數較少的人；最多的是 LF 張洺瑀 11 場、CF 邦力多 13 場。

## 決策與假設

- `fielderNames` 索引 0 是投手、1–8 是 C 到 RF（data-contract 草稿），也和 `catcherName` 對得上。
- 同一棒次第一位是先發。

## 待決定（需人類拍板）

- 實際調度只取傷停後第一場，還是取傷停期間最常見的排法？
  - case08 顯示第一場不一定代表球隊後來的調度。
  - 這和 D12（評估期間）相關。
- 案例用途：目前 8 案都填 `backtest`。哪些拿去校準權重（`calibration`），要由人決定。
- 2024 兩案（張政禹、廖健富）還原不了實際調度，是否改成假設案例或換案例？
- 案例清單轉寫是否正確，請 yush 確認，尤其傷停開始日。

## 卡關與風險

- 回測還需要每個缺陣日的交接檔（A 線的 Marcel 預估、守備信任分數、名單）才能真的比較。目前 `backtest` CLI 只有假資料示範。

## 下一步

- 交接檔有了之後，讓 `backtest` CLI 讀 `data/processed/outage_cases.csv` 跑真實案例。
