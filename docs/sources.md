# 來源、授權與交付

## 專案來源

- [初審企畫書](references/proposal.pdf)：使用者提供的 18 頁 Bayesian Marcel 更新版；2026-11-21 匯入。原始檔名為 `一怒為紅顏_陣容有備_初審提案企畫書.pdf`。其中舊模型、資料品質與求解試算為文件引用，本 repo 尚未重現。
- [Office Hour 回饋摘要](references/office-hour-2026-11-24.md)：2026-11-24 線上 Office Hour 會議小記錄的摘要與對計畫的影響；原始 PDF 不入 Git。
- [比賽規則](https://blog.rebas.tw/articles/4136)：2026-11-21 查閱；時程與要求以主辦單位最新公告為準。

## 預計資料來源

| 來源 | 用途 | 初始狀態 |
| --- | --- | --- |
| [Rebas Open Data](https://github.com/rebas-tw/rebas.tw-open-data) | 中職打席事件、球員與守備紀錄 | 2026-11-21 已下載 2023–2026 例行賽（2023: 300 場，2024–2026 各 360 場），清單與 checksum 見 [`data/manifests/rebas-open-data.json`](../data/manifests/rebas-open-data.json)。LICENSE 為 ODC-By 1.0（公開使用須標示來源並註明授權）；最新 release `v0.1.1-2026` 含 2025、2026 例行賽 zip（各約 7 MB），2023、2024 在較早 release；JSON 巢狀六表（game、batterBox、pitcherBox、PA、event、runner），schema 見該 repo `schema/` |
| Rebas 球員照片（`usermedia.rebas.tw/p/<player_id>/avatar/default_th`）與球員頁（`rebas.tw/player/<player_id>`） | 介面球員資訊視窗的大頭照與「在 Rebas 看完整數據」連結 | 野球革命已授權本作品使用球員照片（團隊 2026-12-10 告知；授權範圍以野球革命的書面說明為準）。照片不屬 Open Data 的 ODC-By 範圍，介面側欄與球員視窗另標「球員照片：野球革命 Rebas，經授權使用」；`python -m roster_ready.rebas_media` 存到 `data/processed/player_photos/`，不進 Git。2026-12-10 對 `players.parquet` 258 人抓到 220 張，38 人 Rebas 沒有照片（404） |
| [Retrosheet](https://www.retrosheet.org/eventfile.htm) | MLB 延伸驗證 | 首版延伸項目，尚未取得；使用時加入其指定聲明 |
| MLB Stats API／Baseball Savant | `customize` 的 MLB 方法驗證與 FRV 參考輸入 | 與 Rebas 資料分開；Rebas 的 ODC-By 授權不涵蓋這些來源。保留 API URL、擷取時間與 checksum；對外使用前另確認各來源的使用條款，不宣稱 MLB 資料採 ODC-By |
| 人工名單與候選人 CSV | 可用性、資格確認、情境設定 | 尚未建立；不宣稱為當日一軍登錄 |

每批資料需附來源 URL、版本／commit、擷取時間、涵蓋期間、授權、欄位說明及檔案 checksum。每次模型執行保存資料 cutoff、訓練／測試窗口、設定、程式 commit、種子及診斷。

原始資料與大型模型檔預設不入 Git。需分享時依來源授權提供取得方式與版本；合成示範資料需明確標示。團隊原創程式碼的授權尚未決定。

## 競賽摘要

依[官方規則](https://blog.rebas.tw/articles/4136)，決賽為 2026-12-12，每隊簡報與 Demo 10 分鐘、問答 5 分鐘。決賽前須依指定期限提供存證版本，包含主要程式／模型、資料或來源說明、README 與設定。這是交付需求紀錄，不代表授權自動提交資料或聯絡主辦單位。

存證前整理固定 commit、環境鎖檔、執行方式、資料及模型 manifest、三組案例、驗證報告與已知限制。初始化階段尚未產生存證包。
