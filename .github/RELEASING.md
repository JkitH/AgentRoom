# 發布 AgentRoom 的 macOS 版本

合併到 `main` 及送往 `main` 的 PR 都會自動製作 DMG，並在無法使用系統 Git 和 Python 的環境測試安裝副本。只有 `main` 的建置會在 Actions 保留安裝檔和 SHA-256 校驗檔，期限為 7 天。推送標籤不會啟動新版發布流程。

## 確認發布

1. 在 `mac/Info.plist` 更新版本號和建置編號，合併到 `main`。請保留版本標籤給發布流程建立。
2. 打開 [macOS build and test](https://github.com/JkitH/AgentRoom/actions/workflows/macos-build.yml)，選擇最新一次成功的 `main` 建置。確認提交內容和版本，下載 `macos` 成品檢查。可在解壓後的資料夾執行 `shasum -a 256 -c AgentRoom-universal.dmg.sha256`。
3. 複製建置摘要的完整確認字串 `v版本@執行編號:SHA256`。這行文字用來指定安裝檔，任何人都能看見。
4. 以 **SnorlaxGotcha** 登入，打開 [Publish macOS release](https://github.com/JkitH/AgentRoom/actions/workflows/macos-publish.yml)，選擇 **Run workflow** 和 `main`，貼上確認字串。**按下 Run workflow 即表示同意公開發布這份 DMG。** 如果 `release` 環境已要求審核，請在同一次執行的 **Review deployments** 再確認一次。
5. 確認 [最新 Release](https://github.com/JkitH/AgentRoom/releases/latest) 有 DMG 和校驗檔。README 會自動指向最新版本。

如果 `main` 已更新或成品已過期，請重新檢查新的建置。可重跑建置流程取得新成品。發布流程不接受重跑，需重新確認。若標籤已建立但上傳中斷，先檢查該標籤的提交和 Release 草稿，請勿覆寫已發布版本。

## 倉庫管理

工作流程只接受指定帳號的 GitHub ID。擁有寫入權的人仍可能直接建立 Release 或變更工作流程。倉庫管理員應定期檢查協作者和已授權的應用程式，並在 GitHub 設定下列保護。

- 保護 `main`，禁止刪除及強制推送，要求以 PR 合併並通過 `Build and test universal DMG`。CODEOWNERS 只會自動要求審查，強制審查需要另外設定。
- 禁止修改或刪除 `v*` 標籤。建立新版標籤時須允許發布工作使用的 GitHub Actions 權杖。
- 在 `release` 環境限制僅能從 `main` 部署，唯一審核人設為 `SnorlaxGotcha`，允許本人審核自己發起的發布，禁止管理員略過審核。
- 在 **Settings → General → Releases** 啟用 **Enable release immutability**。此設定只適用於之後發布的版本。
