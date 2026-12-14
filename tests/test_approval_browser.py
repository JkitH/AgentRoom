"""Approval cards through the real HTTP/SSE service and a deterministic stdio peer."""
from pathlib import Path
import shutil
import unittest

from test_project_locations import ProjectService

try:
    from playwright.sync_api import expect, sync_playwright
except ModuleNotFoundError as exc:
    if exc.name != "playwright":
        raise
    sync_playwright = None


@unittest.skipUnless(sync_playwright, "Browser tests require Python Playwright and Google Chrome")
class ApprovalBrowser(ProjectService):
    def open_scenario(self, scenario):
        binary = self.root / "approval-cli"
        shutil.copyfile(Path(__file__).with_name("approval_cli.py"), binary)
        binary.chmod(0o700)
        self.cfg["agents"]["claude"]["bin"] = str(binary)
        self.configure()
        (self.project / "scenario").write_text(scenario)
        return self.api("projects", {"host":"local", "path":str(self.project)})["project"]["id"]

    def test_mobile_decision_syncs_tabs_and_preserves_literal_input(self):
        pid = self.open_scenario("browser")
        with sync_playwright() as pw:
            browser = pw.chromium.launch(channel="chrome")
            desktop = browser.new_page()
            mobile = browser.new_page(viewport={"width":390, "height":844}, is_mobile=True)
            desktop.goto(self.url + "/?lang=zh-TW")
            expect(desktop.locator("#pname")).to_have_text("demo", timeout=30_000)
            self.api(f"projects/{pid}/send", {"agent":"claude", "text":"test"})
            card = desktop.locator(".approval")
            expect(card).to_be_visible()
            aid = card.get_attribute("data-approval")
            mobile.goto(self.url + "/?lang=zh-CN")
            mobile.reload()
            copy = mobile.locator(".approval")
            expect(copy).to_have_attribute("data-approval", aid, timeout=30_000)
            copy.locator("summary").click()
            expect(copy.locator("details pre")).to_contain_text("<img src=x")
            expect(copy.locator("details pre")).to_contain_text("繁體檔名")
            self.assertFalse(mobile.evaluate("!!window.injected"))
            self.assertTrue(mobile.evaluate("document.documentElement.scrollWidth <= innerWidth"))
            expect(copy.locator("button")).to_have_count(3)
            copy.get_by_role("button", name="拒绝").click()
            expect(desktop.locator(".approval-log")).to_contain_text("已拒絕")
            self.assertEqual(self.wait_done(pid)["approvals"][0]["status"], "denied")
            self.assertFalse((self.project / "file-1").exists())
            browser.close()

    def test_mcp_and_unknown_tool_cards_show_identity_and_parameters(self):
        pid = self.open_scenario("tool_cards")
        with sync_playwright() as pw:
            browser = pw.chromium.launch(channel="chrome")
            page = browser.new_page()
            page.goto(self.url + "/?lang=zh-TW")
            expect(page.locator("#pname")).to_have_text("demo", timeout=30_000)
            self.api(f"projects/{pid}/send", {"agent":"claude", "text":"test"})
            for name in ("mcp__docs__read_file", "mcp__docs__archive_file", "Lookup"):
                card = page.locator(".approval").filter(has=page.get_by_text(name, exact=True))
                expect(card.locator(".approval-preview")).to_have_text(name)
                card.locator("summary").click()
                expect(card.locator("details pre")).to_have_text(["shared.txt", "A & B"])
                card.get_by_role("button", name="拒絕").click()
            self.assertEqual([a["status"] for a in self.wait_done(pid)["approvals"]], ["denied"] * 3)
            browser.close()
