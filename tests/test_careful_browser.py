"""What the room says beside the work: danger, whether it was tested, and being stuck."""
import json
import unittest

from test_assign import BROWSER, sync_playwright
from test_live_plan_browser import RoomBrowser as Browser

if sync_playwright:
    from playwright.sync_api import expect

EDIT = {"type": "fileChange", "changes": [{"path": "app.js", "kind": {"type": "update"}, "diff": "@@ -1 +1 @@\n-a\n+b\n"}]}
TEST = {"type": "commandExecution", "command": "/bin/zsh -lc 'npm test'", "exitCode": 0, "aggregatedOutput": "Tests  12 passed (12)"}


@BROWSER
class CarefulBrowser(Browser):
    def work(self, *items):
        (self.project / "d2-mode").write_text("work")
        (self.project / "d2-items").write_text(json.dumps(items))
        self.api(self.base + "send", {"agent": "codex", "text": "改首頁"})
        msg = self.wait_done(self.pid, 15)
        self.assertFalse(msg.get("error"), msg)
        return msg

    def test_dangerous_card(self):
        (self.project / "d2-mode").write_text("asks")
        (self.project / "d2-asks").write_text("rm -rf ~ \u202e; sudo reboot")
        self.api(self.base + "send", {"agent": "codex", "text": "整理一下"})
        self.open()
        card = self.page.locator(".approval")
        expect(card.locator(".approval-danger")).to_contain_text("會刪掉整個資料夾，救不回來。")
        expect(card.locator(".approval-danger")).to_contain_text("會用管理員的權限執行。")
        expect(card.locator("pre mark")).to_have_text("U+202E")
        expect(card.locator("[data-decision]")).to_have_text(["允許一次", "拒絕"])
        self.open("en")
        expect(self.page.locator(".approval-danger")).to_contain_text("This deletes the whole folder. It can’t be undone.")
        self.page.locator('.approval [data-decision="deny"]').click()
        self.wait_done(self.pid, 10)

    def test_tested_after_the_last_change(self):
        (self.project / "package.json").write_text(json.dumps({"scripts": {"test": "vitest"}}))
        self.assertEqual(self.work(EDIT, TEST)["checked"], {"state": "passed", "changed": True, "count": 12})
        self.open()
        expect(self.page.locator(".checked").last).to_have_text("✓ 改完有測過，12 項都通過")
        self.assertEqual(self.work(EDIT, TEST, EDIT)["checked"]["state"], "stale")
        expect(self.page.locator(".checked").last).to_contain_text("測完又改了檔案，還沒再測")
        self.assertEqual(self.work(EDIT)["checked"]["state"], "none")
        # Only the latest reply still has something missing. The one before it is history.
        expect(self.page.locator(".checked")).to_have_count(2)
        expect(self.page.locator(".checked").last).to_contain_text("改了程式，還沒測過")
        self.page.locator('.checked [data-help="test"]').click()
        expect(self.draft).to_have_value("請把測試跑一次，沒過就修好。")
        self.assertEqual(len(self.api(self.base + "messages")["messages"]), 6)  # nothing was sent
        self.open("en")
        expect(self.page.locator(".checked").first).to_have_text("✓ Tested after the changes: 12 passed")
        expect(self.page.locator(".checked").last).to_contain_text("Code changed, not tested yet")
        self.assertEqual(self.work({**TEST, "exitCode": 1, "aggregatedOutput": "1 failed"})["checked"], {"state": "failed", "changed": False})
        expect(self.page.locator(".checked").last).to_have_text("Tests did not pass")

    def test_the_same_failure_again_and_again(self):
        same = {**TEST, "exitCode": 1, "aggregatedOutput": "TypeError: x\nran in 0.31s"}
        (self.project / "d2-mode").write_text("work")
        (self.project / "d2-hold").touch()
        (self.project / "d2-items").write_text(json.dumps([same, EDIT, {**same, "aggregatedOutput": "TypeError: x\nran in 1.02s"}, EDIT, same]))
        self.api(self.base + "send", {"agent": "codex", "text": "修好它"})
        self.open()
        note = self.page.locator(".live-stuck")
        expect(note).to_contain_text("同樣的問題已經出現 3 次，可能卡住了。")
        told, = self.api("activity")["stuck"]
        self.assertEqual((told["kind"], told["name"], told["pid"]), ("stuck", "Codex", self.pid))
        self.assertEqual(self.api("activity")["waiting"], [])
        note.get_by_role("button", name="換人接手").click()
        expect(self.dialog).to_be_visible()
        self.page.keyboard.press("Escape")
        (self.project / "release").touch()
        self.assertEqual(self.wait_done(self.pid, 15)["checked"]["state"], "failed")
        expect(note).to_have_count(0)
        self.assertEqual(self.api("activity")["stuck"], [])

    def test_a_folder_without_tests_hears_nothing(self):
        self.assertNotIn("checked", self.work(EDIT))


if __name__ == "__main__":
    unittest.main()
