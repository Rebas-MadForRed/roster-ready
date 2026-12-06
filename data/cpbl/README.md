# CPBL 資料流程

此目錄留給直接讀取 Rebas Open Data 的流程。資料來源、版本與 checksum 由[資料清單](../manifests/rebas-open-data.json)管理。現有下載步驟仍使用 [`data/raw/rebas/`](../../README.md)。

交接位置依 [#17 資料契約](../../docs/data-contract.md)：`data/processed/`、`artifacts/projections/` 與 `artifacts/defense/`。模型由 A 線維護，資格與求解由 B 線維護。原始資料和生成資料留在本機。

## 匯入 Rebas 逐場打席（#4）

```powershell
uv run python -m roster_ready.cpbl.pa_import --download
uv run python -m roster_ready.cpbl.pa_import --extracted data/raw/rebas/extracted
```

使用其中一條指令。第一條從 manifest 下載缺少的 ZIP、核對 SHA-256，再讀取逐場檔。ZIP 已下載可省略 `--download`，或用 `--archives` 指向現有資料夾。第二條直接讀取每個 ZIP 對應的解壓縮子資料夾，檢查檔數、球季和場次唯一性。ZIP 模式以 CP950 讀取 2023 年的 Big5 檔名。兩種模式都略過季彙總檔。

`data/processed/plate_appearances.parquet` 每列保留一筆 Rebas PA 來源紀錄。用 `game_id`、`half`、`pa_index` 唯一識別，並用當場打擊與對方投手 box score 的姓名取得 Rebas ID。欄位包含原始結果 `raw_result`、打席內事件 `events_json`（JSON 陣列字串）、守備陣容，以及末次打席事件前後的出局、壘包、得分。空白與 `IGNORE` 都保留，`has_batting_result` 為 false。正式打席分類與分母由 #5 定義。

同目錄的 `plate_appearances.audit.json` 比對企畫書表 1，另列未對應姓名，以及以每場、上下半局與打者核對的 box PA 差異。資料來源：[Rebas Open Data（ODC-By 1.0）](https://github.com/rebas-tw/rebas.tw-open-data) · [PA schema](https://github.com/rebas-tw/rebas.tw-open-data/blob/main/schema/PA.md)
