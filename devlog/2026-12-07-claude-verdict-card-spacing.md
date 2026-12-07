# 2026-12-07 結果說明結論卡上下留白對稱

- 作者：Claude Code
- Branch／PR：`claude/verdict-card-spacing`／#（開 PR 後補）
- Roadmap 階段：12/05–12/11

## 做了什麼

- 結果說明頁最上面的結論卡，文字偏下、底部留白太窄（使用者回報「沒置中」）。
- 原因：Streamlit 的 markdown 容器預設 `margin-bottom: -1rem`，用來抵銷段落的下距；結論卡把段落下距設為 0，負的下距就讓文字吃掉卡片底部 16px。
- `theme.css`：結論卡裡的 markdown 容器 `margin-bottom: 0`。和球員資訊視窗的數字列表（`sheet_facts`）用同一招。

## 驗證結果

- 在瀏覽器量文字到卡片上下緣的距離：修正前上 27px、下 11px，修正後上下都是 24px。
- 同頁的理由卡原本就上下對稱（15px／15px），不用改。
- `uv run ruff check .`、`uv run ruff format --check .`、`uv run pytest` 全過（628 passed）。

## 決策與假設

- 只改結論卡，不全域改 markdown 容器的下距，避免影響其他畫面的間距。

## 待決定（需人類拍板）

- 無。

## 卡關與風險

- 無。

## 下一步

- 無。
