# 2026-12-07 移防鏈卡片與側欄守位列的間距

- 作者：Claude Code
- Branch／PR：`claude/card-text-spacing`／#43
- Roadmap 階段：12/05–12/11

## 做了什麼

- 使用者回報兩處「沒置中、太擠」：缺陣測試的移防鏈卡片、側欄「各守位重視什麼」。
- 原因和 #41 的結論卡相同：Streamlit 的 markdown 容器預設 `margin-bottom: -1rem`。
  - 移防鏈卡片（補強比較的單一候選人移防鏈也是同一套樣式）：最後一列凸出卡片底部 12px。
  - 側欄守位列：守位名稱的高度被算成 8px，垂直置中後文字比三段按鈕低 8px。
- `theme.css`：
  - 這三處的 markdown 容器 `margin-bottom: 0`。
  - 側欄守位列上下內距 7px → 10px，每列 41px → 47px。

## 驗證結果

- 在瀏覽器量：
  - 移防鏈卡片文字到上下緣：修正前最後一列凸出 12px，修正後上 19px、下 20px（兩張卡相同）。
  - 側欄八列：守位名稱中心和按鈕中心從差 8px 變成差 1px。
- 掃過四個分頁所有有底色或陰影的卡片，只有這三處有同樣問題；理由卡原本就對稱。
- `uv run ruff check .`、`uv run ruff format --check .`、`uv run pytest` 全過（728 passed）。

## 決策與假設

- 只改這三處，不全域改 markdown 容器的下距，避免影響其他畫面。
- 側欄列距加 3px 是回應「太擠」，八列合計多 48px。

## 待決定（需人類拍板）

- 無。

## 卡關與風險

- 主資料夾切回 main 後，專案的 commit 保護 hook 以主資料夾的 branch 判斷，worktree 裡的 commit 也會被擋；改用 `git -C <worktree>` 讓它檢查 worktree 自己的 branch。

## 下一步

- 無。
