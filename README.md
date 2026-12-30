繁體中文 | [English](README.en.md)

# gantt-board：給 Claude Code 用的專案甘特圖

一個單一 HTML 檔的甘特圖，加上讓 Claude 按規矩維護它的 skill、停下前檢查（hook）與改檔驗收程式。
只用 Python 標準庫，不連網。

- 版面：最後更新時間、你要做的事、等你決定、專案進度（五種狀態，日／週／月切換）、交代紀錄。
- 驗收：Claude 改副本，通過檢查才換掉正式檔，避免項目被悄悄刪掉。
- 停下檢查：你交代的事沒記上圖、或圖沒更新時，擋下 Claude 要它補完。

**English**: A single-file HTML Gantt board maintained by Claude Code: a skill (`SKILL.md`), a Stop/UserPromptSubmit hook, and a gate script that validates a draft copy before replacing the live file. Python 3 standard library only. The board UI and `SKILL.md` are in Traditional Chinese; see [README.en.md](README.en.md) for the full English guide.

`SKILL.md` 另有「整理」一節：定期或你說「整理甘特圖」時，Claude 逐項對照現況，有證據的完成項目和過時的待辦、決定才移除。同樣走 stage → apply 驗收。

## 需要
- Claude Code、Python 3.9 以上（指令 `python`；macOS／Linux 可能是 `python3`）
- 選用：Playwright 與 Chromium。有裝才做瀏覽器檢查，本套件不會幫你安裝。

## 安裝
安裝前請先自己讀過 `gantt_hook.py` 與 `gantt_gate.py`：hook 會在你的電腦上自動執行。

1. 把整個資料夾放到 `~/.claude/skills/gantt-board/`。
2. 建立甘特圖：
   ```
   python ~/.claude/skills/gantt-board/gantt_gate.py init
   ```
   會建立 `~/.claude/gantt-board/board.html`（含虛構範例）；不要範例就加 `--empty`。用瀏覽器打開它即可看。
3. （建議）加 hook。自己編輯 `~/.claude/settings.json`，把下面內容**併入**既有的 `hooks`（不要整檔覆蓋，先備份），`<家目錄>` 換成你的實際路徑：
   ```json
   {
     "hooks": {
       "UserPromptSubmit": [
         {"hooks": [{"type": "command", "command": "python \"<家目錄>/.claude/skills/gantt-board/gantt_hook.py\" userprompt"}]}
       ],
       "Stop": [
         {"hooks": [{"type": "command", "command": "python \"<家目錄>/.claude/skills/gantt-board/gantt_hook.py\" stop"}]}
       ]
     }
   }
   ```
4. 開新對話，請 Claude「更新甘特圖」。

### 選用設定（環境變數，可寫在 settings.json 的 `env`）
| 變數 | 作用 |
|---|---|
| `GANTT_BOARD` | 正式檔位置 |
| `GANTT_SCOPE` | 只有這個資料夾底下的對話才啟用 hook；不設＝所有對話 |
| `GANTT_NO_BROWSER` | 設 `1` 不跑瀏覽器檢查 |

## hook 會做什麼
- 把你每則訊息的前 200 字（常見金鑰格式會遮成 `***`，但不保證全部遮到）存在甘特圖資料夾的 `requests.jsonl`。不需要時可自行刪除該檔。
- 停下前檢查三件事，同一組問題最多擋兩次，之後放行。
- 不需要上圖的訊息：`python gantt_hook.py ack <id> <原因>`。
- 限制：「改檔」只看 Claude 的 Edit／Write 類工具，用指令改的檔偵測不到；hook 自己出錯一律放行。它是提醒，不是安全隔離。

## 停用與移除
- 暫時停用 hook：在 `~/.claude/gantt-board/` 建立名為 `OFF` 的空檔；刪掉就恢復。
- 移除：先從 `settings.json` 拿掉那兩段 hook，再刪 `~/.claude/skills/gantt-board/`。你的甘特圖在 `~/.claude/gantt-board/`，確定不要再刪。
- 改壞了：上一版在同資料夾的 `board.bak.html`。

## 測試
在本資料夾執行：
```
python -m unittest -v test_gantt
```
瀏覽器檢查那一段沒有自動化測試（只測了「沒裝就跳過」）。

## 授權
MIT，見 `LICENSE`。
