# D4 本機 Antigravity 對話內核准

2026-12-15 在 macOS 使用 Antigravity CLI 1.5.31 驗證。本機單人對話、點名接手與交回驗收使用 `agy acp --stdio`。每輪送出提示前，AgentRoom 都會要求 `default` 模式。實際詢問哪些操作由 Antigravity 的既有規則決定。

## 真實 CLI 驗證

在暫存專案以測試提示呼叫模型。核准回覆由測試程式送出，另以 Chrome 搭配本機模擬程式驗證使用者操作。

| 操作 | 結果 |
| --- | --- |
| 寫入新檔 | 拒絕時沒有建立檔案。用 D4 的通訊程式允許一次後，指定的 `proof-d4.txt` 內容為 `demo`，工具回報成功。 |
| 續接及拒絕指令 | 沿用前一輪的 session ID。拒絕指令後，`blocked-d4.txt` 沒有建立。CLI 沒有回覆文字，聊天室會顯示「已拒絕操作」。 |
| 編輯既有檔案 | 確認 `edit_file` 提供路徑、目標文字和替換文字。拒絕後檔案仍為 `demo`。 |
| 設定與續接 | 成功設定預設權限模式、模型及支援的思考強度。對虛構的 ID，`session/resume` 回傳一般錯誤，`session/load` 才明確回報找不到對話。 |

## 自動測試

全專案共 119 項測試分批通過，包含 macOS 內建 Python 執行的 107 項測試，以及使用 Playwright 與 Chrome 的 12 項瀏覽器測試。

| 情境 | 驗證項目 |
| --- | --- |
| 核准卡 | 顯示指令、執行路徑、寫入內容或編輯前後文字。核准結果與工具執行結果分開記錄。聊天紀錄只保留核准摘要。 |
| 同時等待 | 先處理第二筆，第一筆仍可獨立拒絕。字串與數字請求 ID 都能對應正確的原生選項。 |
| 授權範圍 | 本輪授權不涵蓋未知工具。下一則訊息即使續接同一段對話也會重新詢問。只提供永久選項的請求無法核准。 |
| 啟動時的模式變更 | 等待 `session/set_mode` 回覆時，若 `current_mode_update` 或 `config_option_update` 回報已切換到 `auto`，立即停止，CLI 不會收到 `session/prompt`。 |
| 交接與續聊 | Claude 點名 Antigravity 後可在接手回合核准。舊對話會保留模型設定與歷史。載入時重播的文字和工具事件不會再次派工。 |
| 停止及異常 | 停止會取消待決請求並傳送 `session/cancel`。請求撤回、參數改變或所屬會話不符時無法沿用決策。重複識別碼、無效寫檔請求與非預期模式會中止該輪。 |
| 手機尺寸 | Chrome 簡中介面在 390 × 844 下重新整理仍顯示同一張卡。指令中的 HTML 以文字呈現，繁中檔名保持原樣。可核對工作目錄並拒絕。 |

## 相容性與限制

- 依照 [ACP 工具核准協議](https://agentclientprotocol.com/protocol/v1/tool-calls)，每次只選用 CLI 提供的 `allow_once` 或 `reject_once`。沒有單次拒絕選項時回覆取消。「這次都允許」只讓 AgentRoom 對同輪後續符合條件的 `run_command`、`write_file`、`edit_file` 逐筆傳送單次允許，永遠不選永久授權。
- 續接優先使用 `session/resume`。若 CLI 只支援載入或缺少續接快照，改用 [`session/load`](https://agentclientprotocol.com/protocol/v1/session-setup)。確認對話不存在時才由 AgentRoom 以聊天室歷史重建。ACP 啟動或模式設定失敗時會停止。
- D4 當時保留多人分析、獨立 worktree 與 SSH 的既有執行方式。SSH 單人對話與交接已在 [D8.3](D8-acceptance.zh-TW.md) 接入 ACP。自訂或舊版 CLI 的能力提示列在 D5，並行及遠端核准分別列在 D6 和 D8。

## 重跑測試

從專案根目錄執行。測試使用 `tests/acp_peer.py`，不會連線到模型。瀏覽器測試需要 Python Playwright 與 Google Chrome。

```sh
python3 -B -m unittest discover -s tests -p 'test_antigravity*.py' -v
python3 -B -m unittest discover -s tests -p 'test_approval_browser.py' -k antigravity -v
python3 -B -m unittest discover -s tests -v
```
