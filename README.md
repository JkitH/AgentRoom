# AgentRoom

[繁體中文](#繁體中文) · [简体中文](#简体中文) · [English](#english)

---

## 繁體中文

**一個專案資料夾＝一段對話。** Claude、Antigravity、Hermes、Codex 等多個 AI agent 在同一段對話裡接力工作；
換人時，新的 agent 會自動拿到「它不在時發生的事」，不用從頭講。

目標：用一台低規的筆電或手機，遠端操作家裡／辦公室主機上的專案開發，讓多個 agent 交叉協作，
沒有技術背景也能上手。

> ⚠️ **開發中（早期版本）**：macOS 可在單機使用，也支援透過 SSH 操作遠端主機。

### 快速開始

1. **在筆電安裝。** 用 Finder 開啟這份 README 所在的資料夾，雙擊 **[安裝 AgentRoom.command](安裝%20AgentRoom.command)**。如果 macOS 提示安裝命令列工具，按「安裝」，讓終端機視窗開著。安裝完成會自動開啟 AgentRoom.app。
2. **在筆電開網頁。** 用 Safari 或 Chrome 開啟 [AgentRoom](http://127.0.0.1:8790/)，按「加入專案資料夾」。專案在筆電就選「這台 Mac」並挑選資料夾。專案在 Mac mini 就選「遠端主機（SSH）」，首次連線依下方步驟配對。
3. **試跑第一則訊息。** 選一個已登入的 agent，送出「請執行 pwd」，確認回覆是剛選的專案路徑。

Claude 和 Codex 登入後，在左側欄選模型與「推理強度」，下一則訊息就會使用新設定。用輸入框下方的 agent 按鈕讓另一個 agent 接手同一段對話。Codex 若顯示「未登入」，在 App 按「登入」，或在專案所在的 Mac 執行 `codex login`，完成後按「重新檢查」。已配對的 Mac mini 請在遠端資料夾選擇器按「重新配對」更新門衛。

**本機有多個 Hermes 時**，開啟 Docker Desktop，在 AgentRoom 按「重新檢查」。選「這台 Mac」的專案後，輸入框下方會分別列出原生 Hermes 和 Docker Hermes。在側欄或輸入框下方點名稱就能切換，每個 Hermes 各自續接上次的對話。已有 `hermes-data` 資料卷和官方映像時，AgentRoom 會在送訊息時啟動容器，並掛入選取的專案。其他安裝方式請看[多個 Hermes 的設定](docs/USAGE.zh-TW.md#多個-hermes)。

點 Hermes 旁的「暱稱」命名後，可在輸入框打 `@小紫 請檢查剛才的修改`，也可以請目前的 agent 把工作交給小紫。每個 Hermes 旁顯示它目前設定的模型；在 Hermes 更換後，回到視窗或按「重新檢查」即可更新。

只想使用 Docker Hermes 時，按側欄原生 Hermes 旁的「解除綁定」。之後可展開「已解除綁定的 Hermes」重新綁定。要中斷整台 Mac mini 的連線，選「加入專案資料夾 → 解除遠端主機綁定」。原本的對話、SSH 金鑰授權和各 CLI 的登入都會保留。

要自動交接，選 **Claude**，送出「請交給 Codex 修正這個問題並跑測試，完成後由你檢查」。同一段對話會依序顯示 Claude 的委派內容、Codex 的執行結果，以及 Claude 的驗收。途中按「停止」會結束這次交接。

往後只要在筆電打開 AgentRoom.app 和瀏覽器書籤。關閉 App 視窗後仍可用瀏覽器操作，按 ⌘Q 才會停止服務。

### 第一次連 Mac mini

1. **Mac mini** · 在「系統設定 → 一般 → 共享 → 遠端登入」允許你的帳號。確認筆電能連到這台 Mac，可以使用同一個區域網路或 Tailscale。要執行對話，先在 Mac mini 準備好要用的 agent CLI。[Tailscale 安裝](https://tailscale.com/docs/install/mac)
2. **筆電網頁** · 選「遠端主機（SSH）」，填入 **Mac mini 的短帳號@位址**，例如 `wei@mac-mini.local` 或 `wei@100.64.0.20`，按「連線並設定」。
3. **筆電自動開啟的終端機** · 依 SSH 提示核對主機指紋，若要求密碼就輸入 Mac mini 的登入密碼。AgentRoom 會自動傳送檔案、設定專用金鑰並測試連線。回到網頁選取 Mac mini 的專案資料夾即可。下次選「遠端主機（SSH）」會直接看到資料夾。

<details>
<summary>安裝或連線遇到問題？</summary>

- **Mac mini 缺少命令列工具** · 首次配對會請 macOS 開啟安裝程式。到 Mac mini 完成安裝，再回筆電按「連線並設定」。
- **找不到 agent** · 在專案所在的 Mac 安裝要用的 CLI。以 Claude 為例，本機專案使用筆電上已登入的 Claude。遠端專案使用 Mac mini 的 `~/.local/bin/claude`，可從筆電網頁按「主機登入」完成授權。[Claude Code 安裝說明](https://code.claude.com/docs/en/quickstart)
- **筆電網頁打不開** · 從 Finder 的「個人專屬」檔案夾進入「應用程式」，打開 AgentRoom.app，再重新整理網頁。
- **已記住的 Mac mini 連不上** · 確認位址和「遠端登入」。若筆電的 IP 改變，在遠端資料夾選擇器按「重新配對」。

</details>

更多操作見[繁體中文使用說明](docs/USAGE.zh-TW.md)。

### 現有功能

- 每個專案一段對話，Claude / Antigravity / Hermes / Codex 隨時換手並自動交接
- 選模型、思考強度；每則回覆標示是哪個模型
- 附件：貼上截圖、拖曳檔案、iPhone HEIC 自動轉檔
- Skills：從 GitHub／zip／資料夾安裝，輸入框打 `/` 叫出
- 右側預覽面板：專案網頁、開發伺服器、桌面／手機寬度
- 手機版排版
- 兩台機器的名字可以自己取（左下角「機器名稱」）
- 介面可切換繁體／簡體中文（左上角「简／繁」）

完整說明：[繁體中文](docs/USAGE.zh-TW.md) · [简体中文](docs/USAGE.zh-CN.md)

### ⚠️ 安全提醒
- Codex 使用 `workspace-write` 沙盒修改專案檔案。Claude、Antigravity 和使用舊版串流 CLI 的 Hermes 指令免核准，可以在你的電腦上執行任何指令。原生與 Docker 的 Hermes gateway 沿用各實例的核准設定。只在你信任的專案使用。
- AgentRoom 只呼叫各家官方 CLI，使用你自己的帳號登入；請遵守各家服務條款，不要共用帳號或 token。

---

## 简体中文

**一个项目文件夹＝一段对话。** Claude、Codex、Antigravity 和 Hermes 可以在同一段对话里接力工作。项目可以放在笔记本上，也可以放在通过 SSH 连接的 Mac mini 上。

### 快速开始

1. 在笔记本的 Finder 中打开本仓库的文件夹，双击 [安裝 AgentRoom.command](安裝%20AgentRoom.command)。安装完成后，AgentRoom.app 会自动打开。
2. 在 Safari 或 Chrome 打开 [AgentRoom](http://127.0.0.1:8790/)，点「加入项目文件夹」。本地项目选「这台 Mac」，选好文件夹就能开始。
3. 如果项目在 Mac mini 上，先在 Mac mini 的系统设置中打开「远程登录」。在笔记本上选 SSH，填入 Mac mini 的账号和地址，按提示完成首次配对。同一局域网或 Tailscale 都可以连接。
4. 选一个已登录的 agent，发送「请运行 pwd」确认项目路径。要让 Claude 派工，可以说「请交给 Codex 修复这个问题并运行测试，完成后由你检查」。

### 现有功能

- Claude 和 Codex 可以选择模型和推理强度，Antigravity 使用 `agy` 提供的 Gemini 模型。
- 原生和 Docker Hermes 可以分别命名、用 `@昵称` 调用或解除绑定。侧栏显示各实例当前的模型。
- 每个项目保留对话、附件和工作结果。支持从 GitHub、zip 或文件夹安装 Skills，也可以在侧栏预览项目网页。
- 点左上角「简／繁」切换界面语言，或在网址加上 `?lang=zh-CN`。

更多操作见[简体中文使用说明](docs/USAGE.zh-CN.md)。

### 权限

- Codex 使用 `workspace-write` 沙盒。Claude、Antigravity 和旧版 Hermes 流式 CLI 可直接运行命令，原生与 Docker Hermes gateway 使用各实例的审批设置。请在自己信任的项目中使用。
- 各 CLI 使用你自己的账号。解除 AgentRoom 绑定会保留 CLI 登录和已有对话。

---

## English

**One project folder = one conversation.** Several AI agents (Claude, Antigravity, Hermes, Codex, …) take turns in the
same conversation; when you switch agents, the new one is handed what happened while it was away.

Goal: drive development on a home/office host from a low-spec laptop or phone, with multiple agents
collaborating — simple enough for non-technical users.

> ⚠️ **Early, work in progress.** The current version is a macOS app with local projects and optional SSH access to a remote host.

### Quick start

1. **Install on the laptop.** In Finder, double-click **[安裝 AgentRoom.command](安裝%20AgentRoom.command)** in the folder containing this README. If macOS prompts for Command Line Tools, click Install and leave the Terminal window open. AgentRoom.app opens when installation finishes.
2. **Open the laptop web page.** In Safari or Chrome, open [AgentRoom](http://127.0.0.1:8790/) and click **加入專案資料夾** (Add project folder). Choose **這台 Mac** (This Mac) for a laptop project. Choose **遠端主機（SSH）** (Remote host) for a Mac mini project and follow the first-time pairing steps below.
3. **Try a message.** Select a signed-in agent and send “Run pwd.” The reply should match the project folder you chose.

Once signed in, choose a model and reasoning effort under Claude or Codex in the sidebar. The next message uses those settings. Use the agent buttons below the composer to hand the same conversation to another agent. If Codex needs a login, click **登入** in the app or run `codex login` on the Mac that holds the project, then click **重新檢查**. For a previously paired mini, use **重新配對** in the remote folder picker to update the gate.

For multiple local Hermes agents, open Docker Desktop and click **重新檢查** (Recheck). In a **This Mac** project, select the native Hermes or a Docker instance in the sidebar or below the composer. Each resumes its own session. AgentRoom can reuse an existing `hermes-data` volume and the locally installed official image, mounting the selected project for each turn.

Click **暱稱** beside a Hermes instance to give it a nickname. Start a message with `@nickname` to address it, or ask the current agent to hand it a task for review. Each Hermes model is read-only here. Change it in Hermes and return to AgentRoom or click **重新檢查** to refresh.

To use only Docker Hermes, click **解除綁定** (Unbind) beside native Hermes. Expand **已解除綁定的 Hermes** to bind it again. To disconnect the Mac mini, choose **加入專案資料夾 → 解除遠端主機綁定**. Chat history, SSH key authorization and CLI sign-ins are preserved.

For an automatic handoff, select **Claude** and send “Delegate this fix and its tests to Codex, then review the result.” The assignment, Codex’s work and Claude’s review appear in the same conversation. **Stop** ends the handoff at its current step.

For daily use, open AgentRoom.app on the laptop and use your browser bookmark. You can close the app window. Quitting the app with ⌘Q stops the service.

### First connection to a Mac mini

1. **Mac mini** · Enable **System Settings → General → Sharing → Remote Login** for your account. Connect both Macs to the same LAN or Tailscale network. Install the agent CLI you plan to run on the mini. [Install Tailscale](https://tailscale.com/docs/install/mac)
2. **Laptop browser** · Choose **遠端主機（SSH）**, enter the mini’s short account name and address (for example, `wei@mac-mini.local` or `wei@100.64.0.20`), then click **連線並設定** (Connect and set up).
3. **Laptop Terminal** · A window opens automatically. Verify the host fingerprint when prompted and enter your Mac mini login password if SSH asks. AgentRoom transfers the gate files, authorizes its dedicated key, and verifies the connection. Select the mini’s project folder in the browser. Subsequent connections open the folder picker directly.

<details>
<summary>Trouble installing or connecting?</summary>

- **Developer tools missing on the mini** · Pairing requests the macOS Command Line Tools installer on the mini. Complete installation there and click **連線並設定** again on the laptop.
- **Agent missing** · Install a CLI on the Mac holding the project. For Claude, sign in on the laptop for a local project. For a remote project, install Claude at `~/.local/bin/claude` on the mini and use **主機登入** in AgentRoom on the laptop. [Claude Code setup](https://code.claude.com/docs/en/quickstart)
- **Page unavailable** · Open AgentRoom.app from the Applications folder in your laptop’s home folder and reload the page.
- **Previously paired mini unreachable** · Check its address and Remote Login settings. If the laptop’s IP changed, click **重新配對** (Pair again) in the remote folder picker.

</details>

### Features today

- One conversation per project; hand off between Claude / Antigravity / Hermes / Codex at any time
- Pick model and reasoning effort; each reply shows which model answered
- Attachments: paste screenshots, drag files, HEIC auto-conversion
- Skills: install from GitHub / zip / folders, invoke with `/`
- Side preview panel for project pages and dev servers, desktop / phone width
- Mobile layout
- Name the two machines whatever you like ("機器名稱" at the bottom left)
- UI in Traditional or Simplified Chinese ("简/繁" at the top left, or `?lang=zh-CN`); English UI is on the roadmap

### ⚠️ Security
- Codex runs with the `workspace-write` sandbox. Claude, Antigravity and the legacy Hermes CLI run with **all approvals off** and can run any command on your machine. Native and Docker Hermes gateways use their own approval settings. Use only on projects you trust.
- AgentRoom only calls each vendor's official CLI with your own login. Follow each vendor's terms; don't share accounts or tokens.

## License
[MIT](LICENSE)
