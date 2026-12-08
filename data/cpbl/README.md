# CPBL 資料流程

此目錄留給直接讀取 Rebas Open Data 的流程。資料來源、版本與 checksum 由[資料清單](../manifests/rebas-open-data.json)管理。現有下載步驟仍使用 [`data/raw/rebas/`](../../README.md)。

待完成項目包括逐場打席匯入、Rebas 球員 ID 對照、截止日前的守位經驗，以及用訓練期資料計算的 RE24。交接位置依 [#17 資料契約](../../docs/data-contract.md)：`data/processed/`、`artifacts/projections/` 與 `artifacts/defense/`；不要另建 `data/cpbl/processed/` 的平行契約。模型由 A 線維護，資格與求解由 B 線維護；此目錄不另建模型或求解器。原始資料和生成資料留在本機。

## 第一層守位信任度（#21）

```powershell
uv run python -m roster_ready.cpbl.defense_trust --root "<handoff-folder>" --cutoff "<YYYY-MM-DD>" --model-version "<fixed-Marcel-version>" --purpose demo
```

讀取 `data/processed/fielding/<cutoff>.parquet`、固定 Marcel 預測及 metadata，輸出 `artifacts/defense/<defense-version>.parquet` 與 `.meta.json`。版本名為 `trust-<target-season>-<purpose>-<cutoff>-<hash>`。雜湊包含來源檔、設定及匯出程式的 SHA-256。metadata 另記錄可取得的 Git commit 與工作目錄狀態。回測用 `--purpose backtest` 產生不同版本。

示範預設使用 fielding 所含球季、守備打席、無收縮及 ±2 截斷。可用 `--seasons 2025 2026` 限定球季、`--metric starts` 改計先發場次、`--clip` 調整截斷範圍。跨球隊與所選球季加總後，只有所選指標為正的球員守位配對進入母群。即使使用先發場次，`sample_pa` 仍記錄實際守備打席，metadata 分別標示兩個欄位。

取 `log1p` 後按守位計算母體 z 分數。可用 `--shrinkage-k` 啟用探索性設定，將 `log1p` 值向同守位平均收縮，球員原值權重為 `經驗量 / (經驗量 + k)`。收縮後再標準化和截斷。守位變異為零時給 0。正式採用的單位、指標、球季窗口、收縮與截斷仍由 D9／D10 確認。

傳入整個聯盟到截止日（不含當日）的 fielding 表。程式驗證資料的 cutoff 及球季，逐場日期由上游匯入器保證。Rebas 2023、2024 沒有可用的逐打席守備陣容。資料來源：[Rebas Open Data（ODC-By 1.0）](https://github.com/rebas-tw/rebas.tw-open-data)。
