# AgentRoom

[繁體中文](#繁體中文) · [简体中文](#简体中文) · [English](#english)

---

## 繁體中文

**一個專案資料夾＝一段對話。** Claude、Gemini、Hermes 等多個 AI agent 在同一段對話裡接力工作；
換人時，新的 agent 會自動拿到「它不在時發生的事」，不用從頭講。

目標：用一台低規的筆電或手機，遠端操作家裡／辦公室主機上的專案開發，讓多個 agent 交叉協作，
沒有技術背景也能上手。

> ⚠️ **開發中（早期版本）**：目前是作者自用的「筆電＋主機」雙機版本，需要 macOS、Tailscale 和一些終端機操作。
> 正在改成「主機跑全部、筆電只開網頁」的版本，進度見 [ROADMAP.md](ROADMAP.md)。

### 現有功能
- 每個專案一段對話，Claude / Gemini / Hermes 隨時換手並自動交接
- 選模型、思考強度；每則回覆標示是哪個模型
- 附件：貼上截圖、拖曳檔案、iPhone HEIC 自動轉檔
- Skills：從 GitHub／zip／資料夾安裝，輸入框打 `/` 叫出
- 右側預覽面板：專案網頁、開發伺服器、桌面／手機寬度
- 手機版排版
- 兩台機器的名字可以自己取（左下角「機器名稱」）
- 介面可切換繁體／簡體中文（左上角「简／繁」）

### 安裝（目前版本）
需要：兩台 Mac（筆電＋主機）、兩台都裝 [Tailscale](https://tailscale.com)、主機上裝好 `hermes`，筆電上裝好 `claude`／`agy`。

```bash
HOST_SSH=你的帳號@主機的Tailscale位址 ./install.sh
```
接著在主機上執行（`LAPTOP_IP` 是筆電的 Tailscale 位址，最後一個參數是上一步印出的鑰匙）：
```bash
LAPTOP_IP=100.x.y.z ./remote/setup_host.sh "ssh-ed25519 AAAA…"
```
完整說明：[docs/USAGE.zh-TW.md](docs/USAGE.zh-TW.md)（[简体中文](docs/USAGE.zh-CN.md)）

### ⚠️ 安全提醒
- 目前版本的 agent **全部指令免核准**，可以在你的電腦上執行任何指令。只在你信任的專案使用。
- AgentRoom 只呼叫各家官方 CLI，使用你自己的帳號登入；請遵守各家服務條款，不要共用帳號或 token。

---

## 简体中文

**一个项目文件夹＝一段对话。** Claude、Gemini、Hermes 等多个 AI agent 在同一段对话里接力工作；
换人时，新的 agent 会自动拿到「它不在时发生的事」，不用从头讲。

目标：用一台低规的笔记本或手机，远程操作家里／办公室主机上的项目开发，让多个 agent 交叉协作，
没有技术背景也能上手。

> ⚠️ **开发中（早期版本）**：目前是作者自用的「笔记本＋主机」双机版本，需要 macOS、Tailscale 和一些终端操作。
> 正在改成「主机跑全部、笔记本只开网页」的版本，进度见 [ROADMAP.md](ROADMAP.md)（繁体中文）。

### 现有功能
- 每个项目一段对话，Claude / Gemini / Hermes 随时换手并自动交接
- 选模型、思考强度；每则回复标示是哪个模型
- 附件：粘贴截图、拖拽文件、iPhone HEIC 自动转格式
- Skills：从 GitHub／zip／文件夹安装，输入框打 `/` 叫出
- 右侧预览面板：项目网页、开发服务器、桌面／手机宽度
- 手机版排版
- 两台机器的名字可以自己取（左下角「机器名称」）
- 界面可切换繁体／简体中文（左上角「简／繁」，或网址加 `?lang=zh-CN`）

### 安装（目前版本）
需要：两台 Mac（笔记本＋主机）、两台都装 [Tailscale](https://tailscale.com)、主机上装好 `hermes`，笔记本上装好 `claude`／`agy`。

```bash
HOST_SSH=你的账号@主机的Tailscale地址 ./install.sh
```
接着在主机上运行（`LAPTOP_IP` 是笔记本的 Tailscale 地址，最后一个参数是上一步打印出的密钥）：
```bash
LAPTOP_IP=100.x.y.z ./remote/setup_host.sh "ssh-ed25519 AAAA…"
```
完整说明：[docs/USAGE.zh-CN.md](docs/USAGE.zh-CN.md)

### ⚠️ 安全提醒
- 目前版本的 agent **全部指令免核准**，可以在你的电脑上运行任何指令。只在你信任的项目使用。
- AgentRoom 只调用各家官方 CLI，使用你自己的账号登录；请遵守各家服务条款，不要共用账号或 token。

---

## English

**One project folder = one conversation.** Several AI agents (Claude, Gemini, Hermes, …) take turns in the
same conversation; when you switch agents, the new one is handed what happened while it was away.

Goal: drive development on a home/office host from a low-spec laptop or phone, with multiple agents
collaborating — simple enough for non-technical users.

> ⚠️ **Early, work in progress.** The current version is the author's own two-Mac setup (laptop + host) and needs
> macOS, Tailscale and some terminal work. It is being reworked into "the host runs everything, the laptop just opens
> a web page". See [ROADMAP.md](ROADMAP.md) (Traditional Chinese).

### Features today
- One conversation per project; hand off between Claude / Gemini / Hermes at any time
- Pick model and reasoning effort; each reply shows which model answered
- Attachments: paste screenshots, drag files, HEIC auto-conversion
- Skills: install from GitHub / zip / folders, invoke with `/`
- Side preview panel for project pages and dev servers, desktop / phone width
- Mobile layout
- Name the two machines whatever you like ("機器名稱" at the bottom left)
- UI in Traditional or Simplified Chinese ("简/繁" at the top left, or `?lang=zh-CN`); English UI is on the roadmap

### Install (current version)
Requires two Macs (laptop + host) on [Tailscale](https://tailscale.com), `hermes` on the host, `claude` / `agy` on the laptop.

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
