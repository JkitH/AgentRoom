"""A Hermes that works in its own gateway, taking part next to other agents, here and over SSH."""
import json
import os
from pathlib import Path
import shutil
import unittest

from test_companions_browser import sync_playwright
if sync_playwright:
    from playwright.sync_api import expect
from test_remote_approvals import RemoteService
import test_project_locations as locations


class Together:
    """Shared by a folder on this computer and one on the paired computer."""

    def test_reading_together(self):
        (self.work / "release").touch()
        (self.work / "analysis-input.txt").write_text("read me")
        catalog = self.catalog()
        self.assertIn("hermes", catalog["operations"]["analysis"])
        self.assertNotIn("hermes", catalog["blocked"]["analysis"])
        self.assertIn("直接改檔", catalog["blocked"]["direct"]["hermes"])
        self.send(["claude", "hermes"], "ANALYSIS_TEST")
        reply = self.reply("hermes")
        self.assertEqual((reply["text"], reply["model"]), ("Hermes finished 繁體", "shared"), reply)
        self.assertEqual([(t["name"], t.get("error", False)) for t in reply["tools"]],
                         [("read_file", False), ("被擋下", True)])
        if not self.hides_details:
            self.assertIn("這一輪只看不改", reply["tools"][1]["detail"])

    def test_each_one_makes_its_own_version(self):
        self.api(self.base + "repository", {})
        self.send(["claude", "hermes"], "WORKTREE_TEST", mode="worktree")
        self.allow_writers(self.pid, ["claude", "hermes"])
        reply = self.reply("hermes")
        self.assertEqual(reply["review"]["files"], [{"path": "hermes.txt", "status": "A"}], reply)
        self.assertFalse((self.work / "hermes.txt").exists())

    def test_a_stopped_turn_is_reviewed_after_its_last_allowed_edit(self):
        self.api(self.base + "repository", {})
        self.send(["claude", "hermes"], "WORKTREE_TEST HOLD_HERMES", mode="worktree")
        self.allow_writers(self.pid, ["claude", "hermes"])
        for _ in range(200):
            run = next((r for r in self.api(self.base + "messages")["runs"] if r["agent"] == "hermes"), None)
            if run and run["text"]:
                break
            locations.time.sleep(.05)
        self.api(self.base + "stop", {"run_id": run["run_id"]})
        reply = self.reply("hermes")
        self.assertTrue(reply["stopped"])
        self.assertEqual([f["path"] for f in reply["review"]["files"]], ["hermes.txt", "late.txt"], reply)

    def test_its_own_reason_reaches_the_reply(self):
        (self.work / "release").touch()
        (self.hermes_home / "hermes-problem").write_text("請在 Hermes 換掉那個模型")
        self.send(["claude", "hermes"], "ANALYSIS_TEST")
        self.assertEqual(self.reply("hermes")["error"], "請在 Hermes 換掉那個模型")
        self.assertNotIn("error", self.reply("claude"))

    def send(self, agents, text, mode="analysis"):
        self.request = self.api(self.base + "send", dict(self.extra(), agents=agents, text=text, mode=mode))["message"]["id"]

    def reply(self, agent):
        self.wait_done(self.pid)
        reply, = [m for m in self.api(self.base + "messages")["messages"]
                  if m.get("request_id") == self.request and m.get("agent") == agent]
        return reply

    def catalog(self):
        return self.api("agents/refresh?pid=" + self.pid, {})


class Here(Together, locations.ProjectService):
    hides_details = False

    def setUp(self):
        super().setUp()
        shutil.copyfile(Path(__file__).with_name("hermes_peer.py"), self.root / "python")
        self.work, self.hermes_home = self.project, self.home
        (self.home / "hermes-isolation").write_text("5")
        self.pid = self.api("projects", {"path": str(self.project), "host": "local"})["project"]["id"]
        self.base = f"projects/{self.pid}/"
        self.catalog()

    def extra(self):
        return {}


class ThereOverSSH(Together, RemoteService):
    hides_details = True

    def setUp(self):
        super().setUp()
        shutil.copyfile(self.cli, self.peer)
        self.work, self.hermes_home = self.mini, self.mini.parent
        (self.hermes_home / "hermes-isolation").write_text("5")
        self.catalog()

    def extra(self):
        return {"expected_remote_revision": self.api("agents?pid=" + self.pid)["group_revision"]}


@unittest.skipUnless(sync_playwright, "Browser tests require Python Playwright and Google Chrome")
class WhyNot(RemoteService):
    def test_a_companion_that_cannot_join_says_why_when_clicked(self):
        (self.mini.parent / "hermes-isolation").write_text("3")
        self.refresh()
        with sync_playwright() as pw:
            browser = pw.chromium.launch(channel="chrome")
            for language, reason in (("zh-TW", "請更新 Hermes"), ("en", "Update Hermes")):
                page = browser.new_page(viewport={"width": 1180, "height": 800})
                errors = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.goto(self.url + "/?lang=" + language)
                page.locator("#projects .proj").first.click()
                expect(page.locator("#pname")).to_have_text("demo", timeout=30_000)
                page.locator("#modeBtn").click()
                page.locator('#modeMenu [data-mode="analysis"]').click()
                hermes = page.locator('#switch [data-a="hermes"]')
                expect(hermes).to_have_attribute("aria-disabled", "true")
                hermes.click(force=True)  # Playwright waits for what assistive technology hears as "dimmed".
                expect(page.locator("#agentPopover .pop-hint").first).to_contain_text(reason)
                self.assertEqual(errors, [])
            browser.close()


if __name__ == "__main__":
    unittest.main()
