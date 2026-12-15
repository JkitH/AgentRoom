# AgentRoom Roadmap（開源需求清單・持續更新）

> 這份是跟作者逐步確認的需求紀錄。✅ 已確認、❓ 待確認、⚠️ 風險／限制。
> 最後更新：2026-12-14

## 目標

用一台低規的筆電（或手機）遠端操作專案開發，多個 agent 在同一段對話裡交叉協作；
沒有技術背景的人也能裝好、上手。

## 已確認的決定

| # | 項目 | 決定 |
|---|---|---|
| 1 | 架構 | ✅ 筆電跑服務，加入專案時選本機或 SSH 主機，新的專案在資料夾所在機器執行 agent |
| 2 | 主機系統 | ✅ macOS、Linux（Windows 暫不支援） |
| 3 | 遠端連線 | ✅ 引導安裝 Tailscale；同 Wi-Fi 也能直接用 |
| 4 | OAuth | ✅ 在筆電瀏覽器點一下就登入，token 只存在主機，不經第三方伺服器（限制見下方 ⚠️） |
| 5 | Agent 接入 | ✅ 支援 ACP（Agent Client Protocol）標準＋設定檔描述的自訂 CLI |
| 6 | 權限預設 | ✅ 預設要核准（畫面跳「允許／拒絕」），設定裡可開全放行 |
| 7 | 語言 | ✅ 介面可切換繁中／簡中／英文，README 三語（簡中介面已完成，英文介面待做） |
| 8 | 授權 | ✅ MIT |
| 9 | 交叉對話 | ✅ 兩者都要：一則訊息可同時叫多個 agent 並行回答；agent 也能互相點名接力（設輪數上限） |
| 10 | Mac App | ✅ 保留 Mac App 啟動服務，也可在同一台筆電以 Safari／Chrome 操作 |
| 11 | 使用者 | ✅ 一台主機一個人用（一組密碼，多台裝置可登入） |
| 12 | 安裝 | ✅ 一行安裝腳本（Mac/Linux）＋ Homebrew |
| 14 | 名稱／位置 | ✅ AgentRoom，放在 GitHub `JkitH/AgentRoom` |
| 15 | 公開順序 | ✅ 先清理個人資訊就公開，後續逐步加入功能 |
| 13 | 並行改檔 | ✅ 多個 agent 同時改同一專案時，各自在自己的 git worktree 工作，完成後再合併 |

## 需求清單

### A. 本機與 SSH 專案

- [x] 可單機安裝，筆電上的 App 啟動本機服務。
- [x] 加入專案時選擇本機或 SSH 主機，依所在位置瀏覽資料夾並啟動 CLI。
- [x] 首次使用 SSH 時引導設定遠端門衛，既有連線可直接使用。
- [x] 舊專案沿用原 ID、對話及原有的 Hermes 執行位置。

### A2. 多 agent 交叉對話

- [x] 同一則問題可選 Claude、Codex、Antigravity、Hermes 中的兩到四位做唯讀分析，也可在開頭輸入 `@claude @antigravity`。回覆各自串流、各自停止，重新整理可接回。
- [x] 獨立改檔時，從 Claude、Codex、Antigravity、Hermes 選兩到四位，各從目前分支的同一個提交建立獨立 Git worktree。單選維持在專案內工作。
- [x] 每份結果各有檔案清單與逐檔 diff。使用者可逐份合併或放棄。遇到衝突會列出檔案，可指定目前可用的 agent 在新 worktree 提出修正版。
- [x] 合併或放棄後清理該份 worktree 和臨時分支。放棄前保存 Git 備份參照，審查卡顯示找回版本的指令。
- [x] 專案尚無 Git 提交時，可初始化並建立本機起始提交，也可指定一位直接改檔、另一位唯讀。
- [x] Claude、Codex、Antigravity 和已綁定的 Hermes 可在回覆中點名下一位並附上工作內容。
- [x] 每則使用者訊息預設最多自動交接三次，派工及交回驗收各計一次。可在設定調整上限，或在對話中停止整條交接。

### B. Agent 接入
- [ ] Adapter 介面抽象化：內建 Claude Code、Antigravity（agy）、Hermes 改寫成同一套介面
- [ ] ACP client：可接 Gemini CLI、Codex、OpenCode、Goose 等支援 ACP 的 agent
- [x] 自訂 CLI：本機專案單獨執行，支援純文字與 JSON 事件流。
- [x] B3：在設定頁新增、編輯、檢查執行檔、測試串流、停用及移除本機 CLI，儲存後立即生效。
- [ ] 從候選清單探索已安裝的 CLI，以及接入 OpenCode。
- [ ] Hermes 專屬功能（profile、模型分組）保留為 Hermes adapter 的額外選項

### C. 登入（OAuth）
- [ ] 每個 agent 的登入狀態一頁看完，未登入有「登入」按鈕
- [ ] 優先用各家的 device code 流程（開網址、確認代碼、自動完成）
- [ ] 不支援 device code 的，退回「貼授權碼」流程（現有做法），但簡化成一個欄位
- [ ] token 存主機、只有自己能讀；不經任何 AgentRoom 伺服器

### D. 權限核准

- [x] D1．共用權限核准架構及 Claude Code 本機核准（[逐項驗收紀錄](docs/D1-acceptance.zh-TW.md)）
- [x] D2．Codex 對話內核准（[逐項驗收紀錄](docs/D2-acceptance.zh-TW.md)）
- [ ] D3．Hermes 原生及 Docker 核准
- [ ] D4．Antigravity ACP 接入及核准
- [ ] D5．自訂 CLI 與舊版 CLI 權限相容性
- [ ] D6．多 Agent 並行及自動交接核准
- [ ] D7．專案權限策略與設定頁
- [ ] D8．SSH 遠端權限核准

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
