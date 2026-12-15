# D2 本機 Codex 對話內核准驗收紀錄

2026-12-15 在 macOS 以 Codex CLI **0.177.4**、Claude Code **2.1.153** 和 Google Chrome 驗證。基準為 `main` 的 `5628fd6`。實機測試使用獨立專案、額外測試資料夾及 AgentRoom 資料目錄，依 JSON-RPC 事件、HTTP 回應、程序結束狀態與實際檔案核對結果。

審查修復後完整自動化測試共 **98 項通過、0 項失敗、0 項略過**，耗時 397.770 秒，涵蓋原有 82 項、D2 初版新增 8 項及審查後補上的 8 項回歸測試。實機測試另外使用已登入的 CLI 驗證。

## 通訊與授權

本機 Codex 單人對話與接手任務會啟動一個 `codex app-server` 子程序。AgentRoom 在 stdio 上初始化，建立或恢復 thread，核對回傳的工作目錄、`workspaceWrite` 沙盒、`on-request` 政策和 `user` 審查者，再送出 prompt 與推理強度。模型在建立或恢復 thread 時傳入。額外權限工具使用該 thread 的設定。App Server CLI 可以產生目前版本的 schema。[官方協議與核准文件](https://learn.chatgpt.com/docs/app-server#approvals)

每個 AgentRoom run 建立獨立的 `RunApprovals`。Codex 通訊模組保存 thread、turn、item、JSON-RPC request ID 及可取得的原生 approval ID。收到原生核准請求後，既有 SSE 將卡片送到聊天室。分頁透過 `POST /api/projects/{project_id}/runs/{run_id}/approvals/{approval_id}` 送出決策。服務驗證專案、run、approval ID 及該筆支援的選項，再以原 request ID 回覆 Codex，由 Codex 執行操作。重新整理、開第二個分頁或切回專案，都會讀取該 run 的現況。每次接手都會建立新 run。

| 原生請求 | 核准回覆與有效範圍 |
| --- | --- |
| `item/commandExecution/requestApproval` | 一次允許回傳 `accept`，拒絕回傳 `decline`。普通指令可選「這次都允許」，後續符合條件的請求逐筆回傳 `accept`。指定目的地的連線、額外權限與要求親自確認的指令會獨立詢問。 |
| `item/fileChange/requestApproval` | 依同一 item 的 `item/started` 與 `item/fileChange/patchUpdated` 顯示最新檔案清單、類型與 diff。若核准送達前內容改變，舊卡失效，使用者須在新卡重新確認。要求跨回合寫入根目錄的請求僅提供拒絕。 |
| `item/permissions/requestApproval` | 使用者選「允許本輪使用此權限」時，回傳畫面對應的原始 `permissions` 和 `scope: turn`。拒絕回傳空權限。廣泛網路權限會明示涵蓋所有目的地。 |
| 其他原生互動 | MCP 表單或登入詢問回覆 decline。未支援的 RPC 互動會回覆不支援錯誤並留下工具提示。 |

本機 0.177.4 在普通指令的 `availableDecisions` 列出 `accept`、永久規則選項與 `cancel`。實測對同一類請求送出原生 `decline`，Codex 收到拒絕，檔案沒有建立，回合仍正常完成。聊天室以 `decline` 實作拒絕，以 `turn/interrupt` 實作停止。允許選項則受該筆請求實際提供的 `accept` 限制。

重新整理時從後端取得 snapshot。部分寫入的決策仍在傳送中，整筆寫完才記為已允許或已拒絕。工具稍後透過 `item/completed` 回報成功、失敗或拒絕。原生撤回與已結束的 item 會取消尚未送達的回覆。等待中按停止會關閉核准收件匣、傳送 `turn/interrupt`，並回收程序。

## 審查後補驗

| 情境 | 結果 |
| --- | --- |
| 本輪授權後收到異常指令 | 🟡 模擬伺服器先提供有效的指令與路徑，再傳送錯誤型別。通道回報格式錯誤，第二筆沒有收到 `accept`。 |
| 核准前更新檔案修改內容 | 🟡 模擬伺服器在請求前及等待中各更新一次。實際 Chrome 桌面與手機尺寸分頁同步換卡，舊 ID 回傳 409，新卡核准後只有最新版落地。另測試排隊中的本輪授權遇到更新後失效。 |
| 進度訊息與最終回答的點名 | ✅ 真實 Codex 在進度訊息中點名 Claude、最後回覆 FINISHED，只有 Codex 執行。改在最終回答點名時，Claude 接手並回覆 CHECKED。舊版沒有 phase 的回覆以最後一筆完成的訊息判斷。 |
| App Server 意外退出 | ✅ 真實子程序中斷後舊核准失效。🟡 模擬伺服器退出時留下繼承管線的子程序，服務回收同群組子程序，下一輪能正常執行。 |
| 多筆核准共用 item | 🟡 同一 item 下先拒絕再允許，兩筆分別記錄為未執行與成功。多筆允許僅收到一個共用結果時，保留每筆決策，工具結果留空。 |

## D2-01 至 D2-44

✅ 表示實機通過，🟡 表示以協議替身通過，⚪ 表示尚未實機驗證，❌ 表示驗證失敗，⛔ 表示環境限制。混合項目列出各自的範圍。

| 編號 | 結果 | 觀察 |
| --- | --- | --- |
| D2-01 | ✅ | 本機一般對話以 stdio 成功啟動 App Server，完成 initialize 與 initialized。 |
| D2-02 | ✅ | 新專案取得新 thread ID，接著取得 turn ID 及第一筆核准。 |
| D2-03 | ✅ | 同一專案下一則訊息以 thread/resume 延續，原生 thread ID 相同。 |
| D2-04 | ✅ | 直接觀察到 agentMessage delta。Chrome 在決策前已呈現串流文字。 |
| D2-05 | ✅ | 記錄 commandExecution、fileChange 的執行事件，真實追加文字操作取得 completed 結果。 |
| D2-06 | ✅／🟡 | 指定 gpt-6.2-sol 與 low 推理強度完成真實回合，訊息回報該模型。模擬伺服器另核對 xhigh、清除設定及重啟後的參數。 |
| D2-07 | ✅ | 真實 thread/start、thread/resume 都回報 workspaceWrite、on-request 與 user。 |
| D2-08 | ✅ | 桌面及手機尺寸顯示 Codex、原因、完整指令與工作目錄。 |
| D2-09 | ✅ | 在 pending 狀態檢查目標檔案尚不存在。 |
| D2-10 | ✅ | 兩個 HTTP 客戶端同時核准追加文字，檔案只有一行。 |
| D2-11 | ✅ | 第一筆「允許一次」送達後，第二條指令有新的 approval ID。 |
| D2-12 | ✅ | 拒絕第二條指令後，目標檔案不存在，Codex 正常完成回合。 |
| D2-13 | ✅ | 工作區外 apply_patch 產生 fileChange 原生請求，允許後檔案內容為 alpha。 |
| D2-14 | ✅ | 拒絕另一筆新增操作後，目標仍不存在。 |
| D2-15 | ✅ | request_permissions 提供明確的寫入路徑與 turn 期限。分別測試允許與拒絕。 |
| D2-16 | ✅／🟡 | 真實廣泛網路權限分別拒絕與允許，僅允許後本機 HTTP 端點收到 GET。指定目的地的 networkApprovalContext 由模擬 App Server 提供，已在 Chrome 核對主機、協議與 port。 |
| D2-17 | ✅ | 停止後另送純文字問答，收到 READY，核准清單為空。 |
| D2-18 | ✅ | 同輪兩個獨立指令只按一次「這次都允許」，兩筆收到本輪決策，兩個檔案都存在。 |
| D2-19 | ✅ | 下一則訊息再度出現核准卡。 |
| D2-20 | ✅ | 原生 thread ID 相同，新的 run ID 重新詢問。 |
| D2-21 | ✅ | 同時開啟兩個實際專案。A 選本輪允許後 B 的卡片仍在，B 拒絕後只有 A 建立檔案。 |
| D2-22 | ✅ | Claude → Codex → Claude 三個 run ID 不同，每輪各自取得操作核准。 |
| D2-23 | ✅／🟡 | 實測兩專案前後 Codex config.toml 與既有 rules 檔案的雜湊相同。協議測試核對實際回覆，不傳送永久規則或 session 授權。 |
| D2-24 | ✅ | 允許額外寫入單一檔案後，修改相鄰檔案出現新卡。拒絕後只有授權檔案存在。模擬測試另逐欄比對回覆權限。 |
| D2-25 | ✅／🟡 | 真實額外權限卡只顯示拒絕及本輪權限選項。HTTP 測試對不適用選項及夾帶權限的 body 回傳 400。 |
| D2-26 | ✅ | 瀏覽器在等待核准時按停止。協議探測收到 interrupted，測試檔案未建立。 |
| D2-27 | ✅ | 真實 Codex 等待時停止。再以原 run 與 approval ID 送出允許，HTTP 回傳 404，檔案未建立，下一輪正常完成。 |
| D2-28 | ✅ | Chrome 重新整理後恢復同一個 approval ID。 |
| D2-29 | ✅ | 真實 Codex 等待核准時，兩次重建 SSE 連線的初始 sync 都恢復相同的待核准紀錄。Chrome 重新連線後也恢復同一張卡。 |
| D2-30 | ✅ | 手機尺寸核准後桌面分頁更新。另有真實競態驗證，兩個請求分別收到 200 與 409，操作只追加一行。 |
| D2-31 | ✅／🟡 | 真實 Codex 同時送出兩筆指令核准，先拒絕第二筆、再允許第一筆，只有第一個檔案建立。替身另覆蓋共用 itemId、整數與字串 request ID 的情形。 |
| D2-32 | 🟡 | serverRequest/resolved 與 item/completed 各自撤回未送達決策，紀錄為 cancelled。 |
| D2-33 | ✅ | 等待核准時強制終止測試專案的真實 App Server 子程序，服務將請求標為失效，拒絕延遲的決策，目標檔案仍未建立。 |
| D2-34 | 🟡 | 不相容的初始化、錯誤 turn 及部分寫入後撤回均未啟用本輪授權。 |
| D2-35 | ✅ | 真實 Claude Code 執行 Write、Read，D1 的原生核准、雙分頁與收件匣測試一併回歸。 |
| D2-36 | ✅ | 真實 Claude 寫 first.txt、派工，Codex 建立 codex.txt，Claude 回來讀 first.txt 驗收。 |
| D2-37 | ✅ | Codex 接手時出現自己的指令卡，桌面 Chrome 可獨立核准三輪。 |
| D2-38 | ✅ | 真實 Claude 與 Codex 各自讀出測試字串，唯讀分析期間沒有建立測試檔。 |
| D2-39 | ✅ | 真實 Claude 與 Codex 各自在 worktree 建立 isolated.txt，兩份 diff 各自可見，原專案沒有該檔案。 |
| D2-40 | ✅／🟡 | 真實 Antigravity 從獨立專案讀出指定字串。Hermes 原生、Docker 及 gateway 路由以既有測試驗證。⛔ 測試機沒有可用的 Hermes CLI。 |
| D2-41 | ✅ | 既有自訂 CLI 測試啟動實際測試子程序，覆蓋純文字、JSONL、串流、停止與錯誤回收。 |
| D2-42 | 🟡 | SSH gate、遠端 Codex、交接及 worktree 以隔離的傳輸替身回歸。⚪ 本次未連實體 SSH 主機。 |
| D2-43 | ✅ | 繁中桌面、簡中手機尺寸都實際操作核准卡。Chrome 測試另核對 diff 中的繁體字與 HTML 標記保持原文。 |
| D2-44 | ✅ | 390 × 844 Chrome 可核准、拒絕並展開檔案內容，測試沒有橫向溢位。⚪ 未使用實體手機。 |

## 實際畫面

| 情境 | 截圖 |
| --- | --- |
| 同一筆指令的兩個分頁 | [繁中桌面](images/d2-command-desktop.png) · [簡中手機尺寸](images/d2-command-mobile.png) |
| 工作區外的權限與修改 | [指定寫入位置](images/d2-filesystem-desktop.png) · [手機展開檔案內容](images/d2-file-change-mobile.png) |
| 網路權限 | [手機確認網路授權範圍](images/d2-network-mobile.png) |
| 自動交接 | [Claude 接回驗收的桌面畫面](images/d2-handoff-desktop.png) |

## 重跑方式

在已安裝 Python Playwright 與 Google Chrome 的環境，從專案根目錄執行以下指令。

```sh
python3 -B -m unittest discover -s tests -v
python3 -B -m unittest discover -s tests -p 'test_codex_approvals.py' -v
python3 -B -m unittest discover -s tests -p 'test_approval_browser.py' -v
codex --version
codex app-server generate-json-schema --experimental --out /tmp/agentroom-codex-schema
```

實機使用已登入的 CLI，將 AgentRoom 指向獨立的 `AGENTROOM_DATA` 和空白專案。另準備一個在工作區、系統暫存目錄以外的空資料夾。可依下列方式再次觸發測試。

1. 在 Codex 對話要求「請用 exec_command 分兩次執行 touch one.txt 與 touch two.txt，每次明確要求操作核准，拒絕後停止」。每次點選前、後檢查兩個檔案。另開兩輪測試「這次都允許」及同一 thread 再度詢問。
2. 要求 Codex 只用 apply_patch 在額外測試資料夾新增檔案。分別允許與拒絕，檢查檔案內容。再要求透過 request_permissions 只取得一個檔案的寫入權，接著嘗試修改相鄰檔案，確認另一次詢問。
3. 在本機啟動只記錄 GET 的 HTTP 測試端點，要求 Codex 先透過 request_permissions 取得網路權，再讀取該端點。用端點收到的路徑核對允許與拒絕。
4. 開啟兩個分頁，一個使用 zh-TW，另一個用 zh-CN 和 390 × 844 觸控尺寸。重新整理、核准、停止，核對卡片 ID、兩邊的結果及實際檔案。以同一張卡的兩個並行 HTTP 決策測試競態時，可用只應追加一行的命令核對執行次數。
5. 在暫存專案內讓 Claude 對 Write 與 Read 詢問。要求 Claude 寫 first.txt 後透過委派工具交給 Codex，要求 Codex 以需核准的指令建立 codex.txt。驗收時讓 Claude 讀 first.txt，在三輪各自核准並檢查兩個檔案。

## 檔案與限制

| 範圍 | 新增或修改 |
| --- | --- |
| Codex 通訊與啟動 | `server/codex_stdio.py`、`server/adapters.py`、`server/agentroom.py` |
| 共用能力與核准狀態 | `server/approvals.py`、`server/agent_capabilities.py` |
| 共用卡片與語言 | `web/app.js`、`web/i18n.js` |
| 測試 | `tests/codex_peer.py`、`tests/test_codex_approvals.py`、`tests/test_approval_browser.py`、`tests/test_approvals.py`、`tests/test_project_locations.py` |
| 說明 | `ROADMAP.md`、`README.md`、`README.zh-TW.md`、兩份 `docs/USAGE`、本紀錄與上述六張截圖 |

D2 適用於本機單人對話與接手任務。原生政策決定何時詢問，普通工作區操作可能直接完成。指定目的地的受管網路事件只顯示協議提供的連接埠。MCP 表單、OAuth 與一般提問目前由 driver 安全拒絕。無法辨識操作或授權範圍的 CLI 會顯示協議錯誤。桌面實測使用 Chrome 與 Mac App 所用的系統 Python 3.9.6，⚪ 未另操作原生 App 視窗。
