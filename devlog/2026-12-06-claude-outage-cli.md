# 2026-12-06 缺陣壓力測試命令列與交接檔讀取（#11）

- 作者：Claude Code
- Branch／PR：`claude/outage-cli`／#36
- Roadmap 階段：12/05–12/11

## 做了什麼

- 新增 `src/roster_ready/handoff.py`：依 `docs/data-contract.md` 的路徑讀一組交接檔，組成 `scenario.Inputs`。
  - 讀 players、`fielding/{cutoff_date}`、`projections/{model_version}`（含 meta）、`defense/{defense_version}`（含 meta）、`roster_{team_id}_{as_of_date}.csv`；有 `eligibility_overrides.csv` 就套用。
  - 依約定「交接檢查」擋下不一致：ID 不在 players、守位不合法、名單狀態不是 available／unavailable、固定守位重複或給不可用的人、進攻不是固定 Marcel（`n_draws = 1`、`draw = 0`）、名單球員沒有進攻預估（不補造）、三份資料截止日不同或晚於名單日期、進攻 `target_season` 不是名單日期的球季、整份 `value_per_pa` 有空值或無限值、守備 meta 的進攻版本不同、`fielding_source` 的路徑或 sha256 對不上、守備不是第一層 `trust`。一次列出所有問題。
  - 守備分數沒列出的球員 × 守位以 0 代理，另回傳 `defense_missing`。
  - `write_fake`：把假資料寫成約定的完整目錄，測試與示範用。
- 新增 `src/roster_ready/outage.py`（`python -m roster_ready.outage`），對應 #11 的命令列完成條件：
  - 指定球隊、名單日期、資料截止日、版本、`a` 與缺陣球員（player_id 或姓名，一人或多人）；或用 `--fake`。
  - 印出健康基準、缺陣後純打擊、缺陣後加權三套陣容，兩種移防鏈，每場進攻差距（只計進攻），守備偏好分另列並註明不是預估少失分。
  - 各守位剩餘可排人數，只剩一人標「單點依賴」。
  - 九席排不滿時列出缺位與只因門檻被排除的人，不估計進攻代價。
  - 推薦陣容用到的缺資料守位會標「以 0 代理」。
- `tests/test_outage_cli.py`：77 個測試。
- 依 Codex review 修正（第三個 commit）：`fielding_source` 改核對路徑與 sha256；核對 `target_season`；有限值檢查涵蓋整份 projections；`--fake` 也套用 `--eligibility`；補上跨隊經驗、固定先發缺陣、健康基準無解等測試。
- 依 Codex 二審修正（第四個 commit）：`draw`、`target_season` 必須是整數且不可缺；`value_per_pa`、守備 `score` 只收數值，布林、字串都擋下；meta 的 `n_draws`、`target_season` 型別也要對。這些情形改回報交接錯誤，不再丟 traceback。
- 依 Codex 三審建議（第五個 commit）：守位有缺值或混合型別、meta 不是 JSON 物件、players 的 ID 或姓名缺值、fielding 的球季與次數欄不是整數，都改成交接錯誤。
- 依 Codex 四審修正（第六個 commit）：錯誤訊息裡的排序一律依 repr，缺值或混合型別不會再丟 TypeError；fielding、projections、defense 的 `player_id` 與 fielding 的 `team_id` 必須是非空字串；`sample_pa` 必須是非負整數、`shrunk` 必須是布林；讀不了的 parquet 回報檔名；最後加一層安全網，其他沒預料到的型別錯誤也回報成交接錯誤（命令列回傳碼 2）。
- 依 Codex 五審修正（第七個 commit）：fielding 出現截止日年份之後的球季就擋下（時間洩漏）；名單 CSV 與 meta JSON 讀不了時（目錄、權限、編碼）也回報檔名。
- 依 Codex 六審修正（第八個 commit）：進攻 meta 的 `train_seasons` 必須是非空整數清單，且不晚於訓練截止日的球季（時間洩漏）；資格覆寫檔與命令列的設定檔（資格規則、等級換算表、教練設定）讀不了時也回報檔名，回傳碼 2。

## 驗證結果

- `uv run ruff check .`、`uv run ruff format --check .`、`uv run pytest` 全過（665 passed）。
- 假資料寫成交接檔再讀回，名單、進攻、守備分數都和 `scenario.fake_inputs` 相同，求解結果一致。
- 命令列手動跑過：假資料單人缺陣、交接檔雙人缺陣（用姓名指定）、單點依賴、兩位捕手都缺陣的無解情形。
- 還沒有真實 CPBL 交接檔，所以 #11 的「以 demo 球隊實際跑過」還沒做。

## 決策與假設

- `a` 不在交接表裡，命令列要求使用者明確給，真實資料不預設 4.2。
- 名單日期可以等於資料截止日（截止日不含當日）；截止日晚於名單日期一律擋下。
- `fielding_source` 的形狀約定沒寫死，這裡採 `{"path": 相對 repo 根目錄的路徑, "sha256": ...}`，兩者都要對上這次讀的 fielding 檔。
- `target_season` 必須等於名單日期的年份。
- 缺陣球員若已在名單標為不可用，直接報錯：健康基準本來就不會排他，當缺陣測試沒有意義。
- 不另做 JSON 匯出，畫面上的匯出由 #34 處理。

## 待決定（需人類拍板）

- `a` 的真實值由 A 線從訓練期資料算出後提供；要不要寫進 projections meta，請和 craby 確認。
- `fielding_source` 採 `{path, sha256}` 的形狀，請 A 線產出時照這個格式，或告訴我改成別的。

## 卡關與風險

- 需要 #12 的 demo 球隊名單、#7 的 `value_per_pa`、#21 的守備信任分數才能跑真實案例。
- PR #33 在 `Inputs` 加 `defense_missing`；這裡把缺資料清單放在 `Handoff`，沒改 `Inputs`，避免衝突。#33 合併後可以把這份清單接進 `Inputs`。
- 這個 worktree 的 `.venv` 也有 `.pth` 被隱藏的問題，測試用 `PYTHONPATH=src uv run --no-sync pytest`。

## 下一步

- 拿到真實交接檔後，用 demo 球隊跑一次，結果貼在 #11。
- Streamlit 介面改讀交接檔（目前仍用假資料）。
