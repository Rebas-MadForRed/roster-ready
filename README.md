# 陣容有備 · Roster Ready

**野手陣容深度壓力測試與補強效益比較工具**

2026 野革盃台灣棒球數據黑客松｜一怒為紅顏

以整體野手陣容為單位，分析單人／雙人缺陣後的守位覆蓋、連鎖移防與預估進攻差距，並在一致條件下比較候選人的補強效益。

目前可執行 **Customize 自訂資料流程**，以固定權重 Marcel 預測並求解先發陣容。MLB 是此流程的參考資料來源；**CPBL 流程**另有目錄，待接上 Rebas Open Data。MLB 參考程式保留作方法驗證；CPBL 依 #17 交接格式接上 A／B 線各自維護的實作，不假設採用此分支的 MILP。操作與驗證請見 [模型指南](MODEL_GUIDE.md)。

## 開始開發

安裝 [uv](https://docs.astral.sh/uv/getting-started/installation/) 後：

```bash
git clone https://github.com/Rebas-MadForRed/roster-ready.git
cd roster-ready
uv sync --locked --dev
uv run ruff check .
uv run ruff format --check .
uv run pytest
uv run python -c "import roster_ready; from importlib.metadata import version; print(version('roster-ready'))"
uv build
```

啟動介面（目前使用假資料，畫面會標示）：

```bash
uv run streamlit run src/roster_ready/app.py
```

Python 固定使用 3.12；`uv.lock` 納入版本控制，新增套件一律用 `uv add` 以更新鎖檔。

| 用途 | 套件 |
| --- | --- |
| 固定權重 Marcel 與攻守貢獻估計 | NumPy |
| 指派求解 | SciPy MILP |
| 資料與版本化 | pandas、PyArrow（Parquet） |
| 互動介面 | Streamlit |
| 開發 | Ruff、pytest、ipykernel（notebook 探索） |

## 取得資料

原始資料不入 Git。依 [`data/manifests/rebas-open-data.json`](data/manifests/rebas-open-data.json) 下載例行賽 zip 至 `data/raw/rebas/zips/`（需 [GitHub CLI](https://cli.github.com/)）：

```bash
mkdir -p data/raw/rebas/zips && cd data/raw/rebas/zips
gh release download v0.1.1-2026 -R rebas-tw/rebas.tw-open-data -p 'CPBL-2025-OpenData.zip' -p 'CPBL-2026-OpenData.zip'
gh release download v0.1.0-2024 -R rebas-tw/rebas.tw-open-data -p 'CPBL-2024-OpenData.zip'
gh release download v0.1.0-2023.0 -R rebas-tw/rebas.tw-open-data -p 'CPBL-2023-G1-G150-OpenData.zip'
gh release download v0.1.0-2023.1 -R rebas-tw/rebas.tw-open-data -p 'CPBL-2023-G151-G300-OpenData.zip'
shasum -a 256 *.zip   # 與 manifest 的 sha256 比對
```

2023 壓縮檔內檔名為 Big5 編碼，解壓時需指定（Python `zipfile.ZipFile(..., metadata_encoding="cp950")`）。資料採 ODC-By 1.0，公開使用須標示 Rebas Open Data 來源與授權。

## 目錄

```text
src/roster_ready/            固定 Marcel 與既有 MLB 參考求解程式
src/roster_ready/customize/  自訂快照、MLB 參考匯入與驗證
src/roster_ready/cpbl/       Rebas Open Data 流程的開發入口
config/             可重現的分析設定範本
data/manifests/     資料來源清單與 checksum（入 Git）
data/customize/     自訂資料、範例情境與本機報告
data/cpbl/          CPBL 資料區與匯入說明
data/raw/           既有 CPBL 原始資料下載路徑（內容不入 Git）
data/processed/     處理後資料（內容不入 Git）
artifacts/          本機產出（內容不入 Git）
tests/              套件與環境測試
docs/               架構、開發規劃、來源與企畫書
.github/workflows/  自動檢查與套件建置
```

## 專案文件

- [資料交接約定與使用者設定](docs/data-contract.md)
- [架構與分析原則](docs/architecture.md)
- [開發規劃](docs/roadmap.md)
- [資料來源與競賽交付](docs/sources.md)
- [初審企畫書](docs/references/proposal.pdf)
- [比賽規則](https://blog.rebas.tw/articles/4136)

以 feature branch 開發，透過 PR 合併至 `main`，合併前確認 CI 通過。程式碼授權尚待團隊決定；此 repo 的初始化不授予第三方資料或作品的額外使用權。
