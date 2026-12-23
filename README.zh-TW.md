# AgentRoom

**[下載 Mac 版（.dmg）](https://github.com/JkitH/AgentRoom/releases/latest/download/AgentRoom-universal.dmg)** · macOS 13 以上 · Apple Silicon 與 Intel 通用 · [版本說明](https://github.com/JkitH/AgentRoom/releases/latest) · [SHA-256 校驗檔](https://github.com/JkitH/AgentRoom/releases/latest/download/AgentRoom-universal.dmg.sha256)

[English](README.md) · **繁體中文** · [快速開始](#第一次在這台-mac-使用) · [SSH 配對](#第一次連-mac-mini) · [開發計畫](ROADMAP.md)

AgentRoom 是一款 Mac App，讓你在同一段專案對話裡使用 **Claude Code、Codex、Antigravity 和 Hermes**。你可以讓 Claude 派工給 Codex 再接回驗收，也可以請幾位夥伴同時回答，或各自在獨立的 Git worktree 試做一版。

專案可以放在這台 Mac，也可以透過 SSH 連到另一台 Mac。第一次使用，只要一個本機資料夾和一位夥伴就能開始。

![在「週末市集」專案中選取 Claude，準備請它把結帳測試交給 Codex 修正，再接回來檢查](docs/images/agentroom-zh-TW.png)

## 第一次在這台 Mac 使用

DMG 版內建 Python 和 Git，在這台 Mac 使用「**各做一版**」不必另裝 Git、Python 或 Xcode 命令列工具。這個版本使用臨時簽章，尚未經 Apple 公證。

1. 打開 [AgentRoom-universal.dmg](https://github.com/JkitH/AgentRoom/releases/latest/download/AgentRoom-universal.dmg)，將 AgentRoom 拖到「應用程式」，再退出磁碟映像檔。
2. 在專案所在的 Mac 安裝夥伴的命令列工具（CLI）。單人對話只需一位，「各做一版」至少需要兩位。從「應用程式」開啟 AgentRoom。
3. 在歡迎視窗登入夥伴並選擇資料夾。若已略過教學，從側欄選「加入資料夾 → 這台 Mac」。之後也能從「設定 → 重看新手教學」重新開始。
4. 在輸入框上方選一位夥伴，送出「請執行 `pwd` 並告訴我結果」，確認回覆中的路徑是剛選的資料夾。

**開啟與結束**　開啟已安裝的 AgentRoom 即可啟動服務，也能用這台 Mac 的 Safari 或 Chrome 開啟 [AgentRoom 本機網頁](http://127.0.0.1:8790/)。若 8790 埠被占用，可在 `~/Library/Application Support/AgentRoom/port` 查看實際埠號。關閉視窗後服務會繼續執行。按 **⌘Q** 會結束服務並停止進行中的工作。

**切換語言**　App 和瀏覽器各自依首選語言顯示繁體中文、簡體中文或英文。其他語言預設顯示英文。歡迎視窗右上角只列出可切換的語言。想換成英文就按 **EN**，也可以到「設定 → 外觀與語言」選擇，或[直接開啟英文本機網頁](http://127.0.0.1:8790/?lang=en)。App 和各瀏覽器會分別記住選擇，切換時保留教學進度及草稿。

**更新已安裝的 App**　先等工作完成，再按 **⌘Q** 結束。把新 DMG 裡的 App 拖到原來的位置取代舊版。從原始碼安裝的預設位置是 `~/Applications`，也可以更新原始碼後再執行一次安裝程式。專案清單、設定和對話另存於 `~/Library/Application Support/AgentRoom/`。

<details>
<summary>從原始碼安裝或自行製作 DMG</summary>

[下載原始碼 ZIP](https://github.com/JkitH/AgentRoom/archive/refs/heads/main.zip) 並解壓縮，或用 Finder 打開專案副本。雙擊 [安裝 AgentRoom.command](安裝%20AgentRoom.command)。若 macOS 詢問是否安裝命令列工具，按「安裝」。等 AgentRoom 自動開啟後再關閉終端機。

要自行製作通用版 DMG，可在開發用 Mac 的專案根目錄執行 `./mac/build.sh --dmg`。腳本會下載並核對兩種架構的 [CPython 發行檔](https://github.com/astral-sh/python-build-standalone) 和 [Git 原始碼](https://www.kernel.org/pub/software/scm/git/)，編譯 Git，再將 DMG 和 SHA-256 校驗檔放進 `dist/`。執行 `./tests/check_mac_bundle.sh` 可測試暫存副本。兩個指令都會保留已安裝的 App。

</details>

## 選擇工作方式

點開輸入框上方的「一位回答」選單。每個專案一次處理一則需求，同一則需求可交給多位夥伴一起做。

| 模式 | 使用方式 |
| --- | --- |
| **一位回答** | 點選一位夥伴，或在訊息開頭輸入 `@暱稱`。若點名多人，先核對分工預覽，再確認是否只為這次訊息分派。下一則訊息可換人接手，沿用同一段對話。 |
| **大家一起看** | 請兩到四位內建夥伴唯讀分析同一個問題。每位的回覆會分別顯示，可單獨停止，重新整理也能接回進度。 |
| **團隊協作** | 選擇 2 至 8 位可唯讀工作的內建夥伴。自行指派工作，或授權一位或多位 PM 提案、協商。點聊天室的「會議日誌」可回看過程。 |
| **各做一版** | 請兩到四位內建夥伴從資料夾現在的內容開始，各改自己的一份。看過之後再挑一份用。 |

你也可以貼上截圖、附加檔案、輸入 `/` 呼叫已安裝的技能，或在對話旁開啟「預覽」。

### 一句話分派給好幾位

在每件事前面寫上 `@` 和名字。輸入 `@` 會跳出名單可選。

> 手機結帳一直失敗。@hermes 整理大家回報的問題 @antigravity 設計更簡單的流程 @claude 把程式改好

點名不會切換你選的模式。確認分派後，這次訊息才會依序送出。取消會保留草稿。輸入框上方會列出每位的工作，並可替每位內建夥伴選「只看」或「可以改檔案」。在多人模式下，一開始都是「只看」。第一個名字之前的文字，每位都會看到。

夥伴依序進行，做完的結果交給下一位。有一位出錯、沒有回覆或被你停止，後面的就不會開始。原本的核准設定照樣有效。名字對不上時，要先選一位夥伴或當成一般文字才能送出。想讓大家回答同一個問題，把名字都寫在最前面，例如 `@claude @antigravity 看一下這份計畫`。

### 指派工作和回看會議

選「團隊協作」，為成員分別勾選「指揮」、「實作」和「可以改檔案」。例如讓 Claude 專職當 PM，就勾選「指揮」並取消「實作」。要它也參與工作就兩者都勾。指揮權預設只限這次任務。即使記住角色，仍要每次重新授權改檔。改檔會直接作用於原專案，CLI 提出權限要求時由你逐項核准。

- 沒有 PM 時，只有你填寫工作的人會執行。若沒有填寫工作，每位實作者都會收到共同目標。一般成員可以詢問、給建議，沒有指揮權。
- 有 PM 時，你指定的工作會保留。PM 只能提議自己承接或交給授權範圍內的成員。多位 PM 同時提案、表決，衝突的分工會列成備選方案。預設要你確認第一份計畫，僵局也會請你裁決。確認後依序執行。
- 計畫中的「等待完成」列出前置工作。若工作互相等待或缺少前置工作，該方案無法執行。PM 回覆格式錯誤時，只請該 PM 重答一次，不重新執行改檔。
- 本機交接時，若成員回報改檔衝突，或後一位修改先前改過的行，會暫停後續工作。請在會議日誌核對檔案，選擇保留目前版本或重新指派。若修改已寫入，日誌會列出可用的交接前副本位置，系統不會自動還原。
- 系統只追蹤本機編輯工具回報的專案內一般檔案，每檔最多 1 MiB，每輪最多 128 個檔案、共 8 MiB。遠端、符號連結和未回報路徑的指令可能無法比對。分散在多處的修改會合併成一段檢查，偶爾會要求額外確認。
- 點選聊天室中的會議卡，可以插話、暫停、裁決，或在工作中召開臨時會議。撤銷指揮權會停止任務並清除已記住的團隊授權，已完成的工作會保留。
- 任務結束後，點會議卡或右上方的「會議日誌」。可按場次篩選，點選統計數字跳到對應紀錄。開新對話時，日誌會隨原對話封存。

舊版 API 呼叫端如需自動接力，必須在該次單人 `/send` 請求明確指定 `allow_handoff: true`。設定中的接力上限只適用於這種授權，設成 0 可停用。

### 審查不同版本

DMG 版會用內建 Git 處理本機專案。從原始碼安裝或透過 SSH 操作時，專案所在的 Mac 需要 Git 2.38 以上。每一版都從資料夾現在的內容開始，還沒提交的變更也包含在內。每位動手前都會先問你，按「可以，開始改」後，這一次改檔案就不再逐一詢問。

- 按「用這一版」把改動放進資料夾，或按「不用，先備份起來」保留備份。卡片會列出找回版本的指令。
- 按「用這一版」時，若有還沒提交的變更，包含等待期間新增的檔案，改動會直接疊上去，不會替你暫存或提交。兩邊改到同一段時，資料夾會保持原樣。
- 合併有衝突時，可另外請一位夥伴在新的 worktree 提出修正版。它動手前會再問你一次，做完再由你決定要不要用。
- 資料夾還沒有 Git 提交時，可按「存一份，開始」，也可以只讓 Claude 或 Codex 其中一位動手，其他夥伴只能看。**只讓一位動手時，會直接改你的檔案。**

## 操作核准

每個資料夾一開始都是「一律詢問」，送出鍵旁會顯示目前的設定。只有夥伴的 CLI 要求授權時才會出現卡片，CLI 已允許的操作可能直接執行。看過指令或檔案變更後，可選「允許一次」或「拒絕」。若有「這次都允許」，效力只到本輪結束。交接和交回驗收都會重新判定權限。

若信任某個本機資料夾，按送出鍵旁的「一律詢問」，或到「設定 → 要不要先問你」，改選「自動」或「一律同意」並確認。從下一則訊息起生效，做過的事會記在對話裡。「自動」遇到額外權限、Claude 的 MCP 工具這類比較少見的動作仍會問你；「一律同意」則全部直接做。讓大家各做一版之前，以及團隊協作中的權限請求，兩種都會逐一詢問。另一台電腦上的資料夾不能這樣設定。

**指令可能修改或刪除專案外的檔案。** 設定會在重新啟動後保留。隨時可以改回「一律詢問」。已經同意的動作無法追回，必要時請停止工作。

<details>
<summary>各夥伴的設定，以及哪些事可以不用問</summary>

只有同時提供「允許一次」和「這次都允許」的請求才符合條件。AgentRoom 會逐筆回覆「允許一次」。

| 夥伴 | 設定與行為 | 可以不用問的操作 |
| --- | --- | --- |
| [Claude Code](docs/D1-acceptance.zh-TW.md) | 滑鼠移到 Claude 上可選模型與推理強度。核准卡需要雙向 stream JSON 和 stdio 核准回呼。實測版本為 2.1.153。 | `Read`、`Write`、`Edit`、`Bash`。 |
| [Codex](docs/D2-acceptance.zh-TW.md) | 可選模型與推理強度。Codex App Server 使用 `workspace-write` 沙盒。指定網路連線與額外權限需另外核對。實測版本為 0.177.4。 | 一般指令和檔案變更。 |
| [Antigravity](docs/D4-acceptance.zh-TW.md) | 即使有桌面版，也需要 Google 的 `agy` CLI。可選 Gemini 模型，單人對話透過 `agy acp --stdio` 使用預設權限模式。實測版本為 1.5.31。 | 可辨識的 `run_command`、`write_file`、`edit_file`。 |
| [Hermes](docs/D3-acceptance.zh-TW.md) | 原生與 Docker TUI gateway 依各實例的規則詢問。核准前請核對身分和工作目錄。Hermes 1.0 起和其他夥伴一起工作時，可以讀檔、搜尋和改檔，但不能執行指令，副本以外的修改會被 AgentRoom 拒絕。本機舊版 Hermes CLI 會略過逐筆指令核准。 | gateway 支援本輪核准的一般指令。 |

在「設定 → Hermes 的身分」可幫各實例取暱稱。使用既有 Docker 容器時，請掛入專案資料夾。模型需在 Hermes 裡更換，回到 AgentRoom 後按「重新檢查夥伴」。解除綁定會保留檔案與過往對話。

[模型選單截圖](docs/images/sidebar-hover.png) · [設定頁截圖](docs/images/settings-agents.png) · [核准提示](docs/D5-acceptance.zh-TW.md) · [多人核准](docs/D6-acceptance.zh-TW.md) · [專案權限](docs/D7-acceptance.zh-TW.md)

</details>

## 第一次連 Mac mini

只需在你操作的 Mac 安裝 AgentRoom.app。四位內建夥伴都能在遠端 Mac 執行，單人對話和交接都支援在聊天室核准操作。

1. 在 Mac mini 的「系統設定 → 一般 → 共享 → 遠端登入」允許你的帳號。裝好命令列工具和需要的 agent CLI，確認兩台 Mac 可經區域網路或 Tailscale 連線。
2. 在 AgentRoom 選「加入資料夾 → 另一台電腦」，輸入帳號與位址，例如 `alex@mac-mini.local`，再按「連線並設定」。
3. 在自動開啟的終端機核對主機指紋。若出現密碼提示，輸入 Mac mini 的登入密碼。AgentRoom 會設定專用 SSH 金鑰並安裝遠端門衛。回到資料夾選擇器，選取遠端專案。

**更新遠端 Mac**　遠端不必安裝 AgentRoom。App 更新後，會透過你的 SSH 登入自動更新遠端門衛。若 SSH 需要密碼，請在遠端資料夾選擇器按「重新連線」並登入一次。核准前請核對主機、帳號、專案和工作目錄。斷線後先檢查遠端檔案再決定是否重送。中斷主機連線會保留專案對話、SSH 金鑰授權和 CLI 登入狀態。

SSH 讓夥伴處理遠端檔案。網頁服務仍只接受本機連線。測試範圍詳見[同一台 Mac 的 OpenSSH 回環測試及外部主機待驗收項目](docs/D8-acceptance.zh-TW.md)。

## 在本機專案使用自訂 CLI

自訂夥伴只支援本機單人對話。**自訂 CLI 可能直接執行指令或修改檔案，聊天室不會顯示核准卡。** 選暫存資料夾試跑只會改變工作目錄，CLI 仍有原本的檔案存取權。

1. 到「設定 → 自己加的夥伴 → 加一位」。輸入名字，指令填 `python3`，按「檢查」。
2. 新增兩個參數，第一格填 `-u`，第二格填下方其中一個範例的完整路徑。路徑含空格也放在同一格。選擇對應的輸出格式。
3. 切到「試跑」，輸入訊息並選暫存資料夾。核對指令和目錄後執行。畫面會先顯示工作目錄和第一段，兩秒後顯示第二段與你輸入的訊息。確認結果再按「儲存」。回到本機專案即可選取新夥伴。

| 輸出格式 | CLI 的寫法 |
| --- | --- |
| [純文字（text）](examples/custom_agents/demo_text.py) | 將回答寫到 stdout，每段寫完就 flush。完成後以退出碼 0 結束。 |
| [JSON 事件流（jsonl）](examples/custom_agents/demo_events.py) | 每行寫一個 JSON 物件。以 `{"type":"delta","text":"你好"}` 追加文字，最後送出 `{"type":"done"}` 並以退出碼 0 結束。失敗時送出 `{"type":"error","message":"原因"}`。 |

每輪訊息會以 UTF-8 傳到 stdin。診斷資訊請寫到 stderr。設定存於 `~/Library/Application Support/AgentRoom/config.json` 的 `custom_agents`。移除自訂夥伴後，執行檔和過往對話都會保留。

## 更多文件

[繁體中文操作指南](docs/USAGE.zh-TW.md) · [简体中文操作指南](docs/USAGE.zh-CN.md) · [開發計畫](ROADMAP.md)

## 授權條款

AgentRoom 採用 [MIT 授權條款](LICENSE)，著作權為 © 2026 JkitH。

DMG 隨附獨立執行的 Git 命令列工具，其 GPLv2 授權、對應的原始碼封存檔和建置腳本位於 `AgentRoom.app/Contents/Resources/Git/`。Python 和第三方授權聲明位於 `Contents/Resources/Python/`。

Hermes Agent 同樣採用 MIT。若你散布 Hermes Agent 的分支或副本，依其維護者的規定，須使用自己的 Google Cloud OAuth 用戶端。詳見 [Hermes Agent 授權條款與憑證說明](https://github.com/NousResearch/hermes-agent/blob/main/LICENSE)。
