# 陣容有備｜系統測試命令列

本手冊適用於已包含 `roster_ready.outage` 的整合版本。命令從 repo 根目錄執行。終端機會印出健康基準、缺陣後純打擊與加權陣容、移防鏈、每場預估進攻差距，以及各守位剩餘人數。

## 快速測試

```powershell
uv sync --locked
uv run python -X utf8 -m roster_ready.outage --help
uv run python -X utf8 -m roster_ready.outage --fake --absent FK005
```

最後一行用內建合成資料模擬游擊手缺陣，無需下載資料。Windows 下保留 `-X utf8`，讓終端機能正確輸出中文。

## 實際資料的參數

| 參數 | 怎麼填 |
| --- | --- |
| `--root` | 交接資料的根目錄，可用相對或絕對路徑。相對路徑以執行命令的位置為準。 |
| `--team` | Rebas 球隊 ID，區分大小寫。 |
| `--as-of` | 名單日期，格式 `YYYY-MM-DD`。 |
| `--cutoff` | 資料截止日期，當日比賽不納入。必須早於或等於名單日期，並與打擊、守位經驗及守位信任度一致。歷史案例可用缺陣當日當作兩個日期。 |
| `--model-version` | 固定 Marcel 投影的版本，也就是 `artifacts/projections/` 下檔名去掉 `.parquet`。 |
| `--defense-version` | 守位信任度的版本，也就是 `artifacts/defense/` 下檔名去掉 `.parquet`。metadata 要指向同一個打擊版本及 fielding 檔案。 |
| `--a` | 訓練期每個棒次每場平均打席數，用於將每打席進攻價值換算成每場。使用交接資料所記錄的數值。 |
| `--setting` | 教練設定 ID。內建範例為 `example_balanced`（預設）、`example_offense`、`example_defense`。 |
| `--absent` | 本次要移除的球員 ID 或可唯一辨識的名單姓名。多名球員以空格分隔。球員在基準名單中須標為 `available`。 |

`--settings-dir`、`--levels`、`--eligibility` 可覆寫預設教練設定目錄、權重表與資格規則。完整用法見 `--help`。

### 2026 Rebas 球隊 ID

| 球隊 | ID |
| --- | --- |
| 中信兄弟 | `HCHks` |
| 樂天桃猿 | `1zODE` |
| 味全龍 | `0MJKt` |
| 統一7-ELEVEn獅 | `hThSB` |
| 富邦悍將 | `TPKQm` |
| 台鋼雄鷹 | `LH4lt` |

## 範例：統一獅，2026-08-21，模擬蘇智傑缺陣

此範例使用已測過的本機交接組 `artifacts/CPBL-case-1`。打擊、守備與賽程來自 Rebas，名單由截止日前 30 天的出賽紀錄估計，缺陣為測試情境。

```powershell
$h = Get-Content artifacts/CPBL-case-1/outage-settings.json -Raw | ConvertFrom-Json
uv run python -X utf8 -m roster_ready.outage `
  --root $h.root --team $h.team --as-of $h.as_of --cutoff $h.cutoff `
  --model-version $h.model_version --defense-version $h.defense_version `
  --a $h.a --setting example_balanced --absent PKNKN
```

本次設定為球隊 `hThSB`、名單及截止日 `2026-08-21`、打擊版本 `marcel-2026-rebas-621afc7e06fc`、守位信任度版本 `trust-demo-2026-08-21-2dc123a94472`、每棒次每場 `4.1782407407407405` 打席。生成新版交接資料時，一律從新資料夾的 `outage-settings.json` 取值。只改缺陣人選時，可沿用同一份交接資料並改 `--absent`。

## 準備另一個球隊或日期

若整合工作區已有本機輔助腳本 `artifacts/prepare_cpbl_handoff.py`，使用新目錄即可產生整份交接資料：

```powershell
uv run python -X utf8 artifacts/prepare_cpbl_handoff.py `
  --team hThSB --as-of 2026-08-21 --recent-roster-days 30 `
  --output artifacts/unilions-20260821-handoff
```

教練已確認名單時，將 `--recent-roster-days 30` 換成 `--roster "path\to\roster.csv"`。如缺少 Rebas ZIP，可加 `--download`。資料包與本機輔助腳本位於 Git 忽略的 `artifacts/`，所以新 checkout 可能需要另行取得。使用既有模組也可照以下方式建立資料包：

1. 用 `python -m roster_ready.cpbl` 搭配球隊、日期和名單輸出快照、`players.parquet`、`fielding.parquet`、`projections.parquet` 與 `projections.meta.json`。使用 `--help` 查看選項。把檔案依下列路徑放入交接目錄。
2. 依預測 metadata 的 `model_version` 命名打擊 Parquet 與 metadata。舊版原型若只列 `pa_by_season`，需在 metadata 加入 `train_seasons`，並以實際使用的球季填整數陣列。
3. 用 `python -m roster_ready.cpbl.defense_trust --root "<handoff-folder>" --cutoff "<YYYY-MM-DD>" --model-version "<projection-version>" --purpose demo` 產出守位信任度。這一步會綁定打擊版本與 fielding 檔案的 SHA-256。
4. 用交接檔的版本與日期執行 `roster_ready.outage`。每棒次每場平均打席數可從原型輸出的 `scenario.json` 讀取 `pa_per_start`。手動打包時可直接填參數，無需 `outage-settings.json`。

```text
<handoff-folder>/
  data/manual/roster_<team>_<as-of>.csv
  data/processed/players.parquet
  data/processed/fielding/<cutoff>.parquet
  artifacts/projections/<model-version>.parquet
  artifacts/projections/<model-version>.meta.json
  artifacts/defense/<defense-version>.parquet
  artifacts/defense/<defense-version>.meta.json
```

名單 CSV 請使用 UTF-8。欄位順序可參考 `team_id,as_of_date,player_id,status,fixed_position,note`。狀態可填 `available` 或 `unavailable`，未固定先發時將 `fixed_position` 留空。基準本來就不能出場的球員標為 `unavailable`，本次才要移除的球員由 `--absent` 指定。欄位型別與 metadata 規則見[資料交接約定](data-contract.md)。

## 怎麼看結果

- 先看缺陣後是否排滿九席。無解時看缺位或共用備援提示。
- 看加權欄的推薦與移防鏈，再用純打擊欄比較教練偏好的影響。
- 進攻差距是固定 Marcel 的每場點估計。守位信任度描述歷史守位經驗，守備偏好分另列。
- 本手冊的原型使用季中固定 Marcel 加上截止日前的當季資料。#7 的季前驗證另有 200 PA 收縮與訓練期 RE24 設定。報告時應註明實際使用的版本。

資料來源：[Rebas Open Data（ODC-By 1.0）](https://github.com/rebas-tw/rebas.tw-open-data)。
