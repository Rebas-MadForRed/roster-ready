# 2026-12-11 換案例後補強候選人選單沒有跟著換

- 作者：Claude Code
- Branch／PR：`claude/candidate-picker-reset`／#（開 PR 後補）
- Roadmap 階段：12/05–12/11

## 做了什麼

- 問題：用 `--case-index` 開 Streamlit，先看 case03 的「補強比較」，再到「名單設定」切到 case10，回來時「比較哪些候選人」還是 case03 的人（蘇緯達、徐博瑋等）。下面的比較表是 case10 全部候選人，只有選單顯示錯。
- 原因：換案例時 `reset_player_state` 清掉伺服器端的 `candidates`，選單只給 `default`；但選單設了 `persist_state="page"`，瀏覽器還留著上一案的值，畫面就把舊的人顯示回來。
- 修正：和「模擬哪些球員缺陣」一樣，每次都把值寫進 `st.session_state["candidates"]`。第一次（或換資料後）是全部候選人；之後保留使用者的選擇，只濾掉不在這份候選人表裡的 ID。不再傳 `default`。
- 新增測試 `test_case_switch_resets_candidate_picker`：同一案保留選擇；換案例後選單值是新案例的候選人。

## 驗證結果

- `uv run ruff check .`、`uv run ruff format --check .` 通過。
- `uv run pytest -m "not slow"`：875 passed。
- 用 Playwright（本機 Chrome）重現：本機真實案例資料，case03 → case10。
  - 修正前：case10 選單顯示 case03 的 5 人。
  - 修正後：case10 選單顯示 case10 的 8 人（張士綸、張志豪、林瑞鈞、陳九登、蔡琞傑、楊祥禾、黃鈞麟、林志綱）。
- 單元測試（Streamlit AppTest）只模擬伺服器端，修正前也拿得到正確值；瀏覽器端的錯誤只能用 Playwright 確認。

## 決策與假設

- 無模型或資料假設的改動。

## 待決定（需人類拍板）

- 無。

## 卡關與風險

- 「單一候選人細節」的「看哪一位」也用 `persist_state="page"`，但實測換案例後顯示的是新案例排第一的人，這次沒改。

## 下一步

- 合併後重啟對外的 Streamlit（8501），cloudflared 網址不變。
