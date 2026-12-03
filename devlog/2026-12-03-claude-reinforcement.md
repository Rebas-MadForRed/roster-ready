# 2026-12-03 補強比較畫面

- 作者：Claude Code
- Branch／PR：`claude/reinforcement`／PR 編號見 GitHub（沒有對應 issue，屬 roadmap 11/28–12/04「缺陣及補強整合」）
- Roadmap 階段：11/28–12/04

## 做了什麼

- `src/roster_ready/reinforcement.py`：讀取並檢查資料交接約定 3.6 的 `candidates` 表；在缺陣情境下逐一加入候選人重新求解，和「不補強」比較；候選人沒先發時說明原因。
- `scenario.py`：新增 `diff_moves`（兩套配置的移防）、`eligibility_matrix`（紀錄資格＋人工假設守位）；`Inputs` 加 `assumed_positions`、`candidates`。
- `fake_data.py`：三名假候選人，FK101 有紀錄，X-002、X-003 是假設。
- Streamlit 新增「補強比較」分頁：候選人來源表、加權／純打擊比較表（★ 標最高）、單一候選人的「不補強 vs 補強後」並列與移防。
- `docs/design-prompt.md`：給 Claude Design 的介面設計 prompt。

## 驗證結果

- `uv run ruff check .`、`uv run ruff format --check .`、`uv run pytest` 全過（580 passed）。
- `tests/test_reinforcement.py` 涵蓋：候選人表檢查、三組範例設定下的排序與先發守位、加入候選人不降低最佳分數、來源標示、有紀錄者只拿紀錄支持的守位、假設捕手補上兩名捕手缺陣的缺口、門檻也適用候選人、沒有預測時報錯、AppTest 畫面。
- 在瀏覽器看過補強比較分頁。改程式後若沿用舊的 Streamlit 伺服器，`st.cache_data` 會留著舊版物件而出錯，重新啟動就正常。

## 決策與假設

- 候選人的守位：`record` 依 fielding 與同一套紀錄資格門檻，`positions` 欄只作對照；`assumed` 照列出的守位，畫面標「假設」。
- 能力：有 projections 用 projections；沒有才用候選人表的 `value_per_pa`，標「假設」；兩者都沒有就報錯。
- 守備信任分數缺資料時以 0（平均）代理並在畫面標示，依資料交接約定。
- 先發場次門檻也適用候選人；沒有紀錄的候選人先發場數為 0，設了門檻的守位不能排。
- 排序依目前教練設定的配置分數，同分依輸入順序；進攻與守備偏好分分開顯示。

## 待決定（需人類拍板）

- 假設守位的候選人是否應該不受先發場次門檻限制（目前受限制）。
- 真實候選人名單（`data/manual/candidates.csv`）由 yush 與 Yoyo 確認。

## 卡關與風險

- 全部使用假資料；真實候選人需要 #12 的 demo 球隊與候選名單。

## 下一步

- 結果說明分頁與理由卡（#23）、匯出。
- 讀取真實 `data/manual/candidates.csv`。
