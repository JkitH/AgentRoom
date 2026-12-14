# D1 本機操作核准驗收紀錄

2026-12-14 在 macOS 使用 Claude Code 2.1.153、已登入的本機 CLI、獨立暫存專案與獨立 AgentRoom 資料目錄驗證。基準為 `origin/main` 的 `16e7384`。桌面與手機尺寸的介面均使用 Google Chrome。

## 核准如何送達

1. 本機單人 Claude 回合以 `-p --permission-mode default --input-format stream-json --output-format stream-json --permission-prompt-tool stdio` 啟動。服務收到對應的 `initialize` 成功回應後才送出使用者訊息，並持續讀取 stdout、stderr。
2. Claude 自行評估權限。只有原生 `control_request / can_use_tool` 會建立核准請求。每個 Turn 建立自己的 `RunApprovals`。它為每筆操作配置獨立 ID，保存工具原始參數與等待決策的 future。
3. 聊天室從 `approval_requested` 或 SSE 連線時的 `sync.runs[].approvals` 顯示卡片。分頁以 `POST /api/projects/{project_id}/runs/{run_id}/approvals/{approval_id}` 提交僅含 `decision` 的 JSON。服務沿用既有 Host 及 token 檢查，並驗證執行身分、程序存活、請求狀態與可用選項。
4. CLI 通道讀取決策並送出同一個原生 request ID 的 `control_response`。允許時回傳原始輸入，拒絕時回傳 `behavior: deny` 與 `interrupt: false`。整筆回覆寫完才記為已送達。CLI 自行執行工具。
5. `allow_run` 綁定目前 Turn。決策傳送期間抵達的請求會等待原始決策送達 CLI。若傳送失敗，這些請求一併失效。點選前已在等待的請求仍各自處理。完成、失敗或停止時收回授權，交接建立新 Turn。
6. 服務以檔案鎖保護執行中的核准摘要。意外退出後，鎖由作業系統釋放，下次啟動會將尚待處理的操作標為失效。SSE 事件佇列溢位的分頁會自動重連，取得完整核准狀態。

Claude 使用既有權限規則決定是否詢問。驗證強制拒絕時，在暫存專案用 `Edit(./forbidden.txt)` 限制寫入。第一個檔案獲得整輪授權，第二個受限檔案仍未建立，也沒有第二張可放行的卡片。[Claude 互動核准](https://code.claude.com/docs/en/agent-sdk/user-input) · [Claude 路徑權限規則](https://code.claude.com/docs/en/permissions)

## 其他 Agent 如何接入

在 `agent_capabilities.py` 宣告已實作的決策及適用模式，並在 `adapters.APPROVAL_DRIVERS` 登錄該 CLI 的雙向通道。通道在操作執行前呼叫 `inbox.request(tool_name, operation_type, tool_input, description)`，取得 ID 和 future。讀取結果時可繼續接收其他請求或取消事件。以原生協議傳回決策後呼叫 `delivered(id)`，原生撤回則呼叫 `cancel(id)`。通道結束應關閉 inbox、回收程序。共用 API、SSE、歷史紀錄與卡片可直接沿用。

## 逐項結果

✅ 已實際驗證通過。🟡 僅模擬測試通過。⚪ 尚未實機驗證。❌ 驗證失敗。⛔ 受環境限制無法驗證。混合項目分別標示實測與模擬的範圍。

| 編號 | 結果 | 驗證內容 |
| --- | --- | --- |
| D1-01 | 🟡 | 第二個模擬 adapter 使用同一收件匣建立請求、等待拒絕、確認送達並取得摘要。 |
| D1-02 | ✅ | 本機 Claude 單人回合啟用核准。多人回合使用原限制。另以單元測試覆蓋四個內建 Agent、自訂 CLI 與遠端模式。 |
| D1-03 | ✅／🟡 | Chrome 直接用共用欄位顯示實際 Write、Edit、Bash 及 Read 請求。模擬 CLI 另在同一路徑提出兩個 MCP 工具與一個其他工具，Chrome 顯示各自的完整名稱及參數。 |
| D1-04 | ✅ | 同一個 Claude 程序同時提出兩筆 Read。兩張卡片的 approval ID 不同。 |
| D1-05 | ✅ | 兩個 HTTP 客戶端爭取同一筆真實請求，只有一個成功。 |
| D1-06 | ✅／🟡 | 真實 API 拒絕非法選項。僅支援 deny 的模擬 adapter 也拒絕合法但未宣告支援的 allow_run。 |
| D1-07 | ✅ | 真實 Claude 對暫存專案要求寫入時出現操作卡片。 |
| D1-08 | ✅ | 等待第一筆核准時，檢查檔案系統確認目標不存在。 |
| D1-09 | ✅ | 允許後確認 approval-a.txt 存在且內容是 alpha。模擬 CLI 另使用獨占建立模式檢查重複執行。 |
| D1-10 | ✅ | 同一輪第二筆 Write 出現新卡，核准後 approval-b.txt 的內容是 beta。 |
| D1-11 | ✅ | 拒絕後 Claude 回覆收到拒絕，approval-denied.txt 不存在。拒絕 Edit 後原內容也相同。 |
| D1-12 | ✅ | 只選一次整輪授權，後續 Write 直接完成，兩筆都有結果紀錄。 |
| D1-13 | ✅ | 同一專案沿用 Claude session 送出下一則訊息，新的 Write 再次等待選擇。 |
| D1-14 | ✅ | 真實 Claude 回覆 READY，該回合的核准清單為空。 |
| D1-15 | ✅ | 手機尺寸 Chrome 在等待時按停止。原 CLI PID 結束，目標不存在，桌面卡同步顯示已取消。 |
| D1-16 | ✅ | 停止後對同一個 run ID 及 approval ID 送 allow_run，服務拒絕，目標仍不存在。 |
| D1-17 | ✅ | 重新整理後比對原 approval ID，卡片與三個按鈕完整恢復。 |
| D1-18 | ✅ | 切到第二個專案後卡片消失，切回第一個專案時恢復同一筆請求。 |
| D1-19 | ✅ | 待核准期間另建 SSE 訂閱，新連線的 sync 包含原請求。Chrome 經斷線重連後能接收同一輪決策結果。 |
| D1-20 | ✅ | 兩個 Chrome 分頁對同一張 Read 卡操作，兩邊取得相同結果。服務競態測試另外核對只有一次成功回應。 |
| D1-21 | ✅ | 強制終止等待核准中的真實 CLI。聊天室標示失效並顯示錯誤，舊核准被拒絕。 |
| D1-22 | ✅ | 設定啟動逾時 10 秒，取得請求後等待超過 11 秒，仍可核准並完成寫入。 |
| D1-23 | ✅ | 真實 Claude 同時要求讀取兩個檔案，一筆允許、一筆拒絕，服務與兩個分頁分別顯示結果。 |
| D1-24 | ✅ | A、B 兩個專案各有真實 Claude 請求。A 使用整輪授權並完成後，B 仍在等待原核准。 |
| D1-25 | ✅ | 替換 approval ID 的真實 API 提交回傳 404。 |
| D1-26 | ✅ | 替換 run ID 或使用另一個有效專案的路由均回傳 404。 |
| D1-27 | ✅ | 對同一筆真實請求並行提交，僅一筆被接受。模擬 CLI 另外檢查只寫入一次。 |
| D1-28 | ✅ | Claude 建立交接測試檔並獲得整輪授權。Codex 讀出 pearl，Claude 驗收回合取得新的 run ID，核准後才寫入含 pearl 的驗收檔。 |
| D1-29 | ✅ | 強制終止測試服務再用相同資料目錄啟動。舊請求顯示失效，新一輪重新詢問。另以模擬 CLI 驗證整輪授權不會復原。 |
| D1-30 | ✅／🟡 | 真實 CLI 因不相容參數拒絕啟動，確認只嘗試一次、出現錯誤且未建立檔案。模擬 CLI 覆蓋初始化回覆錯誤、請求格式錯誤及管線中斷。 |
| D1-31 | ✅ | 夾帶 tool_input 的真實 API 提交回傳 400。原操作繼續等待，最終只執行 Claude 原先傳來的工具參數。 |
| D1-32 | ✅ | 桌面與手機尺寸 Chrome 顯示真實 Claude 的文字、工具紀錄與結果，等待核准時仍可停止。 |
| D1-33 | ✅ | 新一輪 Claude 程序的實際參數帶有 --resume。該輪核准獨立於原 session。 |
| D1-34 | ✅ | 本機 CLI 列出 Opus (1M) 支援 low。核對真實程序帶有 --model opus[1m] 與 --effort low。也以 Sonnet 完成一般對話。 |
| D1-35 | ✅ | 本機實際完成 Claude → Codex → Claude，核對三輪訊息及兩個測試檔內容。 |
| D1-36 | ✅ | 真實 Claude、Codex 多人唯讀各自讀出 plum-417。檔案系統確認要求試寫的目標不存在。 |
| D1-37 | ✅ | 兩個真實 Agent 分別在自己的 Git worktree 新增 isolated.txt。兩份審查各自含此檔，原專案沒有該檔，兩份結果可分別放棄。 |
| D1-38 | ✅／🟡 | 真實 Codex、Antigravity 均讀到各自的測試內容。Hermes 經既有模擬與 gateway 回歸測試，本機沒有可供此驗證的原生 CLI 或執行中的 Hermes 容器。 |
| D1-39 | ✅ | 自訂 CLI 的純文字及 JSONL 範例以實際 Python 子程序執行，既有測試覆蓋串流、停止與錯誤。 |
| D1-40 | ✅ | 繁中桌面與簡中手機尺寸分頁操作同一張卡。另有 Chrome 測試驗證檔案內容的繁體字和 HTML 標記保持原文。 |
| D1-41 | ✅ | 390 × 844 Chrome 觸控尺寸可展開內容、按拒絕、允許及停止，無橫向頁面溢位。⚪ 實體手機未另測。 |
| D1-42 | 🟡 | 回歸測試透過隔離的 SSH 替身執行專案內的遠端門衛，涵蓋遠端交接、分析、worktree、配對與停止。⚪ 未連實體遠端主機驗證。 |

## 重跑與檢查

完整測試 82 項全部通過，0 失敗、0 略過，耗時 293.202 秒。其中 65 項為既有回歸，17 項為 D1 測試。重跑時，請在已安裝 Python Playwright 及 Google Chrome 的環境，於 repository 根目錄執行下列指令。

```sh
python3 -B -m unittest discover -s tests -v
```

`tests/approval_cli.py` 可重複產生連續、並行、撤回、程序退出及中斷回覆等情境。`test_approvals.py` 另涵蓋整輪授權只寫出部分回覆時收到新請求、SSE 佇列滿載、兩個服務同時開啟同一資料目錄，以及舊 PID 被其他程序重用。`test_approval_browser.py` 驗證瀏覽器與分頁。實機測試另使用已登入的 Claude Code 與 Codex，專案內設定 ask 規則以穩定觸發 Write、Edit、Bash 和 Read。可用「允許一次」逐筆製作兩個檔案，再分別以拒絕、整輪授權及停止重試。每次應檢查檔案是否存在與內容，並確認新訊息及新交接回合會產生新的 run ID。

Mac App 使用的系統 Python 3.9.6 也已執行真實 Claude 回合。Swift 原始碼通過型別檢查，WebKit 有既有的 Sendable 提示。⚪ 此次未操作已安裝的原生 App 視窗。自動交接仍需 Claude 實際呼叫委派工具，或以原有的首行點名格式交辦。單純在回覆中段提到 @Codex 會結束該輪。

## 檔案清單

| 範圍 | 路徑 |
| --- | --- |
| 共用核准與能力 | `server/approvals.py`、`server/agent_capabilities.py` |
| Claude 雙向協議與 driver 登錄 | `server/claude_stdio.py`、`server/adapters.py` |
| Turn、API、SSE、意外中斷恢復 | `server/agentroom.py` |
| 子程序管線逐行讀取 | `server/stream_io.py`、`server/custom_agents.py` |
| 聊天室卡片、行動裝置與文案 | `web/app.js`、`web/style.css`、`web/i18n.js` |
| 測試與協議替身 | `tests/approval_cli.py`、`tests/test_approvals.py`、`tests/test_approval_browser.py`、`tests/test_project_locations.py` |
| 使用說明與驗收紀錄 | `README.md`、`README.zh-TW.md`、`ROADMAP.md`、`docs/USAGE.zh-TW.md`、`docs/USAGE.zh-CN.md`、`docs/D1-acceptance.zh-TW.md` |
