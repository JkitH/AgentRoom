# AgentRoom

[English](README.md) · **繁體中文**

AgentRoom 讓 Claude Code、Codex、Antigravity 和 Hermes 在同一個專案裡接力工作。一個資料夾對應一段對話。你可以只交代 Claude 一次，讓它把修改交給 Codex，等 Codex 跑完測試再回來驗收。委派、修改結果和驗收紀錄都在同一處。

把 AgentRoom 裝在你平常操作的 Mac。專案可以放在這台 Mac，也可以放在透過 SSH 連線的 Mac mini。兩種專案可並存在同一個側欄。

## 第一次在這台 Mac 使用

1. **安裝。** 下載並解壓縮這個專案，或用 Finder 打開已有的專案副本，雙擊 [安裝 AgentRoom.command](安裝%20AgentRoom.command)。如果 macOS 詢問是否安裝命令列工具，按「安裝」，讓終端機視窗開著。AgentRoom 自動開啟後，就能關閉終端機。
2. **加入專案。** 直接用 App 視窗，或在這台 Mac 的 Safari、Chrome 開啟 [AgentRoom 本機網頁](http://127.0.0.1:8790/)。若 8790 埠已被其他程式占用，AgentRoom 會改用下一個可用的埠，並把號碼存在 `~/Library/Application Support/AgentRoom/port`。第一次啟動會先開一個小視窗，依序找到夥伴、登入、選資料夾，也可以略過，之後能從設定重看。要再加資料夾時，按「加入資料夾」→「這台 Mac」。單機使用可以完全略過 SSH。
3. **送出第一則訊息。** 在輸入框下方選一個已在這台 Mac 安裝並登入的 agent，送出「請執行 `pwd` 並告訴我結果」。回覆會逐步顯示，列出的路徑應是剛選的資料夾。執行中可以按「停止」。

**切換介面語言。** AgentRoom 預設依 Mac 或瀏覽器的首選語言顯示繁體中文或簡體中文，其他語言一律顯示英文。可在歡迎視窗右上角或「設定 → 外觀與語言」手動切換。網頁版也可以用 `?lang=en` 直接開啟英文。App 和各瀏覽器會分別記住選擇，切換時會保留教學進度和未送出的文字。

下次從個人專屬資料夾的「應用程式」打開 AgentRoom 即可。關閉 App 視窗後，仍可用瀏覽器操作。按 **⌘Q** 會停止服務。重開 App、點回原專案，就能繼續原本的對話。

## 設定各專案的核准方式

在執行 AgentRoom 的 Mac 開啟「設定 → 專案權限」，先核對專案名稱及完整路徑。新舊專案預設「人工核准」。只有 CLI 提出核准請求時，聊天室才能詢問你。

信任這個本機專案時，可選「自動放行」，儲存並確認風險。從下一則新需求起，符合條件的操作會逐筆自動允許，對話會標示決策來源。範圍包含 Claude 的一般檔案操作和指令、Codex 的普通指令和檔案變更、Antigravity 可辨識的指令及寫檔編輯，以及 Hermes 支援本輪核准的一般指令。額外權限、Claude 的 MCP 工具及多人改檔前的啟動許可仍會詢問。SSH、自訂 CLI 和舊版 Hermes 沿用各自的執行方式。

**指令可能修改或刪除檔案，影響範圍可能超出專案資料夾。** 設定在重啟後仍有效。要關閉時，改選「人工核准」並儲存，即可停止新增自動授權。已送達的授權無法追回，必要時請停止工作。移除後重新加入的專案會恢復人工核准。[適用範圍及驗收紀錄](docs/D7-acceptance.zh-TW.md)

## 在聊天室核准本機 Claude Code、Codex、Hermes 與 Antigravity 的操作

Claude 需要權限時，聊天室會顯示指令、目標檔案或工具參數。按「檢視操作內容」可展開長指令、寫入內容或修改前後的文字。

| 選項 | 效果 |
| --- | --- |
| 允許一次 | 執行這一筆操作。下次有權限請求時會再詢問。 |
| 拒絕 | Claude 收到拒絕結果，可以繼續回覆。 |
| 這次都允許 | 同一次執行後續送達的請求會自動核准。下一則訊息、交回 Claude 驗收、停止及服務重啟都會結束授權。 |

重新整理、切換專案或開第二個分頁，都能回到同一張待核准卡片。等待時也可以按「停止」。本機單人對話與自動交接中的 Claude 使用這個流程，包含延續既有 session 的情況。已在 Claude Code **2.1.153** 驗證。CLI 須支援雙向 stream JSON 與 stdio 核准回呼。Claude 先套用既有權限規則，需要詢問時才會顯示卡片。

本機 Codex 單人對話與自動交接使用 App Server，已在 CLI **0.177.4** 實測。Codex 以 `workspace-write` 沙盒啟動。核准指令前可核對完整內容，檔案修改可逐檔展開差異。「這次都允許」適用於該輪後續符合條件的操作。額外檔案與網路權限另以「允許本輪使用此權限」確認。新訊息或交接建立新的核准範圍。[D2 逐項驗收與截圖](docs/D2-acceptance.zh-TW.md)

本機 Hermes 單人對話與交接支援原生及 Docker 版 TUI gateway。核准前請核對實例名稱、工作目錄和操作原因。若容器內的路徑不同，卡片會同時列出本機目錄。可選「允許一次」或「拒絕」，部分請求也能選「這次都允許」。AgentRoom 只會逐筆回覆，不會將選擇存成 Hermes 的永久規則。[D3 驗收紀錄與版本限制](docs/D3-acceptance.zh-TW.md)

本機和 SSH 的 Antigravity 單人對話與交接使用 `agy acp --stdio`，已在 CLI **1.5.31** 實測。Antigravity 在 `default` 模式下套用既有規則，需要詢問時會在聊天室顯示指令、工作目錄或檔案變更。「這次都允許」只涵蓋該輪後續符合條件的指令、寫檔與編輯。AgentRoom 逐筆回覆，不建立永久規則。[D4 驗收紀錄與版本限制](docs/D4-acceptance.zh-TW.md)

送出前，請看送出鍵左邊的核准提示。它會跟著選取的 agent 或開頭的 `@暱稱` 切換。舊版 Hermes CLI 會略過指令核准。若撰寫訊息期間核准方式已變更，AgentRoom 會保留草稿，等你確認新提示後再送出。[D5 驗收紀錄與限制](docs/D5-acceptance.zh-TW.md)

本機多人改檔時，從輸入框上方的「在等你決定」清單**逐一核准寫入者**。先核對任務、工作目錄及起始版本。每次只允許該位 agent 在本輪工具限制內改檔，過程中不逐筆詢問。直接改檔會修改原專案。唯讀分析可繼續進行。自動交接與交回驗收各自判定權限，交給本機舊版 Hermes 時會先詢問是否啟動。[D6 驗收紀錄與限制](docs/D6-acceptance.zh-TW.md)

## 在本機專案使用自訂 CLI

**自訂 CLI 無法在聊天室逐筆核准。** 純文字和 JSON 事件流都只回傳輸出。CLI 可能依自身設定直接執行指令或修改檔案。測試前請核對執行檔、參數及工作目錄。暫存目錄只指定起始位置，CLI 仍有原本的檔案存取權。

1. 在執行 AgentRoom 的 Mac 開啟 **設定 → 自己加的夥伴 → 加一位**。輸入名字，指令填 `python3`，按「檢查」查看找到的位置。
2. 按兩次「新增參數」，依序填入 `-u` 和 [demo_text.py](examples/custom_agents/demo_text.py) 的完整路徑。路徑含空格也放在同一格。選「純文字（text）」。要試 JSON 事件流，改用 [demo_events.py](examples/custom_agents/demo_events.py) 並選「JSON 事件流（jsonl）」。
3. 切到「試跑」，輸入測試訊息，選暫存目錄或本機專案。確認畫面上的指令與工作目錄後按「試跑」。範例先顯示第一段，兩秒後顯示第二段與訊息。儲存前就能停止、重試。選用專案目錄時，CLI 可以操作該處的檔案。測試輸出獨立於聊天室。
4. 按「儲存」，返回以「這台 Mac」加入的專案，在輸入框下方選取 CLI 並送出訊息。每輪會逐項傳入參數，將該則訊息以 UTF-8 寫入 stdin。本機專案每次可選一個自訂 CLI。
5. 在同一份清單編輯、停用、重新啟用或移除 Agent，儲存後立即生效。停用後須重新啟用並儲存，才能開始新的對話或測試。進行中的對話會用原設定完成。移除後仍保留 CLI、腳本、歷史訊息及當時的顯示名稱。

設定存於 `~/Library/Application Support/AgentRoom/config.json` 的 `custom_agents`。手動加入的項目可直接編輯，省略 `enabled` 表示啟用。新項目會自動取得固定 ID。SSH 專案、多人分析、worktree 與自動交接使用內建 agent。

| 輸出格式 | CLI 的寫法 |
| --- | --- |
| `text` | 將回答寫到 stdout，每段寫完就 flush，讓聊天室立即顯示。完成後以退出碼 0 結束。[純文字腳本](examples/custom_agents/demo_text.py) |
| `jsonl` | 每行寫一個 JSON 物件。以 `{"type":"delta","text":"你好"}` 追加文字，最後送出 `{"type":"done"}` 並以退出碼 0 結束。失敗時送出 `{"type":"error","message":"原因"}`，診斷資訊寫入 stderr。[事件流腳本](examples/custom_agents/demo_events.py) |

若 `config.json` 有 JSON 語法錯誤，AgentRoom 會保留原檔，並在側欄顯示出錯的行與欄。修正該處後再開啟設定。若 CLI 在對話中執行失敗，聊天室會在回覆下方顯示原因，以及 CLI 寫到 stderr 的診斷資訊。即使背景子程序仍開著輸出管線，也能繼續送出下一則訊息。

## 讓 Claude 派工給 Codex

先確認專案所在的 Mac 已登入 Claude Code 和 Codex。在輸入框下方選 **Claude**，用一則訊息交代工作，例如：

> 請交給 Codex 修正這個失敗的測試並重跑。完成後，由你檢查 diff，告訴我這個修改有沒有解決原本的問題。

對話會依序顯示 Claude 的委派、Codex 的執行結果和 Claude 的驗收。展開「委派內容」就能看見 Codex 收到的工作。只要 AgentRoom.app 持續執行，關閉瀏覽器分頁也能繼續交接。途中按「停止」會取消後續步驟。想自己指定下一位時，直接點輸入框下方的 agent 名稱。

## 比較回覆與審查改檔

選「大家一起看」，從 Claude、Codex、Antigravity、Hermes 任選兩到四位回答同一個問題。每張回覆卡獨立串流、可個別停止，重新整理後會接回進度。

選「各做一版」，從 Claude、Codex、Antigravity、Hermes 選兩到四位，各自從同一個提交開一個 Git worktree。每張審查卡會先打開第一個改過的檔案，看過內容後再按「用這一版」或「不用，先備份起來」。合併若有衝突，可請一位可用的 agent 在新 worktree 提出修正版，由你確認後合併。審查卡也會保留放棄版本的找回指令。

Claude、Codex、Antigravity 和已綁定的 Hermes 都能接手工作。每則使用者訊息預設最多交接三次，交回驗收也計一次。可在設定調整，或按「停止整條交接」結束後續步驟。

## 第一次連 Mac mini

| 操作位置 | 要做的事 |
| --- | --- |
| Mac mini | 在「系統設定 → 一般 → 共享 → 遠端登入」允許你的帳號。裝好要在這台主機使用的 agent CLI。確認筆電可經區域網路或 Tailscale 連到它。 |
| 筆電的 AgentRoom | 按「加入資料夾 → 另一台電腦」，輸入 Mac mini 的短帳號與位址，例如 `alex@mac-mini.local`，再按「連線並設定」。 |
| 筆電自動開啟的終端機 | 核對 SSH 顯示的主機指紋，若出現密碼提示，輸入 Mac mini 的登入密碼。AgentRoom 會自動傳送檔案、設定專用金鑰並測試連線。 |

回到筆電選取 Mac mini 上的資料夾，就能讓 agent 在 mini 上執行並修改檔案。只有筆電需要開著 AgentRoom.app。若 Mac mini 先前已經配對，請在遠端資料夾選擇器按「重新配對」更新門衛。門衛或 CLI 不支援核准時，系統會保留草稿並暫停送出該位夥伴的單人任務（Claude Code、Codex、Antigravity 或 Hermes）。

**SSH · 多人工作**請先重新配對更新門衛。唯讀分析可直接開始。改檔前，核對每位寫入者的執行帳號、遠端目錄、任務及起始版本，再分別允許或拒絕。允許後只適用於該位夥伴這一輪，保留原有工具限制，過程中不再逐筆詢問。獨立副本由你審查合併，修正衝突需另行核准。沒有 Git 提交時，指定的寫入者會直接修改原檔。

**SSH · 遠端逐筆核准**適用於 Claude Code、Codex、Antigravity 和 Hermes 的單人對話與交接。既有主機請重新配對，安裝含 ACP 和 Hermes TUI gateway 模組的 v2 門衛。請先核對 SSH 目標、執行帳號、遠端目錄和工具參數。交接與交回驗收時各自重新核准。「這次都允許」不涵蓋 Claude 的 MCP 工具、Codex 的指定網路連線與額外權限，以及 Antigravity 無法辨識的工具。CLI 已允許的操作可能直接改檔。使用 Hermes 時，請核對 Profile、暱稱和工作目錄。舊專案若沒有同步路徑，Hermes 會在遠端暫存目錄工作。SSH 不沿用本機自動放行。連線中斷時，請先檢查遠端檔案再決定是否重送。[SSH 隔離測試與待驗收項目](docs/D8-acceptance.zh-TW.md)

## 管理 agent

| Agent | 可以怎麼調整 |
| --- | --- |
| Claude Code、Codex | 把滑鼠移到輸入框上方的 agent 上，就能選模型，再選該模型支援的推理強度。下一則訊息就會套用。 |
| Antigravity | 可選擇 Google 的 `agy` CLI 提供的 Gemini 模型。即使已安裝 Antigravity 桌面版，AgentRoom 仍需要這個 CLI。 |
| Hermes | 原生安裝和 Docker 實例可以並列。幫每個實例取暱稱後，輸入 `@暱稱` 就能點名。模型在 Hermes 裡更換，切回 AgentRoom 或在設定按「重新檢查夥伴」即可看到新模型。 |

- **一眼看狀態。** 夥伴坐在輸入框上方的桌邊。選中的會站起來，正在忙的抱著筆電，等你決定的會舉手，還沒登入的在睡覺，還沒安裝的只有剪影。滑鼠移上去可以快速切換模型與推理強度，也能切換目前專案使用的 Hermes 身分。
- **角色。** 前四位各有預設角色，可以在設定替換，同一個角色不會給兩位。
- **深色與淺色。** 用側欄下方的按鈕切換，也可以在設定打開跟隨系統。
- **設定。** 按側欄下方的「設定」，每個選項都有白話說明：逐一開關 agent（關閉的 agent 會離開桌邊，也不能收到訊息）、分機器設定模型、推理強度和 CLI 路徑、幫 Hermes 實例取暱稱或解除綁定、修改兩台機器的名稱與 SSH 配對、編輯 `path_map` 同步資料夾和 `extra_hosts`、調整久無輸出逾時、同步等待與交接字數上限，以及切換介面語言、預覽自動重新整理和原始輸出除錯紀錄。
- **兩台機器上的 Hermes。** 標成「筆電」的專案使用筆電自己的 Hermes，Mac mini 上的專案使用 mini 的 Hermes。設定頁會分開顯示兩台機器各自的 Hermes 狀態，所以筆電上的「未安裝」不會和 mini 上正常的 Hermes 混在一起。
- **使用多個 Hermes。** 開啟 Docker Desktop，再到設定按「重新檢查夥伴」。使用既有容器時，把專案資料夾掛入容器，讓 Hermes 能修改檔案。已有 `hermes-data` 資料卷和官方映像時也可直接使用。每個實例會分別記住自己的工作階段。
- **移除單一 Hermes。** 到「設定 → Hermes 的身分」按「請它離開」。之後選「請它回來」可繼續使用，選「永久移除」會從 AgentRoom 移除這筆記錄，重新檢查或重開 App 都會略過它。Hermes 安裝、Docker 資料和原有對話都會保留。
- **中斷 Mac mini 連線。** 從「加入資料夾」選「中斷另一台電腦的連線」。專案對話、主機原有的 SSH 金鑰授權和 Claude Code、Codex 等 CLI 的登入狀態都會保留。
- **執行權限。** Codex 使用 `workspace-write` 沙盒。本機和 SSH 的 Claude Code、Codex、Antigravity 與相容的 Hermes gateway 單人對話會在 CLI 要求核准時顯示卡片。本機舊版 Hermes CLI 可以直接執行命令。原生與 Docker Hermes gateway 依各實例的設定決定何時詢問，支援的本機請求會顯示在聊天室。請選擇你信任的專案。

![桌邊的夥伴：滑鼠移上去就能切換模型與推理強度](docs/images/sidebar-hover.png)

![設定：各 agent 的開關、角色與模型](docs/images/settings-agents.png)

你也可以貼上截圖、附加檔案、輸入 `/` 呼叫已安裝的技能，或在對話旁預覽專案網頁。Hermes profile、主機權限和其他操作請見[完整使用說明](docs/USAGE.zh-TW.md)。

## 授權條款

AgentRoom 採用 [MIT 授權條款](LICENSE)，著作權為 © 2026 JkitH。

Hermes Agent 同樣採用 MIT。若你散布 Hermes Agent 的分支或副本，依其維護者的規定，須使用自己的 Google Cloud OAuth 用戶端。詳見 [Hermes Agent 授權條款與憑證說明](https://github.com/NousResearch/hermes-agent/blob/main/LICENSE)。
