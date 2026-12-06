# 2026-12-07 匯出 JSON 標示資料來源與授權（#11）

- 作者：Claude Code
- Branch／PR：`claude/export-attribution`／#（開 PR 後補）
- Roadmap 階段：12/05–12/11

## 做了什麼

- `outage_export.export_json` 的 `data` 區塊加上 `source`、`license`、`attribution`、`note` 四個欄位（#34 review 建議 2 的後續）。
  - 真實資料：來源 Rebas Open Data（repo 網址）、授權 ODC-By 1.0（授權條文網址），附一句可直接貼上的標示文字。
  - 合成示範資料（`synthetic = true`）：來源、授權、標示文字都是 `null`，`note` 寫明是合成資料、不附資料授權聲明。
  - 兩種情形欄位名稱相同，讀檔的人不用判斷鍵是否存在。
- `tests/test_scenario.py`：新增 `test_export_attribution`（真實／合成兩種），下載測試也檢查合成資料沒有授權宣稱。

## 驗證結果

- `uv run ruff check .`、`uv run ruff format --check .`、`uv run pytest` 全過（607 passed）。

## 決策與假設

- 真實資料一律視為來自 Rebas Open Data：依 docs/architecture.md，中職名單、進攻預估與守備分數都由 Rebas 資料算出；MLB 資料只用於方法驗證，不會進到這份匯出。
- 只加欄位、不改既有欄位，`schema_version` 維持 1。
- 不在合成資料上寫 ODC-By：合成資料不是 Rebas 的資料，宣稱授權反而誤導。

## 待決定（需人類拍板）

- 標示文字的措辭（目前是「資料來源：Rebas Open Data，採 ODC-By 1.0 授權。」）是否要和簡報、README 統一。

## 卡關與風險

- 若之後真實資料混入非 Rebas 來源（例如 MLB 參考值），要改成依交接檔記錄的來源填寫，不能固定寫 Rebas。

## 下一步

- PR #36 的命令列若之後也輸出 JSON，沿用同一組欄位。
