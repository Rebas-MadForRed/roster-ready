# 2026-12-04 Streamlit 介面改成 Apple 風格

- 作者：Claude Code
- Branch／PR：`claude/apple-ui`／#32
- Roadmap 階段：11/28–12/04

## 做了什麼

- 依設計系統「陣容有備 Roster Ready」（claude.ai artifact，Apple 風格 A 方向）改 Streamlit 外觀，只改呈現，不改計算。
- `.streamlit/config.toml`：主題色（Apple 藍 #0071e3）、系統字體（SF Pro＋蘋方，Windows 退到 Noto Sans TC／微軟正黑）、圓角 10px、側欄底色。
- `src/roster_ready/theme.css`：config 做不到的部分，由 `app.py` 用 `st.html` 注入。
  - 灰底加白卡。
  - 毛玻璃側欄，系統開「減少透明度」時改成實色。
  - iOS 樣式的三段按鈕與分頁切換。
  - 指標卡：守備偏好分用透明底加細框，和進攻分開。
  - 移防鏈改成群組列表。
  - 按下回饋縮到 0.97，系統開「減少動態」時取消。
- `app.py`：
  - 每個分頁頂端加產品名小字、大標題和一句說明。
  - 側欄八個守位改成「守位＋三段按鈕」同一列，收在一張群組卡裡。
  - 提示框改用 Material 線條圖示。
  - 「和基準不同」的底色從黃色改成中性淡藍 `#dbe7f7`。
  - 補強比較排第一的列加淺灰底，★ 照舊。
  - 翻轉區間新增 Altair 時間軸：各區段推薦人選、三個等級刻度、藍色「目前」線。
- `pyproject.toml`：把 `altair` 列為直接依賴（`uv add altair>=6.3`）；原本就隨 Streamlit 安裝。

## 驗證結果

- `uv run ruff check .`、`uv run ruff format --check .`、`uv run pytest` 全過（584 passed）。既有的 AppTest 沒改，仍檢查 key、提示文字與 ★ 標記。
- 在瀏覽器（1440×900）看過三個分頁：名單設定、缺陣測試（指標卡、陣容比較、移防鏈、還能排誰、翻轉時間軸）、補強比較（候選人、比較表、單一候選人細節）。主控台沒有錯誤。
- 無解、固定先發衝突兩種狀態沒在瀏覽器逐一看，只靠既有 AppTest；它們用的是同一套提示框樣式。

- Codex review #32：結論「可以合併」，四項非必修建議都已修正。
  - 「減少動態」補上一般按鈕。
  - 移防鏈的 CSS 選擇器改成只對兩個容器。
  - 時間軸搬到 `src/roster_ready/charts.py`，新增 `tests/test_charts.py`，驗區段與表格一致、只有一段、目前權重不在刻度上、無解時拒畫。
  - `tests/test_reinforcement.py` 新增最佳列底色（只有加權模式、只有第一名）與數字格式的檢查。
  - 修正後 588 passed。

## 決策與假設

- 分頁沿用 `st.tabs`，只用 CSS 改成分段切換外觀。改用 `st.segmented_control` 要重寫「缺陣測試選的球員給補強比較沿用」的流程，風險較高。
- CSS 依 Streamlit 1.67 的 DOM（`data-testid`、react-aria 屬性）。升級 Streamlit 後要重看一次畫面，選擇器可能失效；失效時退回 config.toml 的主題，功能不受影響。
- 側欄用 CSS 加寬到 360px，放得下守位名稱和三段按鈕。

## 待決定（需人類拍板）

- 結果說明分頁（理由卡、匯出，#23）還沒做；設計系統已經有樣子，可以照著做。
- 決賽投影要先試投：細髮絲陰影、淡藍底在投影機上可能變淡。

## 卡關與風險

- 本機 8501 已有一個舊的 Streamlit 在跑，這次改用 8510 預覽。

## 下一步

- 請另一位成員或 Codex review #32。
- 結果說明分頁照同一套樣式做。
