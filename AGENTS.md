# AgentRoom 開發與發布流程

本指引適用於整個倉庫，包含程式碼、文件和 GitHub Actions 設定。

## 先開分支，再提 Pull Request

1. 修改前先用 `git status -sb` 確認目前分支和未提交的變更。新任務先執行 `git fetch origin main`，再從最新的 `origin/main` 建立 `codex/<任務名稱>` 分支。接續既有 PR 時，沿用該 PR 的分支。
2. 只修改、測試和提交本次任務相關的檔案。保留使用者原有的未提交變更。提交前用 `git diff --cached` 核對內容。
3. 只推送工作分支，向 `main` 提交草稿 PR，說明變更內容和測試結果，並將 PR 連結回報給使用者。**禁止直接推送到 `main`**，即使只修改文件也一樣。
4. 確認 GitHub Actions 的 `macOS build and test` 已自動打包並通過測試。若檢查失敗，在同一分支修正並更新 PR。待檢查與審查都通過後，才能透過 PR 合併到 `main`。

## 發布前須由本人確認

合併 PR 和通過測試都不代表同意發布。每次發布前，先向使用者提供版本號、提交和最新成功的 `main` 建置連結，並依照[發布說明](.github/RELEASING.md)由 **SnorlaxGotcha 本人**確認這次要發布的 DMG。

未取得本人對該次建置的明確同意前，不得執行 `Publish macOS release`、推送版本標籤、建立或修改 GitHub Release，或上傳及替換正式下載檔。若提交或建置成品改變，須重新確認。不得沿用先前版本的授權或繞過發布流程。
