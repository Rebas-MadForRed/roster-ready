# 2026-12-03 Streamlit 名單設定與缺陣測試畫面

- 作者：Claude Code
- Branch／PR：`claude/streamlit-ui`／#30（同日已合併的 #29 漏附 devlog，一併記在這篇）
- Roadmap 階段：11/28–12/04

## 做了什麼

- #29（已合併，`claude/coach-settings`）：#22 的後端。教練設定範例（`config/coach_settings/example_*.toml`，依資料交接約定 3.8）、等級換算表 `config/coach_levels.toml`、先發場次門檻 `min_starts`、純打擊／加權並列比較、翻轉區間 `coach.flip_intervals`。
- #30：Streamlit 介面前兩個畫面（`src/roster_ready/app.py`），計算集中在 `src/roster_ready/scenario.py`。
  - 側欄：從範例開始，逐守位選重打擊／平衡／重守備，設定先發場次門檻。
  - 名單設定：當天可上場、固定先發；守位資格表分開標示紀錄資格與教練門檻。
  - 缺陣測試：健康基準、缺陣後純打擊、缺陣後加權三欄並列；只計進攻的代價；守備偏好分另列；移防鏈；各守位剩餘可排人數與單點依賴；無解原因；翻轉區間。
- 啟動：`uv run streamlit run src/roster_ready/app.py`。

## 驗證結果

- `uv run ruff check .`、`uv run ruff format --check .`、`uv run pytest` 全過。
- #29：翻轉區間和窮舉的上包絡比對（150 個隨機問題 × 兩個掃描範圍），加上手寫的同分、窄區間、連鎖移防案例。
- #30：`tests/test_scenario.py` 測情境計算，並用 Streamlit `AppTest` 測畫面：預設畫面、切換範例、門檻造成無解、切換翻轉守位、固定先發衝突時停止計算。也在瀏覽器手動看過兩個分頁。
- 兩個 PR 都由 Codex 在本機 review，結論都是「修正後可合併」，意見都已修正。Codex 的沙盒不能連網，issue 與 PR 內文由 Claude 抓下後貼進提示。

## 決策與假設

- 教練設定的等級名稱與範例內容照資料交接約定 3.8：`offense`／`balanced`／`defense`；`example_defense` 設捕手先發 ≥ 10 場。
- 缺陣代價以同一種求解方式比較（加權對加權、純打擊對純打擊），只計 `a × value_per_pa`；守備偏好分不和進攻相加，變化不用紅綠色。
- 被測的缺陣球員若同時設為固定先發，缺陣後忽略他的固定守位；同一守位固定給兩人時不計算推薦，要求使用者修正。

## 待決定（需人類拍板）

- D8：等級換算表 0／0.03／0.06 目前只是範例。
- D11：門檻累計球季沿用 `config/eligibility.toml` 的 `seasons`；靠人工覆寫取得資格的球員目前也受門檻限制。

## 卡關與風險

- 全部使用假資料。真實資料需要 #12 的 demo 球隊名單、#7 的 `value_per_pa`、#21 的守備信任分數。
- GitHub 上這兩個 PR 都沒有 CI 檢查在跑，目前只靠本機檢查。

## 下一步

- 補強比較、結果說明兩個畫面與理由卡（#23）。
- 匯出結果（含所用設定）。
- #11 的命令列版本與真實案例。
