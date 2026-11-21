# 陣容有備 · Roster Ready

**野手陣容深度壓力測試與補強效益比較工具**

2026 野革盃台灣棒球數據黑客松｜一怒為紅顏

以整體野手陣容為單位，分析單人／雙人缺陣後的守位覆蓋、連鎖移防與預估進攻差距，並在一致條件下比較候選人的補強效益。

目前為 **repo 初始化階段**：已建立 Python 套件、開發環境、CI 與專案文件。資料管線、求解器、Bayesian Marcel 與互動介面尚未實作；企畫書的既有試算尚未在本 repo 重現。

## 開始開發

安裝 [uv](https://docs.astral.sh/uv/getting-started/installation/) 後：

```bash
git clone https://github.com/Rebas-MadForRed/roster-ready.git
cd roster-ready
uv sync --locked --dev
uv run ruff check .
uv run ruff format --check .
uv run python -c "import roster_ready; from importlib.metadata import version; print(version('roster-ready'))"
uv build
```

Python 固定使用 3.12；`uv.lock` 納入版本控制。現階段只有開發工具依賴，PyMC、ArviZ、SciPy、Streamlit 與資料處理套件將隨對應模組實作加入並鎖版。

## 目錄

```text
src/roster_ready/    Python 套件；後續放資料、模型、配置與情境模組
config/             可重現的分析設定範本
data/raw/           原始資料（內容不入 Git）
data/processed/     處理後資料（內容不入 Git）
artifacts/          模型、後驗樣本、快取（內容不入 Git）
docs/               架構、開發規劃、來源與企畫書
.github/workflows/  自動檢查與套件建置
```

## 專案文件

- [架構與分析原則](docs/architecture.md)
- [開發規劃](docs/roadmap.md)
- [資料來源與競賽交付](docs/sources.md)
- [初審企畫書](docs/references/proposal.pdf)
- [比賽規則](https://blog.rebas.tw/articles/4136)

以 feature branch 開發，透過 PR 合併至 `main`，合併前確認 CI 通過。程式碼授權尚待團隊決定；此 repo 的初始化不授予第三方資料或作品的額外使用權。
