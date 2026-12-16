"""SSH cards in the same real browser/service harness as the local approval suite."""
import unittest

from test_approval_browser import sync_playwright
from test_remote_approvals import RemoteService

if sync_playwright:
    from playwright.sync_api import expect


@unittest.skipUnless(sync_playwright, "Browser tests require Python Playwright and Chrome")
class RemoteApprovalBrowser(RemoteService):
    def test_codex_mobile_patch_and_scoped_requests(self):
        (self.mini / "d2-mode").write_text("cards")
        with sync_playwright() as pw:
            browser = pw.chromium.launch(channel="chrome")
            phone = browser.new_page(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
            phone.goto(self.url + "/?lang=zh-CN")
            expect(phone.locator("#pname")).to_have_text("demo", timeout=30_000)
            phone.locator('[data-a="codex"]').click()
            hint = phone.locator("#approvalHint")
            expect(hint).to_contain_text(self.target, timeout=20_000)
            expect(hint).to_contain_text("远程逐项批准")
            phone.locator("#input").fill("check remote codex")
            phone.locator("#sendBtn").click()
            card = phone.locator(".approval")
            expect(card).to_contain_text("Codex", timeout=30_000)
            expect(card).to_contain_text(self.target)
            expect(card).to_contain_text(str(self.mini))
            expect(card.locator(".approval-preview")).to_have_text("修改 2 个文件")
            file = card.locator("details").filter(has_text="report")
            file.locator("summary").click()
            expect(file.locator("pre")).to_have_text("+<p>測試 & demo</p>")
            deny = card.locator('[data-decision="deny"]')
            deny.click()
            expect(card.locator('[data-decision="allow_permissions"]')).to_be_visible()
            expect(card.locator('[data-decision="allow_run"]')).to_have_count(0)
            deny.click()
            expect(card).to_contain_text("http · localhost · 8000")
            expect(card.locator('[data-decision="allow_run"]')).to_have_count(0)
            self.assertTrue(phone.evaluate("document.documentElement.scrollWidth <= innerWidth"))
            deny.click()
            expect(card.locator(".approval-preview")).to_contain_text("…")
            deny.click()
            expect(phone.locator('.approval-log[data-status="denied"]')).to_have_count(4, timeout=20_000)
            self.assertFalse(any((self.mini / f).exists() for f in ("report", "other")))
            browser.close()

    def test_remote_policy_and_replayed_guide_after_new_pairing(self):
        with sync_playwright() as pw:
            browser = pw.chromium.launch(channel="chrome")
            page = browser.new_page()
            page.goto(self.url + "/?lang=zh-TW")
            expect(page.locator("#pname")).to_have_text("demo", timeout=30_000)
            page.locator('[data-a="claude"]').click()
            page.locator("#settingsBtn").click()
            page.locator('[data-sp-jump="sp-policy"]').click()
            panel = page.locator("#sp-policy")
            expect(panel).to_contain_text("SSH 專案不適用本機自動放行", timeout=20_000)
            expect(panel).to_contain_text("SSH · 遠端逐筆核准")
            expect(panel.locator('input[value="auto"]')).to_have_count(0)
            page.locator(".sp-guide").click()
            for i in range(2):
                page.locator(".step").nth(i).get_by_role("button", name="下一步").click(timeout=30_000)
            page.locator('[data-seat="claude"]').click()
            expect(page.locator(".first + .risk")).to_contain_text(self.target)
            first = page.locator(".first input")
            first.fill("review new pairing")
            stamp = self.gate / "approval-id"
            stamp.unlink()
            stamp.write_text("b" * 32)
            self.assertTrue(page.evaluate("loadAgents(true)"))
            self.assertNotEqual(page.evaluate("AG.claude.approval.remote_revision"), self.info["remote_revision"])
            first.press("Enter")
            expect(page.locator("#setup")).to_be_hidden(timeout=10_000)
            expect(page.locator("#toast")).to_contain_text("核准方式已變更")
            expect(page.locator("#input")).to_have_value("review new pairing")
            self.assertEqual(self.api(self.base + "messages")["messages"], [])
            browser.close()

    def test_stale_draft_reconnect_and_decide_on_mobile(self):
        (self.mini / "scenario").write_text("browser")
        with sync_playwright() as pw:
            browser = pw.chromium.launch(channel="chrome")
            desk = browser.new_page()
            desk.goto(self.url + "/?lang=zh-TW")
            expect(desk.locator("#pname")).to_have_text("demo", timeout=30_000)
            desk.locator('[data-a="claude"]').click()
            hint = desk.locator("#approvalHint")
            expect(hint).to_contain_text("SSH · 遠端逐筆核准", timeout=20_000)
            expect(hint).to_contain_text(self.target)
            draft = desk.locator("#input")
            draft.fill("check draft")
            desk.locator("#fileInput").set_input_files(
                {"name": "draft.txt", "mimeType": "text/plain", "buffer": b"draft"})
            expect(desk.locator("#pending .pend:not(.bad):not(.up)")).to_have_count(1, timeout=20_000)
            stamp = self.gate / "approval-id"
            stamp.unlink()
            stamp.write_text("a" * 32)
            with desk.expect_response(lambda res: "/api/agents?" in res.url, timeout=45_000), \
                    desk.expect_response(lambda res: res.url.endswith("/send") and res.status == 409, timeout=45_000):
                desk.locator("#sendBtn").click()
            expect(draft).to_have_value("check draft")
            expect(desk.locator("#pending")).to_contain_text("draft.txt")
            self.assertEqual(self.api(self.base + "messages")["messages"], [])
            desk.locator("#sendBtn").click()
            card = desk.locator(".approval")
            expect(card).to_contain_text(self.target, timeout=25_000)
            expect(card).to_contain_text("Claude Code")
            expect(card).to_contain_text(str(self.mini))
            self.assertEqual(card.get_attribute("data-approval"), self.cards()[0]["approval_id"])
            aid = card.get_attribute("data-approval")
            desk.reload()
            expect(card).to_have_attribute("data-approval", aid, timeout=30_000)
            phone = browser.new_page(viewport={"width": 390, "height": 844}, is_mobile=True)
            phone.goto(self.url + "/?lang=zh-CN")
            mobile = phone.locator(".approval")
            expect(mobile).to_have_attribute("data-approval", aid, timeout=30_000)
            expect(mobile).to_contain_text("执行账号")
            expect(mobile).to_contain_text(self.target)
            mobile.locator("details summary").last.click()
            expect(mobile.locator("details pre").last).to_contain_text('<img src=x onerror="window.injected=true">')
            self.assertFalse(phone.evaluate("window.injected"))
            self.assertTrue(phone.evaluate("document.documentElement.scrollWidth <= innerWidth"))
            mobile.focus()
            phone.keyboard.press("Enter")
            phone.keyboard.press("Enter")
            repeated = mobile.locator("[data-decision=allow_once]").evaluate(
                """el => el.dispatchEvent(new KeyboardEvent('keydown',
                    {bubbles:true, cancelable:true, repeat:true, key:'Enter'}))""")
            self.assertFalse(repeated)
            self.assertFalse((self.mini / "file-1").exists())
            mobile.locator("[data-decision=deny]").press("Enter")
            for page in (desk, phone):
                expect(page.locator(".approval-log[data-status=denied]")).to_have_count(1, timeout=20_000)
                expect(page.locator(".approval")).to_have_count(0)
            self.assertFalse((self.mini / "file-1").exists())
            browser.close()
