"""When the other computer cannot be reached, the page itself shows the way out."""
import re
import unittest

from test_companions_browser import sync_playwright
import test_remote_approvals as remote

if sync_playwright:
    from playwright.sync_api import expect


@unittest.skipUnless(sync_playwright, "Browser tests require Python Playwright and Google Chrome")
class ReconnectBrowser(remote.RemoteService):
    break_link = remote.Reconnect.break_link

    def setUp(self):
        super().setUp()
        self.tries = self.root / "tries"
        self.tries.touch()
        self.pw = sync_playwright().start()
        self.addCleanup(self.pw.stop)
        self.browser = self.pw.chromium.launch(channel="chrome")
        self.addCleanup(self.browser.close)

    def open(self, language="zh-TW"):
        page = self.browser.new_page(viewport={"width": 1180, "height": 800})
        self.errors = []
        page.on("pageerror", lambda e: self.errors.append(str(e)))
        page.goto(self.url + "/?lang=" + language)
        page.locator("#projects .proj").first.click()
        expect(page.locator("#pname")).to_have_text("demo", timeout=30_000)
        return page

    def test_a_failed_message_offers_the_next_step_and_never_sends_by_itself(self):
        self.break_link(255, "ssh: connect to host mini port 22: Operation timed out")
        self.begin("one")
        self.wait_done(self.pid, timeout=30)
        page = self.open()
        box = page.locator(".m.agent .err-box")
        expect(box).to_contain_text("還沒送出")
        expect(page.locator(".m.agent .thought > summary")).to_have_text(re.compile(r"^思考\s*自動重新連線 2 次$"))
        box.get_by_role("button", name="再試一次").click()
        expect(page.locator("#input")).to_have_value("test")
        self.assertEqual(len(self.api(self.base + "messages")["messages"]), 2)
        page.locator("#input").fill("something else")
        box.get_by_role("button", name="再試一次").click()
        expect(page.locator("#input")).to_have_value("something else")
        english = self.open("en")
        expect(english.locator(".m.agent .err-box")).to_contain_text("Your message was not sent")
        expect(english.locator(".m.agent .err-box").get_by_role("button", name="Try again")).to_be_visible()
        self.assertEqual(self.errors, [])

    def test_a_required_login_opens_the_connection_dialog(self):
        self.break_link(255, "user@mini: Permission denied (publickey).")
        self.begin("one")
        self.wait_done(self.pid, timeout=30)
        page = self.open()
        page.locator(".err-box").get_by_role("button", name="重新連線").click()
        expect(page.locator("#sshTarget")).to_have_value(self.target)
        self.assertEqual(self.errors, [])

    def test_an_unreachable_agent_shows_both_buttons_before_sending(self):
        self.peer.write_text("#!/bin/sh\necho '{\"loggedIn\":true}'\n")
        self.refresh()
        page = self.open()
        page.locator("#input").fill("@Claude hello")
        hint = page.locator("#approvalHint")
        expect(hint).to_contain_text("現在連不上", timeout=30_000)
        hint.get_by_role("button", name="再檢查一次").click()
        expect(page.locator("#input")).to_have_value("@Claude hello")
        expect(hint.get_by_role("button", name="重新連線")).to_be_visible()
        self.assertEqual(self.errors, [])


if __name__ == "__main__":
    unittest.main()
