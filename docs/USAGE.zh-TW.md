# AgentRoom 使用說明（本機專案與 SSH 主機）

> 服務在筆電上執行。首次使用請[下載 DMG](https://github.com/JkitH/AgentRoom/releases/latest/download/AgentRoom-universal.dmg)，將 AgentRoom 拖到「應用程式」後開啟。Safari 和 Chrome 也可以開啟 [本機網頁](http://127.0.0.1:8790/)。若 8790 埠已被占用，AgentRoom 會改用下一個可用的埠，號碼存在 `~/Library/Application Support/AgentRoom/port`。「筆電」是你手上那台、「主機」是透過 SSH 連線的遠端 Mac；兩個名字都可以在左下角「機器名稱」改成你喜歡的。開源後的方向見 [ROADMAP.md](../ROADMAP.md)。
> 在「設定 → 外觀與語言」切換介面語言。選用英文介面時，四位內建夥伴預設以英文報告進度和回覆，交接後也一樣。想用其他語言，直接在訊息中指定即可。切換語言從下一則訊息生效，過去的對話會保留原文。

一個專案資料夾 = 一段對話。對話中隨時可以換 Claude / Hermes / Antigravity / Codex 接手；
換人時，新的 agent 會拿到「它不在時發生的事」，不用從頭講。

## 誰在哪台跑

本機專案預設使用筆電上的 CLI。配對另一台 Mac 後，打開輸入框上方的 Hermes 卡片，按「改用主機的 Hermes」。即使筆電沒裝 Hermes 也能切換。每個資料夾各自記住這項選擇，在同一張卡片可切回筆電。其他夥伴仍在筆電執行，對話紀錄會保留。

遠端 Hermes 可單獨回答或接手交辦。設定同步資料夾對照後，它會使用主機上的副本。沒有對照時，它只能根據對話回答，看不到本機檔案及附件。多人模式只列出在專案所在電腦上能執行該操作的夥伴。

下表是本機專案選用主機 Hermes 時的配置。

| | 在哪裡跑 | 用誰的登入 / 設定 |
|---|---|---|
| App + 服務 | 筆電（`/Applications/AgentRoom.app` 或 `~/Applications/AgentRoom.app`） | — |
| Claude | 筆電 | 筆電上 `claude` 的訂閱帳號 |
| Codex | 筆電 | 筆電上 Codex CLI 登入的帳號 |
| Antigravity | 筆電 | 筆電上 `agy`（Antigravity CLI）的 Google 帳號 |
| Hermes | 主機 | 主機的 `~/.hermes`（預設 profile） |

專案資料夾在主機上（清單裡標「主機」）時，四個 agent 都在主機上跑，改的就是主機上的檔案，
用主機自己的 Claude / Antigravity 登入（見「主機上的專案」）。

## 怎麼用

- 打開 AgentRoom.app（服務跟著 App 開；關視窗不會停，⌘Q 才停）
- 按「加入資料夾」選「這台 Mac」或「另一台電腦」。
- 選「這台 Mac」時，桌面 App 會開原生選擇器，Safari 或 Chrome 會開網頁資料夾選擇器。即使已設定 SSH，每個新本機專案仍使用本機的 CLI。
- 第一次選 SSH 時，先在 Mac mini 開啟「遠端登入」。在筆電填入 Mac mini 的帳號和位址，按「連線並設定」，依自動開啟的終端機提示登入。網頁會在配對成功後顯示遠端資料夾。
- 輸入框上方的 Claude｜Hermes｜Antigravity｜Codex 選誰回答（⌘1 到 ⌘9 依畫面順序切換），或在訊息開頭打 `@antigravity`、`@hermes` 等名稱；輸入框和送出鍵跟著換成那個 agent 的顏色。工作中送出鍵變成「停止 <agent>」
- 一句話可以分派給好幾位，例如 `手機結帳一直失敗。@hermes 整理回報 @antigravity 設計流程 @claude 改好程式`。每個 `@名字` 後面的文字是那一位的工作，第一個名字之前的文字每位都會看到。英文大小寫不拘，中文前後不必空格，也可用 Hermes 的暱稱。
  - 輸入 `@` 會列出夥伴和暱稱，用上下鍵選、Enter 或 Tab 帶入、Esc 關閉，也可以直接點。
  - 送出前，輸入框上方會列出每位的工作，並可選「只看」或「可改檔」。選「一位回答」時先設成「可改檔」，多人模式先設成「只看」。「可改檔」沿用該位夥伴原本的核准方式。自訂 CLI 只能在本機專案使用，也不能限制為「只看」。
  - 一次可分派二到八段，依序進行，每段都會收到前一位的回覆。同一位寫兩次就做兩段。`@claude 和 @codex 檢查測試` 這樣連著寫，兩位會各做一次同樣的工作。
  - 有一位出錯、沒有回覆或被停止，後面的就不會開始，對話會列出沒有執行的工作。等待期間若夥伴改名、停用或 SSH 配對改變，也會停在那一段。
  - 分派中的夥伴不能再把工作轉交給別人，交接次數上限也不適用。
  - 名字對不上或只有 `@` 時，請選「交給」某位或「當成一般文字」，處理完才能送出。電子郵件、網址、`@types/node` 這類套件名稱和程式碼裡的 `@` 不算點名。想整句照原樣送出，按「不要分派」。
  - 分派的工作裡，`/技能` 會當成一般文字。
- 從桌邊右側的選單選「大家一起看」，從 Claude、Codex、Antigravity、Hermes 任選兩到四位，也可直接輸入 `@claude @antigravity 請分析這個問題`。每張回覆卡獨立串流，各有停止按鈕。重新整理頁面會接回各自的進度。
- Antigravity 在唯讀分析時會收到最多 128 個經過篩選的專案相對路徑，再按需要讀取檔案。清單不完整時會標明，並略過隱藏檔、符號連結和常見的金鑰檔。
- 從同一個選單選「各做一版」，用按鈕或訊息開頭的 `@` 從 Claude、Codex、Antigravity、Hermes 選兩到四位。每位都從目前分支的同一個提交開一個 Git worktree。未提交的變更留在原專案。若資料夾還沒有提交，可選「建立起始版本」，或指定一位直接改原檔、其餘參與者唯讀。
- 若選的是執行中的 Docker Hermes，容器需要可寫入的 Git 目錄掛載，且 Hermes 版本須支援限制檔案工具的寫入範圍。遠端專案若無法選多人模式，打開選單會重新檢查主機。若提示更新遠端門衛，按「重新連線」，在終端機完成登入後回到原專案。
- Hermes 1.0 起在多人工作中可以讀檔、搜尋和改檔，但不能執行指令。需要跑指令或測試時，請單獨和它對話，或交給其他夥伴。無法參加的夥伴會變淡，點一下會說明原因和該怎麼做。
- 每張改檔卡會先打開第一個改過的檔案，也能點其他檔名看內容。按「用這一版」會將該份變更合入卡片上標示的分支。「不用，先備份起來」會留下找回指令。若合併有衝突，原專案會保留原狀，可選一位目前可獨立改檔的 agent 處理衝突，再單獨審查修正版。重新整理後可繼續審查。DMG 版使用內建 Git。從原始碼安裝或使用 SSH 時，專案所在的 Mac 需要 Git 2.38 以上。
- 合併或放棄後，AgentRoom 會清理 worktree 與臨時分支。若仍有未提交或被 Git 忽略的檔案，會保留目錄並顯示路徑。備份只包含已審查的提交。請先移走需保留的檔案，處理剩餘變更後按「再清一次副本」。
- 「停止」中止工作中的 agent；「新對話」封存目前對話、四個 agent 都從頭開始
- 需要 Claude 派工時，直接對 Claude 說「請把這個修改交給 Codex，完成後你來驗收」。展開「委派內容」可以看 Codex 收到的工作。Codex 會在同一個專案執行，完成後 Claude 會拿到原始需求、委派內容與回報，接回來檢查。
- Claude、Codex、Antigravity 和已綁定的 Hermes 都能接手工作。在回覆開頭寫 `@Antigravity 請檢查這項變更`，服務就會把原始需求與交辦內容傳給它。每則使用者訊息預設最多交接三次，交回驗收也算一次。可到設定調整為 0 到 20 次，或在工作中按「停止整條交接」。只要服務持續執行，關閉分頁後交接仍會繼續。舊版 SSH 主機請在遠端資料夾選擇器按「重新連線」更新門衛。
- Claude 和 Codex 登入後，把滑鼠移到桌邊的夥伴上，選模型，再用「想多深」選該模型支援的等級。設定從下一則訊息生效，各台 Mac 分別記住你的選擇。Claude 提供 Ultracode 時，可以在同一處開關。
- 左側支援選擇模型的 agent 會顯示選單，每則回覆下方會標出是哪個模型回的：
  - Claude 和 Codex 的模型清單由專案所在 Mac 的 CLI 提供，也可以選「使用 CLI 預設」。
  - Antigravity 顯示 `agy` 提供的 Gemini 模型。
  - Hermes 只顯示該實例或遠端 profile 自己設定的模型。在 Hermes 切換模型後，回到 AgentRoom 或在設定按「重新檢查夥伴」即可更新；開著的頁面也會定期更新。
- **Hermes 用哪個 agent（profile）**：左側 Hermes 下面那顆按鈕，每個專案各自記住
  - 清單是主機上 Hermes 的 profile（`hermes profile list`），每個有自己的記憶、人設（SOUL.md）、skills 和對話紀錄，
    在主機上調哪個 profile，AgentRoom 叫到的就是調好的那個。有多個 profile 時可在身分選單切換，模型名稱會獨立顯示
  - 「主機」=主機上 Hermes 沒指定時用的那個 profile（`hermes profile use` 設定的）
  - 說明裡寫「never user-facing」的 profile（Hermes 內部用的沙盒）不列出
  - 存在 `projects.json` 的 `hermes_profile`，按「新對話」不會重設；沒開專案時按鈕只能看不能改
  - 換 profile 後，下一則訊息會在那個 profile 開新的一段，並把之前的對話交接過去（session 存在各 profile 自己的 state.db，不能跨 profile 接續）
  - 回覆上方和你的訊息旁會標出是哪個 profile；`/` 的 skill 清單也換成那個 profile 自己的 skills
  - Skills 安裝視窗仍只裝到預設 profile（`~/.hermes/skills`）
- agent 啟動後 2 分鐘都沒有任何輸出，會自動停掉並在對話裡說明（`config.json` 的 `first_output_seconds`）

### 在本機聊天室使用自訂 CLI

在這台 Mac 開啟「設定 → 自己加的夥伴」。按「加一位」，輸入名字與指令。按「檢查」會顯示找到的路徑與執行權限。內建 Agent 的 CLI 執行檔也只能從這台 Mac 的 App 或本機網址變更。指令如 `python3` 可直接填入，或貼上完整路徑。

每個參數各佔一格。例如先填 `-u`，再填下方範例腳本的完整路徑。用箭頭調整順序，按 × 刪除。選擇與腳本相符的輸出格式，切到「試跑」，輸入訊息並選擇工作目錄。暫存目錄會在測試後清理。工作目錄決定 CLI 的起始位置。選用暫存目錄時，CLI 仍使用目前帳號的檔案權限。確認指令及目錄後按「試跑」，即可查看即時輸出、停止或重試。結果獨立於對話紀錄。

按「儲存」後即可在本機聊天室選用。清單可改名、修改參數、停用或重新啟用。已停用的 Agent 須重新啟用並儲存，才能再開始對話或測試。進行中的工作以啟動時的設定完成。確認移除後，原始腳本、歷史訊息及當時使用的名稱都會保留。

[新增表單](images/custom-cli-add.png) · [管理清單](images/custom-cli-management.png) · [試跑畫面](images/custom-cli-test.png)

也可以在 `~/Library/Application Support/AgentRoom/config.json` 的 `custom_agents` 檢視同一份設定。省略 `enabled` 表示啟用，已建立的 ID 固定。以下路徑請換成自己電腦上的實際位置。

```json
{
  "custom_agents": [
    {
      "id": "demo-text",
      "name": "Python 純文字",
      "command": "python3",
      "args": ["-u", "/absolute/path/examples/custom_agents/demo_text.py"],
      "output": "text",
      "enabled": true
    },
    {
      "id": "demo-events",
      "name": "Python 事件流",
      "command": "python3",
      "args": ["-u", "/absolute/path/examples/custom_agents/demo_events.py"],
      "output": "jsonl"
    }
  ]
}
```

兩支範例都會先顯示工作目錄與第一段，兩秒後顯示第二段與測試訊息。在腳本路徑後加上第三個參數 `10`，就有十秒可以試按停止。

每則訊息會在目前專案目錄啟動選定的 CLI 一次。文字訊息原樣以 UTF-8 寫入 stdin，寫完即關閉，有附件時會附上附件說明。每個參數直接傳遞，含空格的路徑也只需一個字串。輸出第一段後請 flush，讓聊天室立即顯示。

使用英文介面送出聊天訊息時，AgentRoom 會設定環境變數 `AGENTROOM_REPLY_LANGUAGE=en`。自訂 CLI 可以讀取這個值，請模型預設用英文回覆。

- `text` 將 stdout 逐段追加到回答，退出碼 0 表示成功。
- `jsonl` 的每行都是一個 JSON 物件。`{"type":"delta","text":"第一段"}` 追加文字，最後送出 `{"type":"done"}` 並以 0 退出。要回報失敗，送出 `{"type":"error","message":"原因"}`。診斷寫入 stderr，執行失敗時可在錯誤區看到。
- 自訂 CLI 供本機單獨對話。聊天室保留已完成或已中止的回覆，選用自訂 CLI 時，訊息裡單獨一個 `@` 會當作一般文字；寫上兩位以上才會分派。

### 多個 Hermes

「這台 Mac」專案會在輸入框上方列出各個 Hermes。選取名稱即可送出訊息，各實例分開保存 Hermes session，同一個專案仍共用 AgentRoom 聊天紀錄。

點 Hermes 旁的「暱稱」即可命名，例如「小紫」。輸入 `@小紫 請檢查這個專案` 會直接交給它。可請目前的 agent 呼叫小紫；agent 以第一行 `@小紫`、下一行工作內容發起交接，結果會回到原 agent 檢查。暱稱跟著實例或遠端 profile 保存，留白儲存可還原。遠端專案只會派給該主機的 Hermes。

- **原生安裝**可使用 PATH 上的 `hermes`。裝在自訂位置時，將 AgentRoom 的 `agents.hermes.bin` 設為 CLI 完整路徑。
- **Docker 容器**由設定裡的「重新檢查夥伴」從目前的 Docker context 讀取。官方 `hermes-agent` 映像或標有 `io.agentroom.hermes=true` 的容器會依名稱列出。先啟動既有容器，並將專案或其上層目錄掛入容器供讀寫。
- **只有資料卷**時，已有的 `hermes-data` 和 `nousresearch/hermes-agent:latest` 本機映像可直接使用。AgentRoom 在每次對話時掛入資料卷和選取的專案，完成後會移除該次容器。

額外的原生安裝、profile 或其他名稱的資料卷，可在 `~/Library/Application Support/AgentRoom/config.json` 的 `agents.hermes.instances` 加入下列格式的項目，再到設定按「重新檢查夥伴」。每個實例使用固定且唯一的 `id`，`name` 是畫面顯示的名稱。請替換範例路徑和資料卷名稱。

```json
[
  {"id": "writer", "name": "寫作", "python": "/path/to/hermes/.venv/bin/python", "profile": "writer"},
  {"id": "dev", "name": "開發", "volume": "hermes-dev", "image": "nousresearch/hermes-agent:latest"}
]
```

原生和 Docker 實例使用安裝內建的 TUI gateway 串流。Docker 容器用自己的 Hermes 設定連接模型；若模型跑在這台 Mac 的 Ollama，Docker Desktop 內可使用 `http://host.docker.internal:11434/v1`。

## 主機上的專案

- 瀏覽器只列主機家目錄裡的資料夾。上方捷徑：GitHub（同步到筆電）、projects、apps、家目錄；
  也可以在裡面「新資料夾」直接建一個新專案
- 選在 `~/Documents/GitHub` 裡 → Resilio 會同步到筆電，筆電上也能直接開來改；
  其他地方 → 只在主機上（點標題的路徑會說筆電上沒有副本）
- 不能當專案的：家目錄本身、`Library`、家目錄裡放設定和金鑰的隱藏資料夾，以及任何包含金鑰檔的資料夾
  （例外開放：程式資料夾 `~/.hermes/skills`、`plugins`、`scripts`、`hooks`）
- 要開放隱藏資料夾裡的某個專案，在那台電腦的 `~/.agentroom-remote/allowed-folders` 寫上路徑，一行一個，例如 `~/.example/project`。
  更新門衛會保留這個檔案。含金鑰的資料夾仍不能選，也不能開放整個隱藏資料夾
- 四個 agent 都由主機門衛啟動，執行權限見「權限」，指令列寫死在門衛裡，筆電只能選 agent、資料夾和模型
- 附件存到主機上專案的 `.agentroom/files/`；畫面上的圖片經門衛讀回來（附件快取一天）
- 預覽（右上「預覽」）：有筆電副本就讀副本；只在主機上的專案，經門衛的 `view` 即時讀主機上的檔案
  （網頁、圖片、程式碼都能看，資料夾會列清單；隱藏檔不給看，單檔上限 40 MB）
- 不用等同步：四個 agent 在同一台機器上

**第一次要在主機上登入 Claude 和 Antigravity**（左下角各有一行「主機上：…」，未登入時有「主機登入」按鈕）：
按下去 AgentRoom 會跳出登入視窗，並在筆電的瀏覽器打開登入網頁；登入後把網頁顯示的**授權碼**貼回視窗、按「完成登入」。
不用終端機，也不用主機的密碼。背後是門衛在主機上開一個背景小程式跑登入（十分鐘沒貼授權碼就自動取消；按 × 會取消；視窗不見了再按一次「主機登入」會接回同一次登入，手上的授權碼照樣能用）。
主機的鑰匙圈在 SSH 連線裡是鎖住的，所以：

- Claude 用 `claude setup-token` 拿一年期的訂閱 token，存在主機 `~/.agentroom-remote/claude-token`（只有自己能讀），門衛叫 Claude 時帶給它
- Antigravity 跑 `agy` 的 Google 登入，`agy` 在 SSH 裡會改把登入存成自己的檔案
- 登入中的暫存檔在主機 `~/.agentroom-remote/login/`（只有自己能讀，完成或取消就刪）
- 備用：在主機上執行 `~/.agentroom-remote/login.sh claude` 或 `~/.agentroom-remote/login.sh antigravity`（`remote/host_login.sh`）也可以登入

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
  放這裡是因為四個 agent 都打得開：Claude、Antigravity、Codex 在筆電上直接讀，Hermes 讀主機上同步過去的那一份
- agent 收到的是檔案路徑，自己打開看：Claude 用 Read（圖片、PDF 都行），Antigravity 用它的讀檔工具，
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
  | Antigravity · 筆電 | `~/.gemini/config/skills/<名稱>/`（agy 的全域 skill） |
  | Hermes · 主機 | 主機 `~/.hermes/skills/<分類>/<名稱>/`（分類預設取 SKILL.md 裡的 category，沒有就 `agentroom`） |
  | Claude / Antigravity · 主機 | 主機上同樣的位置，給主機上的專案用 |

- 「已安裝」分頁列出每個位置現有的 skill，可以移除
- **不會直接刪任何東西**：同名的舊版、被移除的 skill 都移到備份資料夾——筆電是 `~/Library/Application Support/AgentRoom/skill-backups/`，主機是 `~/.agentroom-remote/skill-backups/`
- AgentRoom 裝的 skill 裡會多一個 `.agentroom-skill.json`，記錄來源網址和安裝時間
- 每一輪都是新啟動的 CLI，所以裝好後下一輪對話就會用到
- **在對話裡用**：平常講需求 agent 會自己挑 skill；要指定就在輸入框開頭打 `/`，會跳出目前選的 agent 能用的 skill
  （上下鍵選、Enter／Tab 插入、Esc 關閉，可以接著打字過濾），例如 `/pdf 把附件合併成一份`
  - 清單依 agent 和專案而定：Hermes 列主機的；主機上的專案列主機的 Claude／Antigravity；另外會列專案裡的 skill
    （Claude 的 `.claude/skills/`、Antigravity 的 `.agents/skills/`，標「專案」，同名時優先）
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

連線在送出訊息之前中斷時，AgentRoom 會自動重試兩次。還是連不上，對話會說明原因，並附上下一步的按鈕。訊息送出之後才中斷就不會自動重送，請先看看檔案有沒有被改到。原因會記在 `~/Library/Logs/AgentRoom/service.log`。

更新 App 後，AgentRoom 會透過你的 SSH 登入自動更新 Mac mini 的門衛。遠端有工作在執行時會等它做完。若 SSH 需要密碼，請在遠端資料夾選擇器按「重新連線」並登入一次。

## 筆電連主機的鑰匙

- 筆電：`~/.ssh/agentroom_host`（AgentRoom 專用）
- 主機：`~/.ssh/authorized_keys` 裡這把鑰匙限定只能從配對時 Mac mini 看到的筆電 IP 登入，
  而且登入後只能執行 `~/.agentroom-remote/gate.py`：叫四個 agent、列可選模型和登入狀態、在主機上登入 Claude / Antigravity、瀏覽 / 建立專案資料夾、
  存取專案附件、比對資料夾、停止，其他一律拒絕
  （紀錄在 `~/.agentroom-remote/gate.log`）
- 收回權限：在主機 `authorized_keys` 移除對應筆電公鑰且指定 `~/.agentroom-remote/gate.py` 的那一行

## 思考強度

Claude 和 Antigravity 預設使用 `high`。本機與 SSH 的 Antigravity 單人對話透過 ACP 的 `thought_level` 設定支援的強度。
要改就在 `config.json` 的 `agents.claude` / `agents.gemini` 加 `"effort": "xhigh"`（low|medium|high|xhigh|max）。
Antigravity 的模型名稱若已帶強度（如 `gemini-4-hydrogen-high`），就以模型為準。

## 權限

### 送出前確認核准方式

輸入框下方會顯示本次使用的核准方式。點選 agent、切換 Hermes 實例，或在開頭用 `@` 點名時，提示會跟著回覆者改變。選用自訂 CLI 時，單獨一個 `@` 仍視為訊息原文。分派給好幾位時，每一位各用自己的核准方式。

| 提示 | 執行前要確認的事 |
| --- | --- |
| 聊天室核准 | 只有 CLI 主動詢問的操作會出現核准卡。提示會列出需要的協議。舊版本若無法建立核准通道，請更新 CLI 並重新檢查。 |
| 無聊天室核准 | 自訂 CLI 的 `text` 與 `jsonl` 只回傳輸出。請核對 CLI 自身權限。測試可能直接修改專案，選暫存目錄時也保有原本的檔案權限。 |
| 略過核准 | 本機舊版 Hermes 串流 CLI 會直接執行指令。如需逐筆處理請求，請選擇支援 TUI gateway 的 Hermes。 |
| 已連上 | 遠端 Claude、Codex、Antigravity 和 Hermes 的單人對話與交接。確認主機和帳號，CLI 主動詢問時在對話中決定。 |
| 已連上，大家只看不改 | 夥伴可直接開始分析遠端專案。 |
| 每位動手前都會先問你（另一台電腦） | 每位寫入者各有一張啟動核准卡。核對遠端帳號、目錄和改檔範圍。 |
| 現在連不上 | 暫停送出，草稿會保留。先按「再檢查一次」，還是不行就按「重新連線」。 |
| SSH 無聊天室核准 | 其他遠端通道沿用主機門衛的設定，請先確認專案所在主機與工具權限。 |

撰寫單人任務時，若同一位 agent 的核准方式改變，即使切回視窗時提示已更新，第一次送出仍會保留草稿且不啟動任務。請確認新提示後再送出。自動交接會顯示接手者當輪的核准方式。

如果草稿開頭點名的 Hermes 改名，或暱稱已改配給另一個實例，聊天室會保留草稿。即使先開啟多人模式，也不會自動改送給按鈕選取的其他成員。請修改開頭的 `@暱稱`，或移除點名後重新選擇收件對象。

送出失敗時，原訊息與附件會回到空白輸入框。若已在寫下一則訊息或切換專案，請回到原專案，送出或移走目前的內容與附件，再按「還原未送出的草稿」。待還原的草稿只保留在目前分頁，重新整理或關閉分頁就會清除。

### 設定專案權限

1. 在執行 AgentRoom 的 Mac 打開「設定 → 專案權限」。預選目前專案，也能切換要編輯的專案。核對資料夾完整路徑，尤其是兩個同名專案。切換設定目標時，聊天室仍停在原專案。若其他分頁更改你正在查看的專案權限，設定頁會同步更新。
2. 查看各 agent 的核准通道及限制。「人工核准」是預設值。只有 CLI 主動要求核准的操作會出現卡片，其他操作沿用 CLI 的規則。
3. 信任這個專案時，可選「自動放行」後按「儲存設定」。確認前請留意指令可能修改或刪除專案內外的檔案。取消或按 Esc 會保留原設定。
4. 確認後從下一則新需求起生效。輸入框下方會提示目前策略，自動處理的請求會在對話中標示「依專案設定自動允許」。工具執行結果另行顯示。若另一個分頁已變更策略，請確認新提示後再送出，文字和附件都會保留。
5. 可隨時改選「人工核准」並儲存。這會停止新的策略自動授權。已送達的決策、你手動選的「這次都允許」和已啟動的工作仍有效，必要時請停止工作。

「這次都允許」只適用於目前回合。「自動放行」保留到主動關閉或移除專案，封存對話及重啟服務都會保留。每次接手與交回驗收會重新檢查適用條件。

| 本機通道 | 可自動放行 | 例外 |
| --- | --- | --- |
| Claude Code | Read、Write、Edit、Bash | MCP、派工及其他工具 |
| Codex | 普通指令、一般檔案變更 | 額外權限、指定目的地的連線、變更後的差異、要求本人確認的指令 |
| Antigravity | 可辨識的執行指令、寫入及編輯 | 其他工具和只支援單次的請求 |
| 原生或 Docker Hermes | 支援本輪核准的一般指令 | 僅允許單次、受限的指令和 MCP 詢問 |

例外項目保留原本選項。多人改檔、衝突修正、直接修改原專案仍需逐位核准，合併仍由你決定。SSH 專案不適用本機自動放行。自訂 CLI 和舊版 Hermes 可能直接執行指令。請先查看送出區的限制提示。

### 多人改檔與交接核准

在本機或 SSH 專案選「各做一版」後，每位 agent 都會先取得各自的工作目錄。從輸入框上方的「在等你決定」清單點選名字，可直接跳到對應卡片。重新整理後仍可分別處理。

- **獨立改檔**。核對任務、工作目錄、目標分支與起始版本後，選「允許本輪改檔」或「拒絕」。每位 agent 只在自己的 worktree 執行，保留原有工具限制，本輪不逐筆詢問。完成後仍需審查，合併才會改動原專案。另請一位 agent 處理衝突時會再詢問。
- **直接改原專案**。還沒有 Git 提交時，只有指定的寫入者需要核准。「允許直接改檔」會讓它直接修改原檔，沒有合併步驟。其他人可繼續唯讀分析。
- **拒絕或停止**。只結束選中的回合。等待時若工作目錄被替換或起始版本已變更，原核准失效。重新送出後需再次核准。
- **服務中斷**。重啟後，待核准的請求會失效。尚未啟動且沒有變更的本機 worktree 與臨時分支會自動清理。如有手動修改，工作目錄會保留。
- **暫存後又有修改**。若同一檔案在 Git 暫存區和工作目錄中有不同變更，審查會暫停。請在該 worktree 核對兩個版本，處理差異後再按「重新讀取」。
- **自動交接**。核准卡會標示第幾次交接、交辦者與接手者。每次接手和交回驗收都重新判定權限。交給本機舊版 Hermes 時，啟動前會詢問一次。允許後它可以直接執行指令，拒絕則停止整條交接。

**SSH 多人改檔**請先重新配對，更新兩端的核准通道。卡片會分開列出遠端專案和實際執行目錄。請核對主機、帳號和起始版本，修正衝突時另核對來源提交。若選直接改檔，只有 Claude 或 Codex 可擔任寫入者。斷線後服務不會自動重送，請先檢查遠端檔案與審查狀態。

### Claude 單人對話與自動交接

在本機專案選 Claude，可直接在回覆中的「等待操作核准」卡片處理請求。先核對主機、專案、工作目錄和指令或路徑。展開「檢視操作內容」可看完整指令、寫入內容、修改前後的文字或工具參數。

- **允許一次**會同意這一筆。**拒絕**會將拒絕結果送回 Claude。**這次都允許**會同意同一次執行後續可核准的請求。Claude 會先套用自己的允許及拒絕規則。
- 重新整理或從另一個分頁回到專案可繼續核准。在任一分頁處理後，其餘分頁也會顯示結果。等待期間可按「停止」取消操作與後續交接。
- 暫時授權綁定單一執行。新訊息、任務結束或停止、Claude 交接後返回、服務重啟都要重新核准，即使 Claude 延續同一個 session。
- 本機單人對話及交接支援此功能。實測版本為 Claude Code 2.1.153，需支援雙向 stream JSON 與 stdio 核准回呼。若顯示協議錯誤，請檢查設定中的本機 CLI 路徑與版本。
- **SSH 單人對話**請核對卡片上的主機別名、`user@host`、配對識別、執行帳號、專案及工作目錄。可展開完整指令與變更。Claude 已允許的操作可能不會詢問。遠端不套用本機專案的自動放行。Claude 的「這次都允許」只涵蓋同一輪、同一工作目錄下符合條件的 Read、Write、Edit、Bash。MCP、派工及其他工具仍需逐筆確認。Claude 派工給 Codex 及交回 Claude 驗收時會各自重新核准。
- **等待時**可重整頁面。請求在 15 分鐘後到期。停止、撤回、斷線或服務重啟後，舊卡失效。「已允許」代表決策已送達。只有取得獨立工具結果時才會標示成功或失敗。若結果未知，請先檢查遠端檔案再決定是否重送。系統不會自動重試該操作。
- 本機 Hermes 的 TUI gateway 依各實例的設定決定何時詢問。支援的核准請求會顯示在聊天室。舊版 Hermes 串流 CLI 帶 `HERMES_YOLO_MODE=1` 啟動。
- 本機及 SSH 的 Antigravity 單人對話與交接都透過 ACP 核准。只有 CLI 詢問時才會顯示卡片，已允許的操作可能直接改檔。
- 上述 Claude、Hermes、Antigravity 的執行權限由各自的 CLI 控制。

### Codex 單人對話與自動交接

本機與 SSH 的 Codex 使用 App Server。既有 SSH 主機請先按「重新連線」更新到 v2 門衛。兩端會重新確認配對與執行帳號。遠端無法核准時會停止送出，保留草稿。在 `workspace-write` 內可執行的操作會照常進行。當 Codex 要求核准時，先核對工作目錄、指令、原因，或逐檔展開新增、修改、刪除的內容。工具完成後，卡片可顯示原生工具回報的結果。

- 「允許一次」與「拒絕」只回應目前請求。一般指令或檔案修改可選「這次都允許」，效力限同一輪符合條件的操作。
- 額外讀寫權或網路權使用「允許本輪使用此權限」。核對所有路徑與讀寫類型。全域網路請求會明示涵蓋所有目的地。指定目的地的連線核准會顯示主機、協議及可取得的連接埠，可能同時涵蓋對該目的地排隊的連線。
- 重新整理可找回待核准卡。按「停止」會取消本輪請求。下一則訊息、恢復同一 Thread、Agent 交接及服務重啟都會重新判定權限。

### Hermes 單人對話與自動交接

SSH 主機請重新配對以更新 v2 門衛，並確認主機上的 Hermes 支援逐筆回覆的 TUI gateway。若缺少支援，聊天室會保留草稿並暫停送出。使用 `@暱稱` 時，請核對 SSH 目標、執行帳號、Profile 和工作目錄。若在等候時切換預設 Profile 或變更其設定，舊卡會失效。

本機專案選用遠端 Hermes 後，本機夥伴可以交接給它。已設定同步路徑時，核准卡會列出本機目錄和遠端副本。沒有對應路徑時，指令在該專案的遠端暫存目錄執行，Hermes 看不到本機專案檔案。兩種情況都不沿用本機自動放行。

原生與 Docker 實例使用相同的核准卡。先核對實例名稱或暱稱、執行環境、專案及工作目錄。若容器掛載到不同路徑，「工作目錄」是容器內的路徑，「本機目錄」是 Mac 上的原始位置。卡片顯示 Hermes 提供的操作與原因，敏感內容可能已由 Hermes 遮蔽。

- 「允許一次」和「拒絕」只回應選中的操作。兩張卡可以分開處理，重新整理後仍可找回等待中的請求。
- 只有 gateway 明確提供相應選項時，才顯示「這次都允許」。它只涵蓋同一輪後續符合條件的請求。新訊息、交接、交回驗收或停止都會結束授權。原有的 Hermes 核准規則保持不變。
- 逾時或已撤回的請求無法再核准。若版本不支援逐筆識別，或要求輸入密碼等其他互動，該輪會停止並提示原因。

### Antigravity 單人對話與自動交接

專案所在的電腦需安裝支援 `agy acp --stdio` 的 Antigravity CLI 並登入，實測版本為 1.5.31。每輪開始會切到 `default` 模式。CLI 依自己的權限設定決定何時詢問。若無法建立 ACP 連線或設定模式，這一輪會停止。

- SSH 主機若已配對，請重新配對安裝含 ACP 模組的 v2 門衛。舊門衛缺少 ACP 時，Antigravity 會暫停送出並保留草稿。
- 核對遠端主機、專案路徑、工具目錄和完整指令。寫檔或編輯時，展開「檢視操作內容」查看路徑、寫入內容或修改前後的文字。
- 「允許一次」與「拒絕」只處理目前這筆。若 CLI 只提供永久選項，卡片只能拒絕。「這次都允許」適用於本輪後續可辨識的指令、寫檔和編輯，其他工具仍須逐筆確認。SSH 的工具目錄若與專案目錄不同，或檔案位於專案外，也須另外確認。
- 重新整理可找回等待中的卡片。停止後不能再送出決定。下一則訊息、點名交接與交回驗收都會重新核准，續接原對話也一樣。

## 檔案

- `server/agentroom.py` 服務（Python 內建模組）、`server/adapters.py` 各 agent 的呼叫方式、`server/syncstate.py` 同步比對、`server/skillpack.py` skill 的讀取／安裝（筆電和主機門衛共用）
- `web/` 畫面（App 載入隨安裝版本打包的檔案）
- `mac/` App（`mac/build.sh` 重編並裝到 `~/Applications`；編譯產物放 `~/Library/Caches/AgentRoom-build`，不進同步資料夾）
- `remote/host_gate.py`主機門衛、`remote/host_login.sh`主機備用登入腳本、`remote/setup_host.sh` 在主機安裝這些並授權鑰匙
-筆電資料：`~/Library/Application Support/AgentRoom/`（`projects.json`、`rooms/<id>/chat.jsonl`、`config.json`）
-筆電紀錄：`~/Library/Logs/AgentRoom/service.log`

## 安裝（筆電）

DMG 版已內建 Python 和 Git，使用本機專案無須安裝 Xcode 命令列工具。此版使用臨時簽章，尚未經 Apple 公證。

若要從原始碼安裝，請用 Finder 雙擊 [安裝 AgentRoom.command](../安裝%20AgentRoom.command)。若系統要求安裝命令列工具，按「安裝」並等待。安裝工具會把服務、網頁與配對用的檔案一起放入 `~/Applications/AgentRoom.app`，然後開啟 App。下次直接打開 App 即可。

使用 Mac mini 時，在筆電網頁完成[首次配對](../README.zh-TW.md#第一次連-mac-mini)。Mac mini 只需開放 SSH，並備妥執行專案所需的 agent。配對需要 macOS 命令列工具提供的 Python，若缺少會提示安裝。

第一次打開 App，macOS 會問「AgentRoom 想取用文件檔案夾」→ 允許。
沒按之前，agent 會停在啟動前（2 分鐘後自動停掉並提示）。

從原始碼安裝時，建置腳本會嘗試使用固定的本機簽章（`mac/signing.sh` 建立，放在獨立的
`~/Library/Keychains/agentroom-signing.keychain-db`），所以之後重編不會再問。
這把簽章只用來簽 AgentRoom，不被信任做別的事。

App 關掉省電休眠（App Nap），每 10 秒檢查服務，掛掉會在幾秒內自動重開。

## 之後：iPhone

服務目前只聽筆電本機，而且 App 要開著。iPhone 版要另外決定服務常駐在哪台、怎麼經 Tailscale 連進來。
手機版排版已做好（`web/`）。
