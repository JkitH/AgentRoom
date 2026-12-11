# AgentRoom

[English](README.md) · **繁體中文**

AgentRoom 讓 Claude Code、Codex、Antigravity 和 Hermes 在同一個專案裡接力工作。一個資料夾對應一段對話。你可以只交代 Claude 一次，讓它把修改交給 Codex，等 Codex 跑完測試再回來驗收。委派、修改結果和驗收紀錄都在同一處。

把 AgentRoom 裝在你平常操作的 Mac。專案可以放在這台 Mac，也可以放在透過 SSH 連線的 Mac mini。兩種專案可並存在同一個側欄。

## 第一次在這台 Mac 使用

1. **安裝。** 下載並解壓縮這個專案，或用 Finder 打開已有的專案副本，雙擊 [安裝 AgentRoom.command](安裝%20AgentRoom.command)。如果 macOS 詢問是否安裝命令列工具，按「安裝」，讓終端機視窗開著。AgentRoom 自動開啟後，就能關閉終端機。
2. **加入專案。** 直接用 App 視窗，或在這台 Mac 的 Safari、Chrome 開啟 [AgentRoom 本機網頁](http://127.0.0.1:8790/)。按「加入專案資料夾」→「這台 Mac」，選取要工作的資料夾。單機使用可以完全略過 SSH。
3. **送出第一則訊息。** 在輸入框下方選一個已在這台 Mac 安裝並登入的 agent，送出「請執行 `pwd` 並告訴我結果」。回覆會逐步顯示，列出的路徑應是剛選的資料夾。執行中可以按「停止」。

下次從個人專屬資料夾的「應用程式」打開 AgentRoom 即可。關閉 App 視窗後，仍可用瀏覽器操作。按 **⌘Q** 會停止服務。重開 App、點回原專案，就能繼續原本的對話。

## 在本機專案使用自訂 CLI

用 Mac 上現有的 `python3` 就能試跑兩種串流格式。打開 `~/Library/Application Support/AgentRoom/config.json`，把以下兩筆項目加到最外層的 `custom_agents` 陣列。如果原本沒有這個欄位，就把它加在既有設定旁。在這份 README 所在的資料夾執行 `pwd`，用顯示的路徑取代範例裡的兩處 `/path/to/AgentRoom`。

```json
{
  "custom_agents": [
    {
      "id": "demo-text",
      "name": "Python 純文字",
      "command": "python3",
      "args": ["-u", "/path/to/AgentRoom/examples/custom_agents/demo_text.py"],
      "output": "text"
    },
    {
      "id": "demo-events",
      "name": "Python 事件流",
      "command": "python3",
      "args": ["-u", "/path/to/AgentRoom/examples/custom_agents/demo_events.py"],
      "output": "jsonl"
    }
  ]
}
```

1. **重啟並選取 CLI。** 按 **⌘Q** 結束 AgentRoom，重開 App，進入透過「這台 Mac」加入的專案。在輸入框下方選「Python 純文字」。
2. **試跑兩種格式。** 送出 `你好 "$HOME"`。畫面會先顯示專案路徑與第一段，兩秒後顯示第二段並印出原訊息，其中的 `$HOME` 也會原樣保留。改選「Python 事件流」再送一則，就能看到同樣的內容以 JSON 事件逐段顯示。
3. **停止後再送。** 看到第一段後按「停止」，AgentRoom 會送出 `SIGTERM`，讓 CLI 收尾。三秒後仍在同一群組內執行的程序會被強制終止。畫面標記「已中止」後，就能送出下一則。重新整理頁面後，每則回覆仍會顯示當時選取的 CLI 名稱。

要接入自己的 CLI，在清單加入一筆有獨立 `id` 的設定並重啟即可。側欄會指出設定有誤的項目，包括重複 ID 或占用 `gemini` 等內建 ID。每則訊息會在專案目錄啟動選定的指令，逐項傳入 `args`，把本輪 prompt 以 UTF-8 寫入 stdin 後關閉。含空格的路徑放在同一個參數字串即可。本機專案每輪可選用一個自訂 CLI。SSH 專案、多人分析、worktree 與自動交接使用內建 agent。

| 輸出格式 | CLI 的寫法 |
| --- | --- |
| `text` | 將回答寫到 stdout，每段寫完就 flush，讓聊天室立即顯示。完成後以退出碼 0 結束。[純文字腳本](examples/custom_agents/demo_text.py) |
| `jsonl` | 每行寫一個 JSON 物件。以 `{"type":"delta","text":"你好"}` 追加文字，最後送出 `{"type":"done"}` 並以退出碼 0 結束。失敗時送出 `{"type":"error","message":"原因"}`，診斷資訊寫入 stderr。[事件流腳本](examples/custom_agents/demo_events.py) |

若 `config.json` 有 JSON 語法錯誤，AgentRoom 會保留原檔，並在側欄顯示出錯的行與欄。修正該處後再重啟 AgentRoom。若 CLI 在對話中執行失敗，聊天室會在回覆下方顯示原因，以及 CLI 寫到 stderr 的診斷資訊。即使背景子程序仍開著輸出管線，也能繼續送出下一則訊息。

## 讓 Claude 派工給 Codex

先確認專案所在的 Mac 已登入 Claude Code 和 Codex。在輸入框下方選 **Claude**，用一則訊息交代工作，例如：

> 請交給 Codex 修正這個失敗的測試並重跑。完成後，由你檢查 diff，告訴我這個修改有沒有解決原本的問題。

對話會依序顯示 Claude 的委派、Codex 的執行結果和 Claude 的驗收。展開「委派內容」就能看見 Codex 收到的工作。只要 AgentRoom.app 持續執行，關閉瀏覽器分頁也能繼續交接。途中按「停止」會取消後續步驟。想自己指定下一位時，直接點輸入框下方的 agent 名稱。

## 比較回覆與審查改檔

選「多人唯讀分析」，從 Claude、Codex、Antigravity、Hermes 任選兩到四位回答同一個問題。每張回覆卡獨立串流、可個別停止，重新整理後會接回進度。

選「獨立改檔」，從 Claude、Codex、Antigravity、Hermes 選兩到四位，各自從同一個提交開一個 Git worktree。在各自的審查卡點檔名看 diff，再選擇合併或「放棄並備份」。合併若有衝突，可請一位可用的 agent在新 worktree 提出修正版，由你確認後合併。審查卡也會保留放棄版本的找回指令。

Claude、Codex、Antigravity 和已綁定的 Hermes 都能接手工作。每則使用者訊息預設最多交接三次，交回驗收也計一次。可在設定調整，或按「停止整條交接」結束後續步驟。

## 第一次連 Mac mini

| 操作位置 | 要做的事 |
| --- | --- |
| Mac mini | 在「系統設定 → 一般 → 共享 → 遠端登入」允許你的帳號。裝好要在這台主機使用的 agent CLI。確認筆電可經區域網路或 Tailscale 連到它。 |
| 筆電的 AgentRoom | 按「加入專案資料夾 → 遠端主機（SSH）」，輸入 Mac mini 的短帳號與位址，例如 `alex@mac-mini.local`，再按「連線並設定」。 |
| 筆電自動開啟的終端機 | 核對 SSH 顯示的主機指紋，若出現密碼提示，輸入 Mac mini 的登入密碼。AgentRoom 會自動傳送檔案、設定專用金鑰並測試連線。 |

回到筆電選取 Mac mini 上的資料夾，就能讓 agent 在 mini 上執行並修改檔案。只有筆電需要開著 AgentRoom.app。若 Mac mini 先前已經配對，請在遠端資料夾選擇器按「重新配對」，更新支援自動交接的門衛程式。

## 管理 agent

| Agent | 可以怎麼調整 |
| --- | --- |
| Claude Code、Codex | 把滑鼠移到側欄的 agent 上，就能選模型，再選該模型支援的推理強度。下一則訊息就會套用。 |
| Antigravity | 可選擇 Google 的 `agy` CLI 提供的 Gemini 模型。即使已安裝 Antigravity 桌面版，AgentRoom 仍需要這個 CLI。 |
| Hermes | 原生安裝和 Docker 實例可以並列。幫每個實例取暱稱後，輸入 `@暱稱` 就能點名。模型在 Hermes 裡更換，切回 AgentRoom 或按「重新檢查」即可看到新模型。 |

- **一眼看狀態。** 側欄每個 agent 只顯示一顆狀態燈：綠燈是可用，黃燈是檢查中，紅燈是未安裝、未登入或連不上，旁邊用一個短詞說明原因。滑鼠移上去可以快速切換模型與推理強度，也能切換目前專案使用的 Hermes 身分。
- **設定頁。** 按側欄下方的齒輪，進入整頁設定，每個選項都有白話說明：逐一開關 agent（關閉的 agent 會從側欄消失，也不能收到訊息）、分機器設定模型、推理強度和 CLI 路徑、幫 Hermes 實例取暱稱或解除綁定、修改兩台機器的名稱與 SSH 配對、編輯 `path_map` 同步資料夾和 `extra_hosts`、調整久無輸出逾時、同步等待與交接字數上限，以及切換介面語言、預覽自動重新整理和原始輸出除錯紀錄。
- **兩台機器上的 Hermes。** 標成「筆電」的專案使用筆電自己的 Hermes，Mac mini 上的專案使用 mini 的 Hermes。設定頁會分開顯示兩台機器各自的 Hermes 狀態，所以筆電上的「未安裝」不會和 mini 上正常的 Hermes 混在一起。
- **使用多個 Hermes。** 開啟 Docker Desktop，再按「重新檢查」。使用既有容器時，把專案資料夾掛入容器，讓 Hermes 能修改檔案。已有 `hermes-data` 資料卷和官方映像時也可直接使用。每個實例會分別記住自己的工作階段。
- **移除單一 Hermes。** 先在側欄解除綁定，再展開「已解除綁定的 Hermes」。選「重新綁定」可繼續使用，選「永久刪除」會從 AgentRoom 移除這筆記錄，重新檢查或重開 App 都會略過它。Hermes 安裝、Docker 資料和原有對話都會保留。
- **中斷 Mac mini 連線。** 從「加入專案資料夾」選「解除遠端主機綁定」。專案對話、主機原有的 SSH 金鑰授權和 Claude Code、Codex 等 CLI 的登入狀態都會保留。
- **執行權限。** Codex 使用 `workspace-write` 沙盒。Claude Code、Antigravity 和舊版 Hermes CLI 可以直接執行命令。原生與 Docker Hermes gateway 採用各實例的核准設定。請選擇你信任的專案。

![滑鼠移到側欄的 agent 上，快速切換模型與推理強度](docs/images/sidebar-hover.png)

![設定頁：各 agent 開關、分機器的模型，以及兩台機器各自的 Hermes 狀態](docs/images/settings-agents.png)

你也可以貼上截圖、附加檔案、輸入 `/` 呼叫已安裝的技能，或在對話旁預覽專案網頁。Hermes profile、主機權限和其他操作請見[完整使用說明](docs/USAGE.zh-TW.md)。

## 授權條款

AgentRoom 採用 [MIT 授權條款](LICENSE)，著作權為 © 2026 JkitH。

Hermes Agent 同樣採用 MIT。若你散布 Hermes Agent 的分支或副本，依其維護者的規定，須使用自己的 Google Cloud OAuth 用戶端。詳見 [Hermes Agent 授權條款與憑證說明](https://github.com/NousResearch/hermes-agent/blob/main/LICENSE)。
