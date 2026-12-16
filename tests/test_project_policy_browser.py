"""D7 project policy, confirmation, cross-tab drafts and responsive UI."""
import unittest

from test_project_locations import ProjectService

try:
    from playwright.sync_api import expect, sync_playwright
except ModuleNotFoundError as exc:
    if exc.name != "playwright":
        raise
    sync_playwright = None


@unittest.skipUnless(sync_playwright, "Browser tests require Python Playwright and Google Chrome")
class ProjectPolicyBrowser(ProjectService):
    def setUp(self):
        super().setUp()
        self.pid = self.api("projects", {"host": "local", "path": str(self.project)})["project"]["id"]
        self.base = f"projects/{self.pid}/"
        self.route = self.base + "approval-policy"
        (self.project / "d2-mode").write_text("single")
        driver = sync_playwright().start()
        self.addCleanup(driver.stop)
        self.browser = driver.chromium.launch(channel="chrome")
        self.addCleanup(self.browser.close)

    def view(self, mobile=False):
        page = self.browser.new_page(viewport={"width": 390 if mobile else 1240, "height": 844},
                                     is_mobile=mobile, has_touch=mobile)
        page.goto(self.url + ("/?lang=zh-CN" if mobile else "/?lang=zh-TW"))
        expect(page.locator("#pname")).to_have_text("demo", timeout=30_000)
        page.locator('[data-a="codex"]').click()
        return page

    def settings(self, page):
        if page.locator("#menuBtn").is_visible():
            page.locator("#menuBtn").click()
        page.locator("#settingsBtn").click()
        page.locator('[data-sp-jump="sp-policy"]').click()
        expect(page.locator("#policyProject")).to_have_value(self.pid, timeout=20_000)

    def test_confirm_cancel_switch_mobile_and_bilingual(self):
        page = self.view(True)
        other = self.home / "Beta"
        other.mkdir()
        pid = self.api("projects", {"host": "local", "path": str(other), "name": "demo"})["project"]["id"]
        page.reload()
        expect(page.locator("#pname")).to_have_text("demo", timeout=30_000)
        self.settings(page)
        panel = page.locator("#sp-policy")
        expect(panel).to_contain_text("项目权限")
        expect(panel).to_contain_text("人工批准")
        expect(panel.locator("code")).to_have_text(str(self.project))
        panel.locator('input[value="auto"]').check()
        panel.locator("#policyProject").select_option(pid)
        expect(panel.locator('input[value="manual"]')).to_be_checked(timeout=20_000)
        expect(panel.locator("code")).to_have_text(str(other))
        panel.locator("#policyProject").select_option(self.pid)
        panel.locator('input[value="auto"]').check()
        dialog = page.locator("#policyConfirm")
        for method in ("escape", "cancel", "enable"):
            panel.locator("#policySave").click()
            expect(dialog).to_be_visible()
            expect(dialog).to_contain_text("自动放行")
            expect(dialog.locator("code")).to_have_text(str(self.project))
            expect(dialog.locator("#policyRecipients")).to_contain_text("Codex")
            expect(dialog.locator("#policyRecipients")).not_to_contain_text("Hermes")
            expect(dialog.locator("[value=cancel]")).to_be_focused()
            self.assertTrue(dialog.evaluate("(e) => e.scrollWidth <= e.clientWidth"))
            self.assertTrue(panel.evaluate("(e) => e.scrollWidth <= e.clientWidth"))
            if method == "escape":
                page.keyboard.press("Escape")
            else:
                dialog.locator("[value=" + method + "]").click()
            expect(dialog).to_be_hidden()
            if method != "enable":
                self.assertEqual(self.api(self.route)["mode"], "manual")
        expect(panel.locator(".policy-current")).to_contain_text("自动放行", timeout=20_000)
        self.assertEqual(self.api(f"projects/{pid}/approval-policy")["mode"], "manual")
        page.locator("#settingsPage .sp-x").click()
        expect(page.locator("#approvalHint")).to_contain_text("自动放行")
        page.reload()
        expect(page.locator("#approvalHint")).to_contain_text("自动放行", timeout=20_000)
        page.locator(".policy-link").click()
        page.locator('#sp-policy input[value="manual"]').check()
        page.locator("#policySave").click()
        expect(panel.locator(".policy-current")).to_contain_text("人工批准", timeout=20_000)

    def test_replayed_guide_keeps_first_message_when_policy_changes(self):
        page = self.view()
        page.locator("#settingsBtn").click()
        page.locator(".sp-guide").click()
        steps = page.locator(".step")
        for i in range(2):
            steps.nth(i).get_by_role("button", name="下一步").click(timeout=30_000)
        page.locator('[data-seat="codex"]').click()
        first = page.locator(".first input")
        first.fill("review before sending")
        policy = self.api(self.route)
        self.api(self.route, dict(mode="auto", expected_revision=policy["revision"], confirmed=True))
        expect(page.locator("#approvalHint")).to_contain_text("自動放行", timeout=15_000)
        first.press("Enter")
        expect(page.locator("#setup")).to_be_hidden(timeout=10_000)
        expect(page.locator("#input")).to_have_value("review before sending")
        self.assertEqual(self.api(self.base + "messages")["messages"], [])
        page.locator("#settingsBtn").click()
        page.locator(".sp-guide").click()
        for i in range(2):
            steps.nth(i).get_by_role("button", name="下一步").click(timeout=30_000)
        expect(page.locator(".first + .risk")).to_contain_text("自動放行")

    def test_settings_sync_while_chat_stays_on_another_project(self):
        watcher, editor = self.view(), self.view()
        path = self.home / "Beta"
        path.mkdir()
        pid = self.api("projects", {"host": "local", "path": str(path), "name": "Beta"})["project"]["id"]
        for page in (watcher, editor):
            page.reload()
            expect(page.locator("#pname")).to_have_text("demo", timeout=30_000)
            self.settings(page)
            page.locator("#policyProject").select_option(pid)
            expect(page.locator("#sp-policy code")).to_have_text(str(path))
            expect(page.locator('#sp-policy input[value="auto"]')).to_be_enabled(timeout=20_000)
        editor.locator('#sp-policy input[value="auto"]').check()
        editor.locator("#policySave").click()
        editor.locator("#policyConfirm [value=enable]").click()
        expect(editor.locator(".policy-current")).to_contain_text("自動放行", timeout=20_000)
        expect(watcher.locator(".policy-current")).to_contain_text("自動放行", timeout=15_000)
        self.assertEqual(self.api(self.route)["mode"], "manual")
        watcher.locator("#settingsPage .sp-x").click()
        expect(watcher.locator("#pname")).to_have_text("demo")
        expect(watcher.locator("#approvalHint")).to_contain_text("人工核准")

    def test_other_tab_change_keeps_text_and_attachment_then_auto_receipt(self):
        desk = self.view()
        other = self.view()
        draft = other.locator("#input")
        draft.fill("check my attachment")
        other.locator("#fileInput").set_input_files(
            {"name": "draft.txt", "mimeType": "text/plain", "buffer": b"draft contents"})
        expect(other.locator("#pending .pend:not(.up):not(.bad)")).to_have_count(1)
        self.settings(desk)
        desk.locator('#sp-policy input[value="auto"]').check()
        desk.locator("#policySave").click()
        desk.locator("#policyConfirm [value=enable]").click()
        expect(other.locator("#approvalHint")).to_contain_text("專案權限已變更", timeout=15_000)
        other.locator("#sendBtn").click()
        expect(draft).to_have_value("check my attachment")
        expect(other.locator("#pending")).to_contain_text("draft.txt")
        self.assertEqual(self.api(self.base + "messages")["messages"], [])
        other.locator("#sendBtn").click()
        expect(other.locator(".approval-log")).to_contain_text("依專案設定自動允許", timeout=15_000)
        expect(other.locator(".approval")).to_have_count(0)
        self.assertTrue((self.project / "first").exists())
        self.wait_done(self.pid)
        other.reload()
        expect(other.locator(".approval-log")).to_contain_text("依專案設定自動允許", timeout=15_000)
