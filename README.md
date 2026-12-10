# AgentRoom

[繁體中文](#繁體中文) · [English](#english)

---

## 繁體中文

**一個專案資料夾＝一段對話。** Claude、Gemini、Hermes 等多個 AI agent 在同一段對話裡接力工作；
換人時，新的 agent 會自動拿到「它不在時發生的事」，不用從頭講。

目標：用一台低規的筆電或手機，遠端操作家裡／辦公室主機上的專案開發，讓多個 agent 交叉協作，
沒有技術背景也能上手。

> ⚠️ **開發中（早期版本）**：macOS 可在單機使用，也支援透過 SSH 操作遠端主機。


### 現有功能
- 每個專案一段對話，Claude / Gemini / Hermes 隨時換手並自動交接
- 選模型、思考強度；每則回覆標示是哪個模型
- 附件：貼上截圖、拖曳檔案、iPhone HEIC 自動轉檔
- Skills：從 GitHub／zip／資料夾安裝，輸入框打 `/` 叫出
- 右側預覽面板：專案網頁、開發伺服器、桌面／手機寬度
- 手機版排版
- 兩台機器的名字可以自己取（左下角「機器名稱」）

### 安裝（目前版本）
本機使用只需要一台 Mac、Xcode 命令列工具和想使用的 agent CLI。在此目錄執行 `./install.sh`，然後打開 `~/Applications/AgentRoom.app`。也可以保持 App 在背景，從 Safari 或 Chrome 開啟 [本機網頁](http://127.0.0.1:8790/)。新加入的本機專案會在這台 Mac 執行所有 agent。

首次安裝就要使用 SSH 時，準備兩台 Mac（筆電＋主機）、兩台都裝 [Tailscale](https://tailscale.com)、主機上裝好 `hermes`，筆電上裝好 `claude`／`agy`。

```bash
HOST_SSH=你的帳號@主機的Tailscale位址 ./install.sh
```
接著在主機上執行（`LAPTOP_IP` 是筆電的 Tailscale 位址，最後一個參數是上一步印出的鑰匙）：
```bash
LAPTOP_IP=100.x.y.z ./remote/setup_host.sh "ssh-ed25519 AAAA…"
```
完整說明：[docs/USAGE.zh-TW.md](docs/USAGE.zh-TW.md)

### ⚠️ 安全提醒
- 目前版本的 agent **全部指令免核准**，可以在你的電腦上執行任何指令。只在你信任的專案使用。
- AgentRoom 只呼叫各家官方 CLI，使用你自己的帳號登入；請遵守各家服務條款，不要共用帳號或 token。

---

## English

**One project folder = one conversation.** Several AI agents (Claude, Gemini, Hermes, …) take turns in the
same conversation; when you switch agents, the new one is handed what happened while it was away.

Goal: drive development on a home/office host from a low-spec laptop or phone, with multiple agents
collaborating — simple enough for non-technical users.

> ⚠️ **Early, work in progress.** The current version is a macOS app with local projects and optional SSH access to a remote host.

### Features today
- One conversation per project; hand off between Claude / Gemini / Hermes at any time
- Pick model and reasoning effort; each reply shows which model answered
- Attachments: paste screenshots, drag files, HEIC auto-conversion
- Skills: install from GitHub / zip / folders, invoke with `/`
- Side preview panel for project pages and dev servers, desktop / phone width
- Mobile layout
- Name the two machines whatever you like ("機器名稱" at the bottom left)

### Install (current version)
For local projects, install the Xcode Command Line Tools and your preferred agent CLI on the Mac. Run `./install.sh` from this checkout and open `~/Applications/AgentRoom.app`. With the app running you can also use [Safari or Chrome](http://127.0.0.1:8790/). New local projects run every agent on this Mac.

For SSH at initial installation, use two Macs (laptop + host) on [Tailscale](https://tailscale.com), `hermes` on the host, `claude` / `agy` on the laptop.

```bash
HOST_SSH=user@host-tailscale-ip ./install.sh
```
Then on the host (`LAPTOP_IP` = the laptop's Tailscale address; the last argument is the key printed above):
```bash
LAPTOP_IP=100.x.y.z ./remote/setup_host.sh "ssh-ed25519 AAAA…"
```

### ⚠️ Security
- Agents currently run with **all approvals off** and can run any command on your machine. Use only on projects you trust.
- AgentRoom only calls each vendor's official CLI with your own login. Follow each vendor's terms; don't share accounts or tokens.

## License
[MIT](LICENSE)
