# AgentRoom Roadmap（開源需求清單・持續更新）

> 這份是跟作者逐步確認的需求紀錄。✅ 已確認、❓ 待確認、⚠️ 風險／限制。
> 最後更新：2026-12-10

## 目標

用一台低規的筆電（或手機）遠端操作專案開發，多個 agent 在同一段對話裡交叉協作；
沒有技術背景的人也能裝好、上手。

## 已確認的決定

| # | 項目 | 決定 |
|---|---|---|
| 1 | 架構 | ✅ **主機跑全部**（服務＋所有 agent＋專案檔案），筆電／手機只開網頁 |
| 2 | 主機系統 | ✅ macOS、Linux（Windows 暫不支援） |
| 3 | 遠端連線 | ✅ 引導安裝 Tailscale；同 Wi-Fi 也能直接用 |
| 4 | OAuth | ✅ 在筆電瀏覽器點一下就登入，token 只存在主機，不經第三方伺服器（限制見下方 ⚠️） |
| 5 | Agent 接入 | ✅ 支援 ACP（Agent Client Protocol）標準＋設定檔描述的自訂 CLI |
| 6 | 權限預設 | ✅ 預設要核准（畫面跳「允許／拒絕」），設定裡可開全放行 |
| 7 | 語言 | ✅ 介面可切換繁中／簡中／英文，README 三語（簡中介面已完成，英文介面待做） |
| 8 | 授權 | ✅ MIT |
| 9 | 交叉對話 | ✅ 兩者都要：一則訊息可同時叫多個 agent 並行回答；agent 也能互相點名接力（設輪數上限） |
| 10 | Mac App | ✅ 全部改網頁 PWA，Mac App 不再維護 |
| 11 | 使用者 | ✅ 一台主機一個人用（一組密碼，多台裝置可登入） |
| 12 | 安裝 | ✅ 一行安裝腳本（Mac/Linux）＋ Homebrew |
| 14 | 名稱／位置 | ✅ AgentRoom，放在 GitHub `JkitH/AgentRoom` |
| 15 | 公開順序 | ✅ 先清理個人資訊就公開（現有雙機版），主機化等功能之後陸續做 |
| 13 | 並行改檔 | ✅ 多個 agent 同時改同一專案時，各自在自己的 git worktree 工作，完成後再合併 |

## 需求清單

### A. 架構改造（主機跑全部）
- [ ] 服務改成在主機常駐（macOS launchd／Linux systemd user service），不再依附 Mac App
- [ ] 拿掉 筆電↔主機 雙機設計：SSH 門衛（`remote/host_gate.py`）、Resilio 同步等待（`server/syncstate.py`）、`path_map`
- [ ] 網頁登入保護：第一次開啟設定密碼或配對碼，之後記住裝置；只聽 Tailscale／區網介面
- [ ] 網頁做成 PWA：可加到主畫面、用網頁推播取代 Mac 通知／Dock 數字／選單列
- [ ] 移除 `mac/`（Swift App、簽章）

### A2. 多 agent 交叉對話
- [ ] 一則訊息可勾選多個 agent 同時回答（例如 `@claude @gemini`），回覆並排或依序顯示，可各自停止
- [ ] 並行時每個 agent 自動開自己的 git worktree（分支 `agentroom/<agent>-<時間>`），單獨一個 agent 時直接在專案裡改
- [ ] 做完後畫面列出各 agent 的變更（檔案清單＋差異），使用者按「合併」；沒衝突自動合併，有衝突可請某個 agent 處理衝突
- [ ] 合併或放棄後自動清掉 worktree 與分支；放棄的變更先留備份
- [ ] 專案不是 git repo 時：提示「要不要幫你初始化 git」，不初始化就只允許一個 agent 改檔、其他唯讀
- [ ] agent 互相點名：agent 回覆中 `@另一個agent 請…` 自動交棒，帶交接說明
- [ ] 防無限來回：每則使用者訊息最多 N 次自動交棒（預設 3），使用者隨時可停止全部

### B. Agent 接入
- [ ] Adapter 介面抽象化：內建 Claude Code、Gemini（agy）、Hermes 改寫成同一套介面
- [ ] ACP client：可接 Gemini CLI、Codex、OpenCode、Goose 等支援 ACP 的 agent
- [ ] 自訂 CLI：設定檔描述指令、參數、輸出格式（純文字／JSON 事件流）
- [ ] 介面上「新增 agent」：從清單挑、自動偵測主機上已安裝的 CLI
- [ ] Hermes 專屬功能（profile、模型分組）保留為 Hermes adapter 的額外選項

### C. 登入（OAuth）
- [ ] 每個 agent 的登入狀態一頁看完，未登入有「登入」按鈕
- [ ] 優先用各家的 device code 流程（開網址、確認代碼、自動完成）
- [ ] 不支援 device code 的，退回「貼授權碼」流程（現有做法），但簡化成一個欄位
- [ ] token 存主機、只有自己能讀；不經任何 AgentRoom 伺服器

### D. 權限核准
- [ ] 支援核准的 agent（Claude Code、ACP 的 permission request）在對話裡跳「允許／拒絕／這次都允許」
- [ ] 設定頁可切換：每次問／專案內放行／全放行（附警告）
- [ ] 不支援互動核准的 CLI 清楚標示「這個 agent 只能全放行或唯讀」

### E. 新手上手
- [ ] 一行安裝指令（`curl … | sh`）：檢查 Python、安裝服務、印出網址與 QR code
- [ ] Homebrew formula（`brew install …` ＋ `brew services start …`）
- [ ] 第一次開啟的設定精靈：設密碼 → 偵測／安裝 agent → 登入 → 加第一個專案 → 連 Tailscale
- [ ] 錯誤訊息全部白話，附「怎麼修」

### F. 保留現有功能
- [ ] 一個專案資料夾＝一段對話；換 agent 接手時自動交接「它不在時發生的事」
- [ ] 選模型、思考強度；回覆標示模型
- [ ] 停止、新對話（封存）、2 分鐘無輸出自動停
- [ ] 附件：貼上、拖曳、HEIC 轉 JPG、40 MB 上限、交接時告知附件
- [ ] Skills：從 GitHub／zip／資料夾安裝、多目標、移除改備份、`/` 選單
- [ ] 預覽面板（獨立來源埠、隱藏檔不給看、手機寬度）
- [ ] 資料夾瀏覽器、新資料夾、不能選有金鑰的資料夾
- [ ] 手機版排版

### G. 開源前清理
- [x] `git init`，加 `.gitignore`（`__pycache__`、`.agentroom/` 附件與備份）
- [x] 移除寫死的個人資訊：IP 位址、帳號名稱、Bundle ID、私人資料夾路徑
- [x] 程式與畫面裡的機器名稱改成通用的「筆電」「主機」，並可在畫面上自訂名稱
- [x] README 改寫成通用版（中英），個人機器說明移出
- [x] 加 `LICENSE`（MIT）
- [ ] 加 `CONTRIBUTING.md`、`SECURITY.md`
- [ ] 截圖重拍（不含私人專案名）

## ⚠️ 風險與限制

- **「點一下就登入」做不到 100%**：Claude、Google 的訂閱登入是官方 CLI 自己的 OAuth，回呼網址寫死在 `localhost`
  （指的是主機，不是筆電），AgentRoom 不能註冊自己的回呼網址。所以只能：有 device code 的走 device code；
  沒有的用「貼授權碼」。目標是把步驟壓到最少，而不是完全不用貼。
- **條款**：AgentRoom 只呼叫各家官方 CLI，由使用者自己的帳號登入，不轉賣、不共用 token；README 要說明這點，
  並提醒使用者遵守各家服務條款。
- **全放行的風險**：開源後非技術使用者若開全放行，agent 可能刪檔或執行危險指令，設定頁與 README 都要清楚警告。
- **網頁對外**：服務能叫 agent 執行任意指令，等於遠端操作主機；登入保護和「只聽 Tailscale／區網」是必要條件，不是選配。

## ❓ 待確認

（目前沒有）
