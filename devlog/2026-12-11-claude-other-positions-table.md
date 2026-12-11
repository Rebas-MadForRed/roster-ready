# 2026-12-11 結果說明「其他守位」表右邊看不到

- 作者：Claude Code
- Branch／PR：`claude/other-positions-warnings`／#60
- Roadmap 階段：12/05–12/11

## 做了什麼

- 問題：結果說明的「其他守位」表用 `st.dataframe`，最右邊的「提醒」是整句話（例如低樣本），被擠出畫面看不到；「改設定會不會換人」在較窄的螢幕也會被截斷。
- 「提醒」移出表格，改在表格下面逐守位列一行：「⚠ C 捕手：低樣本：…」。做法和「每個守位的完整數字」的翻轉提示一樣。
- 表格改用 `st.table`（會自動換行），守位當列標題；粗體列（只改這個守位等級就會換人）保留。
- `theme.css` 加一條規則：守位、先發、進攻、次佳不換行，只有最後一欄「改設定會不會換人」換行，避免人名被拆成兩行。
- 測試 `test_app_long_text_is_not_squeezed_into_table_cells` 加一項：其他守位表沒有「提醒」欄。

## 驗證結果

- `uv run ruff check .`、`uv run ruff format --check .` 通過。
- `uv run pytest -m "not slow"`：875 passed。
- 在內建瀏覽器開 case03（HCHks 2025-07-30），1400px 與 1000px 寬都看得到整句「改成「平衡」會換成許基宏；改成「重守備」會換成許基宏」，三條低樣本提醒列在表格下方。

## 決策與假設

- 無模型或資料假設的改動，只改呈現。

## 待決定（需人類拍板）

- 無。

## 卡關與風險

- Streamlit 的表格儲存格內建 `white-space: normal` 規則，選擇器要加 `[data-testid="stMarkdownContainer"]` 才蓋得過；Streamlit 升版若改 DOM，這條 CSS 可能失效（失效時只是會換行，不會截斷）。

## 下一步

- 合併後重啟對外的 Streamlit（8501）。
