# CPBL 資料流程

此目錄留給直接讀取 Rebas Open Data 的流程。資料來源、版本與 checksum 由[資料清單](../manifests/rebas-open-data.json)管理。現有下載步驟仍使用 [`data/raw/rebas/`](../../README.md)。

待完成項目包括逐場打席匯入、Rebas 球員 ID 對照、截止日前的守位經驗，以及用訓練期資料計算的 RE24。交接位置依 [#17 資料契約](../../docs/data-contract.md)：`data/processed/`、`artifacts/projections/` 與 `artifacts/defense/`；不要另建 `data/cpbl/processed/` 的平行契約。模型由 A 線維護，資格與求解由 B 線維護；此目錄不另建模型或求解器。原始資料和生成資料留在本機。
