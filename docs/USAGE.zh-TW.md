# AgentRoom 使用說明（本機專案與 SSH 主機）

> 服務在筆電上執行。首次使用請在 Finder 雙擊 [安裝 AgentRoom.command](../安裝%20AgentRoom.command)，安裝完成會自動打開 App。Safari 和 Chrome 也可以開啟 [本機網頁](http://127.0.0.1:8790/)。「筆電」是你手上那台、「主機」是透過 SSH 連線的遠端 Mac；兩個名字都可以在左下角「機器名稱」改成你喜歡的。開源後的方向見 [ROADMAP.md](../ROADMAP.md)。

一個專案資料夾 = 一段對話。對話中隨時可以換 Claude / Hermes / Gemini / Codex 接手；
換人時，新的 agent 會拿到「它不在時發生的事」，不用從頭講。

## 誰在哪台跑

新加入的本機專案使用筆電上的 CLI，包括 Hermes。瀏覽器的本機資料夾選擇器和 SSH 門衛共用家目錄與敏感資料夾的檢查。既有專案保留原 ID、對話及執行方式。下表是既有雙機專案的配置。


| | 在哪裡跑 | 用誰的登入 / 設定 |
|---|---|---|
| App + 服務 | 筆電（`~/Applications/AgentRoom.app`） | — |
| Claude | 筆電 | 筆電上 `claude` 的訂閱帳號 |
| Codex | 筆電 | 筆電上 Codex CLI 登入的帳號 |
| Gemini | 筆電 | 筆電上 `agy`（Antigravity CLI）的 Google 帳號 |
| Hermes | 主機 | 主機的 `~/.hermes`（預設 profile） |

專案資料夾在主機上（清單裡標「主機」）時，四個 agent 都在主機上跑，改的就是主機上的檔案，
用主機自己的 Claude / Gemini 登入（見「主機上的專案」）。

## 怎麼用

- 打開 AgentRoom.app（服務跟著 App 開；關視窗不會停，⌘Q 才停）
- 按「＋ 加入專案資料夾」選「這台 Mac」或「遠端主機（SSH）」。側欄的機器名稱標示資料夾在哪裡。
- 選「這台 Mac」時，桌面 App 會開原生選擇器，Safari 或 Chrome 會開網頁資料夾選擇器。即使已設定 SSH，每個新本機專案仍使用本機的 CLI。
- 第一次選 SSH 時，先在 Mac mini 開啟「遠端登入」。在筆電填入 Mac mini 的帳號和位址，按「連線並設定」，依自動開啟的終端機提示登入。網頁會在配對成功後顯示遠端資料夾。
- 輸入框底列的 Claude｜Hermes｜Gemini｜Codex 選誰回答（⌘1 到 ⌘4），或訊息開頭打 `@hermes`；輸入框和送出鍵跟著換成那個 agent 的顏色。工作中送出鍵變成「停止 <agent>」
- 「停止」中止工作中的 agent；「新對話」封存目前對話、四個 agent 都從頭開始
- Claude 和 Codex 登入後，在左側各自的模型選單調整模型，再按「推理強度」選該模型支援的等級。設定從下一則訊息生效，各台 Mac 分別記住你的選擇。Claude 提供 Ultracode 時，可以在同一處開關。
- 左側支援選擇模型的 agent 會顯示選單，每則回覆下方會標出是哪個模型回的：
  - Claude 和 Codex 的模型清單由專案所在 Mac 的 CLI 提供，也可以選「使用 CLI 預設」。
  - Gemini：`agy` 提供的 Gemini 模型
  - Hermes（「預設」=主機設定的主模型），三組，清單由主機門衛即時整理：
    - `Ollama · …`：Hermes 平常用的 Ollama 雲端模型（Hermes 自己的快取）
    - `主機本機 · …（GB）`：oMLX 能跑的模型（可用 `AGENTROOM_HIDE_MODELS` 隱藏特定模型）。
      第一次用會載入到主機記憶體（括號是大小），閒置 5 分鐘 oMLX 自動卸載
    - `Anthropic 付費 · …`：5 代以後的 Claude，照 Hermes 自己的 Anthropic 金鑰計費
    Hermes 一段對話開始後模型就固定，所以換模型時 AgentRoom 會替它開新的一段，並把之前的對話交接過去
    （只影響 AgentRoom 叫的 Hermes，不改主機上 Hermes 自己的設定）
- **Hermes 用哪個 agent（profile）**：左側 Hermes 下面那顆按鈕，每個專案各自記住
  - 清單是主機上 Hermes 的 profile（`hermes profile list`），每個有自己的記憶、人設（SOUL.md）、skills 和對話紀錄，
    在主機上調哪個 profile，AgentRoom 叫到的就是調好的那個。按鈕上直接寫「agent（該 agent 的主模型）」，
    例如 `主機（deepseek-v4.1-flash）`；展開後每列是說明（`hermes profile describe`）+ 它跑哪個模型
  - 「主機」=主機上 Hermes 沒指定時用的那個 profile（`hermes profile use` 設定的）
  - 說明裡寫「never user-facing」的 profile（Hermes 內部用的沙盒）不列出
  - 存在 `projects.json` 的 `hermes_profile`，按「新對話」不會重設；沒開專案時按鈕只能看不能改
  - 換 profile 後，下一則訊息會在那個 profile 開新的一段，並把之前的對話交接過去（session 存在各 profile 自己的 state.db，不能跨 profile 接續）
  - 回覆上方和你的訊息旁會標出是哪個 profile；`/` 的 skill 清單也換成那個 profile 自己的 skills
  - Hermes 的模型跟著 agent 走（各 profile 自己設定的主模型），選單裡不再統一改模型。
    真要全部 agent 都硬指定同一個模型，改 `config.json` 的 `agents.hermes.model`（格式 `provider/model`）
  - Skills 安裝視窗仍只裝到預設 profile（`~/.hermes/skills`）
- agent 啟動後 2 分鐘都沒有任何輸出，會自動停掉並在對話裡說明（`config.json` 的 `first_output_seconds`）

## 主機上的專案

- 瀏覽器只列主機家目錄裡的資料夾。上方捷徑：GitHub（同步到筆電）、projects、apps、家目錄；
  也可以在裡面「新資料夾」直接建一個新專案
- 選在 `~/Documents/GitHub` 裡 → Resilio 會同步到筆電，筆電上也能直接開來改；
  其他地方 → 只在主機上（點標題的路徑會說筆電上沒有副本）
- 不能當專案的：家目錄本身、`Library`、家目錄裡放設定和金鑰的隱藏資料夾，以及任何包含金鑰檔的資料夾
  （例外開放：程式資料夾 `~/.hermes/skills`、`plugins`、`scripts`、`hooks`）
- 四個 agent 都由主機門衛啟動，權限跟筆電上一樣（見「權限」），指令列寫死在門衛裡，筆電只能選 agent、資料夾和模型
- 附件存到主機上專案的 `.agentroom/files/`；畫面上的圖片經門衛讀回來（附件快取一天）
- 預覽（右上「預覽」）：有筆電副本就讀副本；只在主機上的專案，經門衛的 `view` 即時讀主機上的檔案
  （網頁、圖片、程式碼都能看，資料夾會列清單；隱藏檔不給看，單檔上限 40 MB）
- 不用等同步：四個 agent 在同一台機器上

**第一次要在主機上登入 Claude 和 Gemini**（左下角各有一行「主機上：…」，未登入時有「主機登入」按鈕）：
按下去 AgentRoom 會跳出登入視窗，並在筆電的瀏覽器打開登入網頁；登入後把網頁顯示的**授權碼**貼回視窗、按「完成登入」。
不用終端機，也不用主機的密碼。背後是門衛在主機上開一個背景小程式跑登入（十分鐘沒貼授權碼就自動取消；按 × 會取消；視窗不見了再按一次「主機登入」會接回同一次登入，手上的授權碼照樣能用）。
主機的鑰匙圈在 SSH 連線裡是鎖住的，所以：

- Claude 用 `claude setup-token` 拿一年期的訂閱 token，存在主機 `~/.agentroom-remote/claude-token`（只有自己能讀），門衛叫 Claude 時帶給它
- Gemini 跑 `agy` 的 Google 登入，`agy` 在 SSH 裡會改把登入存成自己的檔案
- 登入中的暫存檔在主機 `~/.agentroom-remote/login/`（只有自己能讀，完成或取消就刪）
- 備用：在主機上直接跑 `~/.agentroom-remote/login.sh claude|gemini`（`remote/host_login.sh`）也可以登入

## Mac 原生功能

- **通知**：agent 做完（或出錯、被中止）而你沒在看那個專案時，跳系統通知；點通知直接打開那個專案。
  第一次開會問「允許通知」。你正看著那個專案就不跳
- **Dock 數字**：AgentRoom 不在前景時進來的回覆數，切回來就清掉
- **選單列小圖示**：四個點；有 agent 在工作時它那顆會亮著閃，其他變淡。點開看每個專案誰在工作、做多久，點一下直接打開；
  也有「登入時自動開啟」和「結束」
- **Dock 右鍵選單**：同一份專案清單
- 這些都靠 App 每 2 秒問一次服務的 `/api/activity`（只在本機）

## 圖片和檔案

- 輸入框左邊的迴紋針選檔，或直接 ⌘V 貼上截圖、把檔案拖進視窗；可以只附檔不打字
- 檔案存在專案資料夾的 `.agentroom/files/`（裡面有 `.gitignore`，不會進 git）。
  放這裡是因為四個 agent 都打得開：Claude、Gemini、Codex 在筆電上直接讀，Hermes 讀主機上同步過去的那一份
- agent 收到的是檔案路徑，自己打開看：Claude 用 Read（圖片、PDF 都行），Gemini 用它的讀檔工具，
  Hermes 用 vision_analyze（主機設定的看圖模型）
- iPhone 照片（HEIC）、TIFF、BMP 上傳時自動轉成 JPG；單檔上限 40 MB
- 之後換別的 agent 接手，它也知道前面附過哪些檔案，需要時會自己去開
- 訊息裡的圖點一下放大；agent 回覆裡用 `![說明](圖片路徑)` 指到專案裡的圖，會直接顯示
- 專案不在同步資料夾時，Hermes 看不到附件（會被告知請別人轉述）

## Skills

左下角「Skills」打開安裝視窗：

- **來源**（貼在輸入框按「讀取」，或「選檔案…」，或把檔案拖進視窗）：
  - GitHub：整個 repo（`github.com/owner/repo`，會列出裡面所有 skill 讓你勾）、子資料夾（`…/tree/main/skills/pdf`）或 SKILL.md 連結
  - 任何 `.zip` / `.skill` / `.tar.gz` 的網址或檔案
  - 專案裡的資料夾（相對路徑，例如 `skills/my-skill`），或筆電上的完整路徑
- 讀取後先列出找到的 skill（名稱、說明、檔案數），有程式檔、SKILL.md 超過 5000 字（Hermes 壓縮上下文時會把它略掉）會標黃字提醒；確認後才寫入
- **裝給誰**（可複選，會記住上次的選擇）：

  | | 位置 |
  |---|---|
  | Claude · 筆電 | `~/.claude/skills/<名稱>/` |
  | Gemini · 筆電 | `~/.gemini/config/skills/<名稱>/`（agy 的全域 skill） |
  | Hermes · 主機 | 主機 `~/.hermes/skills/<分類>/<名稱>/`（分類預設取 SKILL.md 裡的 category，沒有就 `agentroom`） |
  | Claude / Gemini · 主機 | 主機上同樣的位置，給主機上的專案用 |

- 「已安裝」分頁列出每個位置現有的 skill，可以移除
- **不會直接刪任何東西**：同名的舊版、被移除的 skill 都移到備份資料夾——筆電是 `~/Library/Application Support/AgentRoom/skill-backups/`，主機是 `~/.agentroom-remote/skill-backups/`
- AgentRoom 裝的 skill 裡會多一個 `.agentroom-skill.json`，記錄來源網址和安裝時間
- 每一輪都是新啟動的 CLI，所以裝好後下一輪對話就會用到
- **在對話裡用**：平常講需求 agent 會自己挑 skill；要指定就在輸入框開頭打 `/`，會跳出目前選的 agent 能用的 skill
  （上下鍵選、Enter／Tab 插入、Esc 關閉，可以接著打字過濾），例如 `/pdf 把附件合併成一份`
  - 清單依 agent 和專案而定：Hermes 列主機的；主機上的專案列主機的 Claude／Gemini；另外會列專案裡的 skill
    （Claude 的 `.claude/skills/`、Gemini 的 `.agents/skills/`，標「專案」，同名時優先）
  - 送出時 AgentRoom 會把 `/名稱` 換成一段明確的指示（「這一輪請使用這個 skill，先讀 <SKILL.md 路徑>」）再交給 agent，
    因為訊息通常包在交接說明裡，不能靠 CLI 自己的斜線指令；對話裡照樣顯示你打的 `/名稱`
  - 不是 skill 的 `/xxx` 原樣送出
  - Claude 也會列出 Claude App 從 claude.ai 同步下來的 skill（`~/.claude/skills/synced/…`，標「Claude App」，排在後面；要增刪請到 claude.ai，AgentRoom 不動它們）
-主機的部分經門衛（`skills` / `skill-install` / `skill-remove`），共用的檢查在 `server/skillpack.py`

## 瀏覽器預覽

- 標題列右邊「預覽」（⌘P）在右側打開預覽面板；網址列可以輸入：
  - 專案裡的網頁：`index.html`、`web/`、`docs/a.html`（下拉會列出專案裡的 HTML 檔）
  - 開發伺服器：`localhost:5173`、`http://127.0.0.1:3000`（agent 在對話裡提過的也會列在下拉）
  - 一般網址：`example.com`
- 內開／外開：面板裡直接看；「外開」用預設瀏覽器打開同一個網址；「⤢」放大到整個視窗；「桌面／手機」切換 390px 手機寬度；左邊緣可拖曳調寬
- agent 回覆完會自動重新整理預覽（可關）
- 對話裡的 `xxx.html`、localhost 連結點一下就在預覽裡開；⌘＋點一下改用瀏覽器開
- 專案檔案由服務的另一個埠 `8791`（`AGENTROOM_PREVIEW_PORT`）提供，跟 AgentRoom 畫面不同來源，
  被預覽的網頁拿不到 AgentRoom 的鑰匙、也呼叫不到 `/api`；隱藏檔（`.env`、`.git`、`.agentroom`…）一律不給
-主機上的專案：用筆電上的同步副本；只在主機上的資料夾只能輸入網址預覽
- 有些網站不允許被內嵌（畫面空白），按「外開」

## Hermes 怎麼碰到筆電上的檔案

`~/Documents/GitHub` 兩台用 Resilio Sync 同步。專案在這裡面時，Hermes 直接改主機那一份：

1. 輪到 Hermes：先等筆電上的變更同步到主機（畫面會出現「同步」）
2. Hermes 在主機的同一個資料夾工作
3. 做完：等它的變更同步回筆電，才換下一個 agent

最多各等 90 秒（`config.json` 的 `sync_wait_seconds`），逾時會在對話裡標紅提醒。
比對時略過 `.git`、`node_modules`、`.venv` 等大資料夾。

專案不在同步資料夾 → Hermes 按鈕顯示「只聊天」，它只看對話、不碰檔案。
剛建立的新資料夾還沒出現在主機上時，會先等它同步過去；等不到就直接說明，不會叫 Hermes。

更新 App 後，可在遠端資料夾選擇器按「重新配對」更新 Mac mini 的門衛。

## 筆電連主機的鑰匙

- 筆電：`~/.ssh/agentroom_host`（AgentRoom 專用）
- 主機：`~/.ssh/authorized_keys` 裡這把鑰匙限定只能從配對時 Mac mini 看到的筆電 IP 登入，
  而且登入後只能執行 `~/.agentroom-remote/gate.py`：叫四個 agent、列可選模型和登入狀態、在主機上登入 Claude / Gemini、瀏覽 / 建立專案資料夾、
  存取專案附件、比對資料夾、停止，其他一律拒絕
  （紀錄在 `~/.agentroom-remote/gate.log`）
- 收回權限：在主機 `authorized_keys` 移除對應筆電公鑰且指定 `~/.agentroom-remote/gate.py` 的那一行

## 思考強度

Claude、Gemini 預設用 `--effort high`（CLI 背景模式原本的預設比各家 App 輕，回答快但淺）。
要改就在 `config.json` 的 `agents.claude` / `agents.gemini` 加 `"effort": "xhigh"`（low|medium|high|xhigh|max）。
Gemini 的模型名稱若已帶強度（如 `gemini-4-hydrogen-high`），就以模型為準，不另加 `--effort`。

## 權限

Codex 在專案的 workspace-write 沙盒中執行。其餘三個 agent 使用下列權限。⚠️ agent 可以在你的電腦上執行任何指令，只在你信任的專案使用。開源版會改成預設要核准，見 ROADMAP。

- Claude：`bypassPermissions`，所有工具和指令都不需核准
- Hermes：帶 `HERMES_YOLO_MODE=1` 啟動，跳過危險指令核准
- Gemini：`--dangerously-skip-permissions`，所有指令自動核准（放行清單只留作備援）
- 上述 Claude、Hermes、Gemini 的執行權限由各自的 CLI 控制。

## 檔案

- `server/agentroom.py` 服務（Python 內建模組）、`server/adapters.py` 各 agent 的呼叫方式、`server/syncstate.py` 同步比對、`server/skillpack.py` skill 的讀取／安裝（筆電和主機門衛共用）
- `web/` 畫面（App 載入隨安裝版本打包的檔案）
- `mac/` App（`mac/build.sh` 重編並裝到 `~/Applications`；編譯產物放 `~/Library/Caches/AgentRoom-build`，不進同步資料夾）
- `remote/host_gate.py`主機門衛、`remote/host_login.sh`主機備用登入腳本、`remote/setup_host.sh` 在主機安裝這些並授權鑰匙
-筆電資料：`~/Library/Application Support/AgentRoom/`（`projects.json`、`rooms/<id>/chat.jsonl`、`config.json`）
-筆電紀錄：`~/Library/Logs/AgentRoom/service.log`

## 安裝（筆電）

用 Finder 雙擊 [安裝 AgentRoom.command](../安裝%20AgentRoom.command)。若系統要求安裝命令列工具，按「安裝」並等待。安裝工具會把服務、網頁與配對用的檔案一起放入 `~/Applications/AgentRoom.app`，然後開啟 App。下次直接打開 App 即可。

使用 Mac mini 時，在筆電網頁完成[首次配對](../README.md#第一次連-mac-mini)。Mac mini 只需開放 SSH，並備妥執行專案所需的 agent。配對需要 macOS 命令列工具提供的 Python，若缺少會提示安裝。

第一次打開 App，macOS 會問「AgentRoom 想取用文件檔案夾」→ 允許。
沒按之前，agent 會停在啟動前（2 分鐘後自動停掉並提示）。

App 用一把固定的本機簽章（`mac/signing.sh` 建立，放在獨立的
`~/Library/Keychains/agentroom-signing.keychain-db`），所以之後重編不會再問。
這把簽章只用來簽 AgentRoom，不被信任做別的事。

App 關掉省電休眠（App Nap），每 10 秒檢查服務，掛掉會在幾秒內自動重開。

## 之後：iPhone

服務目前只聽筆電本機，而且 App 要開著。iPhone 版要另外決定服務常駐在哪台、怎麼經 Tailscale 連進來。
手機版排版已做好（`web/`）。
