"""Exercise the live composer against a private service and offline CLI peers."""
from datetime import datetime, timedelta
import re
import unittest

from test_assign import BROWSER, step, sync_playwright
from test_project_locations import ProjectService

if sync_playwright:
    from playwright.sync_api import expect


class RoomBrowser(ProjectService):
    @classmethod
    def setUpClass(cls):
        driver = sync_playwright().start()
        cls.addClassCleanup(driver.stop)
        cls.browser = driver.chromium.launch(channel="chrome")
        cls.addClassCleanup(cls.browser.close)

    def setUp(self):
        super().setUp()
        self.pid = self.api("projects", {"host": "local", "path": str(self.project)})["project"]["id"]
        self.base = f"projects/{self.pid}/"
        self.api("agents/refresh?pid=" + self.pid, {})
        self.page = self.browser.new_page(viewport={"width": 1180, "height": 800})
        self.addCleanup(self.page.close)
        self.errors = []
        self.page.on("pageerror", lambda err: self.errors.append(str(err)))
        self.draft = self.page.locator("#input")
        self.dialog = self.page.locator("#livePlanBox")
        self.page.set_default_timeout(10000)

    def tearDown(self):
        self.assertEqual(self.errors, [])

    def open(self, lang="zh-TW"):
        self.page.goto(self.url + "/?lang=" + lang)
        expect(self.page.locator("#pname")).to_have_text("demo", timeout=20000)

    def click(self, selector, endpoint="live"):
        with self.page.expect_response(self.url + "/api/" + self.base + endpoint, timeout=20_000) as response:
            self.page.locator(selector).click(timeout=20_000)
        self.assertEqual(response.value.status, 200, response.value.text())
        return response.value.request.post_data_json


@BROWSER
class LivePlanBrowser(RoomBrowser):
    def test_switch_with_empty_composer_and_update_only_matching_steps(self):
        (self.project / "d4-mode").write_text("stop")
        self.api(self.base + "send", {"text":"build", "steps":[
            step("gemini", "implement"), step("claude", "check"), step("gemini", "finish")]})
        self.open()
        expect(self.page.locator(".approval")).to_be_visible()
        expect(self.page.locator("#liveActions")).to_be_hidden()
        expect(self.page.locator("#sendBtn")).to_be_visible()
        self.page.locator("#taskMore").click()
        self.page.keyboard.press("Escape")
        expect(self.page.locator("#taskMore")).to_be_focused()
        expect(self.page.locator("#taskChange")).to_be_hidden()
        self.page.locator("#taskMore").click()
        self.page.locator("#taskChange").click()
        self.dialog.locator('[data-pick="codex"]').click()
        self.dialog.locator("input").check()
        expect(self.dialog).to_contain_text("第 1、3 步可以改檔案")
        # Allow the offline peer to acknowledge cancellation during the handoff.
        self.page.set_default_timeout(20_000)
        body = self.click("#livePlanFoot [data-apply]")
        self.assertEqual((body["action"], body["index"], body["remaining"]), ("reassign", 0, True))
        self.assertFalse(body.get("text"))
        self.wait_done(self.pid, 15)
        expect(self.page.locator("#taskBar")).to_be_hidden()
        expect(self.page.locator(".skipped")).to_have_count(0)
        self.assertTrue((self.project / "cancel-received").exists())

    def assert_solo_done(self):
        self.wait_done(self.pid, 15)
        expect(self.page.locator("#taskBar")).to_be_hidden()
        expect(self.page.locator(".skipped")).to_have_count(0)
        self.page.reload()
        expect(self.page.locator(".m.agent").last).to_be_visible(timeout=20000)
        expect(self.page.locator(".skipped")).to_have_count(0)

    def test_solo_switch_and_resume_are_not_skipped(self):
        (self.project / "d4-mode").write_text("stop")
        self.api(self.base + "send", {"agent": "gemini", "text": "build"})
        self.open()
        expect(self.page.locator(".approval")).to_be_visible()
        expect(self.page.locator("#taskChange")).to_be_hidden()
        self.page.locator("#taskMore").click()
        self.page.locator("#taskChange").click()
        self.dialog.locator('[data-pick="codex"]').click()
        self.click("#livePlanFoot [data-apply]")
        self.assert_solo_done()
        (self.project / "d4-mode").write_text("quota")
        self.api(self.base + "send", {"agent": "gemini", "text": "check"})
        expect(self.page.locator("#taskResume")).to_be_visible()
        (self.project / "d4-mode").write_text("")
        self.click("#taskResume")
        self.assert_solo_done()

    def queue_before_limit(self, backup):
        (self.project / "d4-mode").write_text("stop")
        self.api(self.base + "send", {"agent": "gemini", "text": "design"})
        self.open()
        expect(self.page.locator(".approval")).to_be_visible()
        self.draft.fill("check contrast")
        self.page.locator("#taskMore").click()
        self.assertEqual(self.click("#taskQueueDraft")["action"], "queue")
        if backup:
            self.page.locator("#taskMore").click()
            self.page.locator("#taskQuota").click()
            self.dialog.locator('[data-pick="codex"]').click()
            self.click("#livePlanFoot [data-apply]")
        (self.project / "d4-mode").write_text("quota")
        self.draft.fill("use dark mode")
        self.click("#liveSend")
        self.wait_done(self.pid, 15)

    def test_paused_queue_stash_and_immediate_backup(self):
        self.queue_before_limit(False)
        expect(self.page.locator("#taskQueue [data-action=now]")).to_have_count(0)
        self.click("#taskQueue [data-action=stash_queue]")
        expect(self.page.locator("#taskQueue")).to_be_hidden()
        expect(self.page.locator("#taskState")).to_contain_text("已暫存 1 則補充")
        self.page.locator("#taskMore").click()
        self.page.locator("#taskQuota").click()
        self.dialog.locator('[data-pick="codex"]').click()
        expect(self.dialog.locator("[data-apply]")).to_have_text("立即接手")
        self.assertTrue(self.click("#livePlanFoot [data-apply]")["take_over"])
        self.assert_solo_done()

    def test_held_queue_needs_confirmation_even_after_reload(self):
        self.page.set_viewport_size({"width": 375, "height": 720})
        self.queue_before_limit(True)
        self.page.reload()
        expect(self.page.locator("#taskQueue")).to_contain_text("check contrast")
        expect(self.page.locator("#liveActions")).to_be_hidden()
        self.page.locator("#taskChange").click()
        expect(self.dialog.locator('[data-pick="codex"]')).to_have_attribute("aria-pressed", "true")
        self.assertTrue(self.page.evaluate("document.documentElement.scrollWidth <= innerWidth"))
        body = self.click("#livePlanFoot [data-apply]")
        self.assertEqual((body["action"], body["agent"]), ("send_queue", "codex"))
        self.assert_solo_done()

    def test_quota_pause_stash_insert_and_resume_on_mobile(self):
        self.page.set_viewport_size({"width": 375, "height": 720})
        (self.project / "d4-mode").write_text("quota")
        self.api(self.base + "send", {"text": "start", "agent": "gemini"})
        self.open()
        expect(self.page.locator("#taskState")).to_contain_text("額度已用完", timeout=15000)
        self.page.reload()
        expect(self.page.locator("#taskChange")).to_be_visible()
        self.assertTrue(self.page.evaluate("document.documentElement.scrollWidth <= innerWidth"))
        self.assertTrue(self.page.locator("#msgs").evaluate("el => el.clientHeight > 120"))
        self.draft.fill("only this step")
        self.page.locator("#liveScope").select_option("step")
        data = self.click("#liveSend")
        self.assertEqual((data["action"], data["scope"]), ("stash", "step"))
        expect(self.page.locator("#taskState")).to_contain_text("已暫存 1 則補充")
        self.page.locator("#taskMore").click()
        self.page.locator("#liveAdd").click()
        self.page.locator('#switch [data-a="claude"]').click()
        self.draft.fill("inspect <img src=x onerror=alert(1)>")
        data = self.click("#liveSend")
        self.assertEqual((data["action"], data["agent"], data["readonly"], data["position"]),
                         ("insert", "claude", True, "next"))
        self.page.locator("#taskLead").click()
        expect(self.dialog.locator("li")).to_have_count(2)
        expect(self.dialog).to_contain_text("only this step")
        expect(self.dialog.locator("img")).to_have_count(0)
        self.dialog.locator("header button").click()
        self.draft.fill("keep this draft")
        (self.project / "d4-mode").write_text("")
        data = self.click("#taskResume")
        self.assertEqual(data["expected_recipient"], "gemini")
        self.wait_done(self.pid, 15)
        expect(self.draft).to_have_value("keep this draft")

    def test_backup_at_send_is_for_one_task_only(self):
        self.open("en")
        (self.project / "d4-mode").write_text("quota")
        self.page.locator('#switch [data-a="gemini"]').click()
        expect(self.page.locator("#modeBtn")).to_have_text("Collaborate")
        self.draft.fill("start")
        expect(self.page.locator("#modeBtn")).to_have_text("One agent")
        expect(self.page.locator("#quotaOption")).to_be_hidden()
        expect(self.page.locator("#draftQuota")).to_be_hidden()
        self.page.get_by_role("button", name="More options").click()
        expect(self.page.locator("#quotaOption")).to_contain_text("Resume when it resets")
        self.page.locator("#quotaOption").click()
        self.dialog.locator('[data-pick="codex"]').click()
        expect(self.dialog).to_contain_text("For this task only")
        self.dialog.locator("[data-apply]").click()
        expect(self.page.locator("#composerMenu")).to_be_hidden()
        expect(self.page.locator("#draftQuota")).to_contain_text("Codex")
        self.page.locator("#draftQuota").click()
        expect(self.dialog.locator('[data-pick="codex"]')).to_have_attribute("aria-pressed", "true")
        self.page.keyboard.press("Escape")
        expect(self.draft).to_have_value("start")
        data = self.click("#sendBtn", "send")
        self.assertEqual(data["live_fallback"]["expected_recipient"], "codex")
        self.wait_done(self.pid, 15)
        expect(self.page.locator(".to").filter(has_text="Switched automatically")).to_contain_text("Antigravity → Codex")
        expect(self.page.locator(".skipped")).to_have_count(0)
        self.draft.fill("new task")
        expect(self.page.locator("#draftQuota")).to_be_hidden()
        self.page.locator("#composerMore").click()
        expect(self.page.locator("#quotaOption")).to_contain_text("Resume when it resets")

    def test_it_says_when_it_goes_on_and_can_be_told_to_wait(self):
        at = datetime.now() + timedelta(hours=2)
        (self.project / "d4-when").write_text(at.strftime("%I:%M %p"))
        (self.project / "d4-mode").write_text("quota")
        self.api(self.base + "send", {"text": "build", "steps": [step("gemini", "implement"), step("claude", "check")]})
        self.wait_done(self.pid, 15)
        self.open("en")
        shown = at + timedelta(minutes=1)
        expect(self.page.locator("#taskState")).to_have_text(
            "Quota reached. Resumes " + ("" if shown.date() == datetime.now().date() else "tomorrow ") + shown.strftime("at %H:%M"))
        self.assertEqual(self.click("#taskWait")["action"], "wait")
        expect(self.page.locator("#taskWait")).to_be_hidden()
        expect(self.page.locator("#taskState")).to_contain_text("Switch agents or retry once quota resets")
        expect(self.page.locator("#taskResume")).to_be_visible()

    def test_the_next_message_is_offered_as_grey_text_and_never_sent_by_itself(self):
        guess = "幫這個功能補上測試"
        (self.project / "d2-guess").write_text(guess)
        self.open("en")
        self.api(self.base + "send", {"agent": "codex", "text": "add search"})
        expect(self.draft).to_have_attribute("placeholder", guess)
        self.draft.focus()
        self.page.keyboard.press("Escape")
        expect(self.page.locator("#guessBtn")).to_be_hidden()
        expect(self.draft).to_have_attribute("placeholder", re.compile("^Message "))
        self.page.reload()  # Dismissing it is for this moment. Another look at the chat may offer it again.
        expect(self.page.locator("#guessBtn")).to_be_visible(timeout=20000)
        self.draft.fill("my own words")
        expect(self.page.locator("#guessBtn")).to_be_hidden()
        self.draft.fill("")
        self.page.keyboard.press("Tab")
        expect(self.draft).to_have_value(guess)
        expect(self.draft).to_be_focused()
        expect(self.page.locator("#guessBtn")).to_be_hidden()
        self.assertEqual(len(self.api(self.base + "messages")["messages"]), 2)
        self.draft.fill("")
        expect(self.draft).to_have_attribute("placeholder", re.compile("^Message "))
        # The switch in settings, and a tap instead of Tab.
        self.page.reload()
        self.page.locator("#guessBtn").click()
        expect(self.draft).to_have_value(guess)
        self.page.evaluate("openSettings('sp-behavior')")
        with self.page.expect_response(self.url + "/api/settings*"):
            self.page.locator(".sp-switch:has(#spGuess)").click()
        self.assertFalse(self.api("settings")["general"]["suggest_next"])

    def test_change_future_job_and_backup_without_interrupting_current_work(self):
        (self.project / "d4-mode").write_text("stop")
        self.api(self.base + "send", {"text":"plan", "steps":[step("gemini", "work"), step("claude", "verify")]})
        self.open()
        expect(self.page.locator(".approval")).to_be_visible()
        self.draft.fill("draft to preserve")
        self.page.locator("#taskMore").click()
        self.page.locator("#liveAdd").click()
        expect(self.page.locator("#liveAccess")).to_have_value("read")
        self.page.locator("#cancelAdd").click()
        self.page.locator("#taskMore").click()
        self.page.locator("#taskSummary").click()
        self.dialog.locator('[data-change="1"]').click()
        self.dialog.locator('[data-pick="codex"]').click()
        self.assertEqual(self.click("#livePlanFoot [data-apply]")["index"], 1)
        self.page.locator("#taskMore").click()
        self.page.locator("#taskQuota").click()
        self.dialog.locator('[data-pick="claude"]').click()
        self.assertEqual(self.click("#livePlanFoot [data-apply]")["action"], "fallback")
        expect(self.page.locator("#taskQuota")).to_contain_text("Claude")
        self.page.locator("#taskMore").click()
        self.page.locator("#taskQuota").click()
        self.dialog.locator(".plan-wait").click()
        self.assertTrue(self.click("#livePlanFoot [data-apply]")["clear"])
        expect(self.page.locator("#taskQuota")).to_contain_text("恢復後接著做")
        self.assertFalse((self.project / "cancel-received").exists())
        expect(self.draft).to_have_value("draft to preserve")
        self.click("#sendBtn")
        self.wait_done(self.pid, 15)
