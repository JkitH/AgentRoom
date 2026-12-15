# D3 本機 Hermes 對話內核准

2026-12-15 在 macOS 驗證原生及 Docker 版 Hermes 0.18.2。範圍包括本機單人對話、點名接手與交回驗收。SSH、多人分析、獨立改檔及舊版串流 CLI 沿用既有流程。

## 驗證結果

| 測試 | 結果 |
| --- | --- |
| 原生 Hermes 與 Docker 映像的 TUI gateway | 在兩個環境各啟動真實 gateway，讓兩項操作同時等待。先允許第二項，再拒絕第一項，兩次都得到第一項拒絕、第二項允許一次的結果。 |
| 同一輪授權及新訊息 | 一般請求可沿用本輪授權。必須單獨詢問的操作仍要確認。恢復同一個 session 後再次詢問。 |
| 實例隔離與交接 | 原生交給有暱稱的 Docker 實例，再交回原生驗收，三輪各自核准。其他執行的卡片 ID 無法用於本輪。 |
| 順序與時效 | 兩筆一樣的指令可以倒序決定。請求逾時、目標已不存在或回覆未獲確認時，不能把授權套用到下一筆。 |
| 停止及異常 | 等待時可停止。斷線、錯誤的回覆 ID、無法識別的請求、秘密輸入及提前結束均未產生有效授權。 |
| 桌面與手機尺寸 | Chrome 的繁中桌面與簡中 390 × 844 畫面顯示同一筆請求。重新整理可找回卡片，能核對 Docker 實例、掛載目錄與 Mac 路徑。指令以文字顯示，手機拒絕後桌面同步。 |

原有 98 項測試與新增的 10 項 Hermes 測試、1 項 Chrome 測試分批執行。HTTP 和瀏覽器測試使用隨專案提供的協議替身。另以兩種真實 Hermes 環境驗證佇列，替換模型的 prompt 處理函式，保留原生的事件通知、核准等待和 JSON-RPC 分派。未呼叫線上模型，也未操作使用者的既有容器或資料卷。

## 核准範圍與相容性

- Hermes 沿用各實例的規則，只有送到 gateway 的核准請求才會顯示。不同建置即使版本號相同，提供的選項也可能不同。
- 本次驗證的原生版沒有列出 `choices`，這時只提供單次允許與拒絕。Docker 版有列出 `session` 的一般請求可選「這次都允許」。AgentRoom 對符合條件的每一筆傳回 `once`，拒絕則傳回 `deny`，不儲存長期授權。
- 此版本的 Hermes 內建 `approval.respond` 依佇列先後順序處理。為避免逾時後誤核准另一筆，AgentRoom 只在本輪 Python 子程序內載入 `hermes_approval_scope.py`，以獨立識別碼對應等待中的物件，並在 Hermes 的鎖內核對及回覆。安裝目錄及使用者設定保持原狀。
- 這個做法依賴 Hermes 的內部佇列介面。升級後應重跑下方測試。未能逐筆識別的核准請求會停止該輪，畫面不會假設已核准。

## 重跑測試

從專案根目錄執行。瀏覽器測試需要 Python Playwright 及 Google Chrome。

```sh
python3 -B -m unittest discover -s tests -p 'test_hermes*.py' -v
python3 -B -m unittest discover -s tests -p 'test_approval_browser.py' -v
```

原生測試需指定已安裝 Hermes 的 Python。Docker 測試預設使用本機的 `nousresearch/hermes-agent:latest`，也可以用 `--image` 指定其他已下載映像。測試容器不連網、不掛載本機資料，結束後移除。

```sh
python3 -B tests/check_hermes_gateway.py --native-python /path/to/hermes/.venv/bin/python
python3 -B tests/check_hermes_gateway.py
```
