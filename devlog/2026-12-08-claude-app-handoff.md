# 2026-12-08 Streamlit 介面讀真實交接檔（#11）

- 作者：Claude Code
- Branch／PR：`claude/app-handoff`／#50
- Roadmap 階段：12/05–12/11

## 做了什麼

- Streamlit 介面以前只讀假資料，現在可以讀交接檔，參數和缺陣 CLI（`python -m roster_ready.outage`）相同：

  ```bash
  uv run streamlit run src/roster_ready/app.py -- --team <team_id> --as-of <YYYY-MM-DD> \
      --cutoff <YYYY-MM-DD> --model-version <v> --defense-version <v> --a <a>
  ```

  - 不給參數時照舊用假資料。
  - 名單檔的「不可用」與「固定先發」是名單設定表的初始值，畫面上仍可改。
  - 側欄寫出資料來源（球隊、名單日期、截止日、版本）與 Rebas Open Data 授權。
  - 讀不了資料（缺檔、交接檢查不過、參數不齊或打錯）時，畫面顯示錯誤訊息並停止，不丟 traceback。
  - 讀進來的資料有快取，快取條件包含交接檔與資格規則的修改時間和大小：改了名單檔，重新整理就會重讀、重新檢查。
- `handoff.load` 把 `defense_missing` 放進 `Inputs`。理由卡靠 `Inputs.defense_missing` 判斷守備分數是不是以 0 代理；以前交接檔讀進來時沒有這份清單，真實資料的理由卡會把代理的 0 當成真的分數。
- 交接檔參數改由 `handoff.add_source_arguments`、`handoff.source_from_args` 提供，缺陣 CLI 和 app 共用。

## 驗證結果

- `uv run ruff check .`、`uv run ruff format --check .`、`uv run pytest` 全過（778 passed）。
- 新增 `tests/test_app_handoff.py`（9 個）：AppTest 帶參數讀 `handoff.write_fake` 寫出的交接檔。
  - 名單狀態與固定先發會當成初始值。
  - 缺檔、參數打錯、參數不齊時顯示錯誤。
  - pytest 自己的參數不會被當成 app 參數。
  - 參數不變、名單檔改了，重新跑會讀到新名單；檔案改壞會顯示錯誤。
- 本機用假交接檔啟動（一人標不可用），在瀏覽器確認：
  - 名單表的初始值正確；
  - 側欄有資料來源與授權；
  - 沒有錯誤。

## 決策與假設

- 用命令列參數指定資料，不另做設定檔或側欄選單。和缺陣 CLI 一致，demo 時寫在啟動指令裡即可。
- 資格規則固定讀 `config/eligibility.toml`，和假資料相同。

## 待決定（需人類拍板）

- 決賽 demo 用哪一份交接檔（球隊、名單日期、截止日、版本、`a`），等 A 線產出後決定。
- 補強比較分頁：交接檔沒有補強候選人，真實資料時這頁只顯示「沒有補強候選人資料」。決賽範圍已拿掉補強比較，要不要在真實資料時隱藏這頁，由人決定。

## Codex review

- P2：快取只看參數，同一天改了名單檔，重新整理仍是舊名單（可能推薦已不可用的球員），改壞的檔案也不會重新檢查。已把交接檔與資格規則的修改時間和大小放進快取條件，並加測試；拿掉修正時測試會失敗。
- 順帶修正：測試裡「不可用的人不在缺陣選單」的檢查原本比的是顯示文字，永遠成立；改成取出 ID 再比。

## 卡關與風險

- 還沒有真實交接檔，只用假資料寫成的交接檔驗證過。
- 真實資料沒有背號，球場圖頭像顯示人形。

## 下一步

- A 線交出交接檔後，用 demo 球隊啟動一次，把畫面貼到 #11。
