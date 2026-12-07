# 2026-12-07 假設案例標記與側欄資料來源（#11）

- 作者：Claude Code
- Branch／PR：`claude/case-kind-label`／#40
- Roadmap 階段：12/05–12/11

## 做了什麼

- #11 決賽範圍的「若雙人案例為假設，在 demo 與匯出資料標明」：
  - 缺陣測試頁的缺陣選單下加「這次缺陣是：假設情境／真實缺陣案例」切換，下面一行字說明目前是哪一種。
  - 預設「假設情境」。假資料時切換鎖定在假設情境，不能改成真實。
  - 結果說明頁「這次的設定」多一列「情境」。
  - 匯出的 JSON 在 `assumptions` 加 `case_kind`（`hypothetical` 或 `real`）。`export_json` 預設 `hypothetical`；假資料標 `real` 或給其他值都報錯。
- 側欄底部的資料來源改成跟著資料走：假資料寫「合成示範資料，不是 Rebas Open Data，不附資料授權聲明」，真實資料寫 Rebas Open Data 與 ODC-By 1.0。文字直接取 #38 匯出用的常數，畫面和匯出一致。
- 依 Codex review 修正（第三個 commit）：固定先發衝突時切換不會畫出來，Streamlit 會清掉它的值，修正衝突後「真實」會默默變回「假設」。切換改用 `persist_state="page"` 保留選擇，真實資料測試補上「選真實 → 製造衝突 → 修正」的流程。
- `tests/test_scenario.py` 新增 3 個測試：匯出的 `case_kind`、假資料畫面的標示、換成非假資料時可以選真實案例；下載測試加檢查預設值。

## 驗證結果

- `uv run ruff check .`、`uv run ruff format --check .`、`uv run pytest` 全過（631 passed）。
- 本機開 Streamlit 看過缺陣測試頁：切換顯示且鎖定在假設情境，側欄不再寫 ODC-By，瀏覽器 console 沒有錯誤。
- 伺服器 log 有一則「累計先發」欄位轉 Arrow 的警告，main 上也有，不是這次造成的。

## 決策與假設

- 預設假設情境：標成真實案例必須有人主動選，避免把假設情境當成真的（使用者 12/07 同意）。
- `case_kind` 只加欄位，`schema_version` 維持 1。
- 目前畫面只讀假資料，所以「真實缺陣案例」要等 Streamlit 改讀交接檔後才選得到；測試用把假資料改成非假資料的方式驗證這條路徑。

## 待決定（需人類拍板）

- 無。

## 卡關與風險

- 命令列（PR #36）還沒合併，這次沒動；合併後在命令列匯出也補 `case_kind`。

## 下一步

- Streamlit 改讀交接檔後，用真實案例確認可以選「真實缺陣案例」。
