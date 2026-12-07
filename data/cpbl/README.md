# CPBL 資料流程

此目錄留給直接讀取 Rebas Open Data 的流程。資料來源、版本與 checksum 由[資料清單](../manifests/rebas-open-data.json)管理。現有下載步驟仍使用 [`data/raw/rebas/`](../../README.md)。

待完成項目包括逐場打席匯入、Rebas 球員 ID 對照、截止日前的守位經驗，以及用訓練期資料計算的 RE24。交接位置依 [#17 資料契約](../../docs/data-contract.md)：`data/processed/`、`artifacts/projections/` 與 `artifacts/defense/`；不要另建 `data/cpbl/processed/` 的平行契約。模型由 A 線維護，資格與求解由 B 線維護；此目錄不另建模型或求解器。原始資料和生成資料留在本機。

## 第一層守位信任度（#21）

```powershell
uv run python -m roster_ready.cpbl.defense_trust --root "<handoff-folder>" --cutoff "<YYYY-MM-DD>" --model-version "<fixed-Marcel-version>" --purpose demo
```

讀取 `data/processed/fielding/<cutoff>.parquet`、固定 Marcel 預測及 metadata，輸出 `artifacts/defense/<defense-version>.parquet` 與 `.meta.json`。守備 metadata 綁定 cutoff、進攻版本及 fielding 的相對路徑與 SHA-256。回測用 `--purpose backtest` 產生不同版本。

先跨球隊與球季加總球員在各守位的守備打席，取 `log(1 + pa_fielded)`，不作收縮。在同守位有正守備打席的聯盟球員間計算母體 z 分數，再截斷至 ±2。守位變異為零時，已觀察球員給 0。無守備打席的配對不輸出。分數衡量守位經驗；資格、教練權重與守備品質各有不同用途。

傳入整個聯盟到截止日（不含當日）的 fielding 表。程式驗證資料的 cutoff 及球季，逐場日期由上游匯入器保證。Rebas 2023、2024 沒有可用的逐打席守備陣容。資料來源：[Rebas Open Data（ODC-By 1.0）](https://github.com/rebas-tw/rebas.tw-open-data)。
