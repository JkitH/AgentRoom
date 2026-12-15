"""Approval cards through the real HTTP/SSE service and a deterministic stdio peer."""
from pathlib import Path
import shutil
import unittest

from test_project_locations import ProjectService
from test_hermes_approvals import setup_hermes

try:
    from playwright.sync_api import expect, sync_playwright
except ModuleNotFoundError as exc:
    if exc.name != "playwright":
        raise
    sync_playwright = None


@unittest.skipUnless(sync_playwright, "Browser tests require Python Playwright and Google Chrome")
class ApprovalBrowser(ProjectService):
    def test_antigravity_command_on_mobile_after_reload(self):
        pid = self.api("projects", {"host": "local", "path": str(self.project)})["project"]["id"]
        (self.project / "d4-mode").write_text("deny")
        with sync_playwright() as pw:
            browser = pw.chromium.launch(channel="chrome")
            page = browser.new_page(viewport={"width": 390, "height": 844}, is_mobile=True)
            page.goto(self.url + "/?lang=zh-CN")
            expect(page.locator("#pname")).to_have_text("demo", timeout=30_000)
            self.api(f"projects/{pid}/send", {"agent": "gemini", "text": "check"})
            card = page.locator(".approval")
            expect(card.locator(".approval-context")).to_contain_text("Antigravity")
            aid = card.get_attribute("data-approval")
            page.reload()
            expect(card).to_have_attribute("data-approval", aid, timeout=30_000)
            expect(card.locator(".approval-preview")).to_contain_text("繁體檔名")
            expect(card.locator(".approval-cwd code")).to_have_text([str(self.project / "sub"), str(self.project)])
            self.assertFalse(page.evaluate("!!window.injected"))
            self.assertTrue(page.evaluate("document.documentElement.scrollWidth <= innerWidth"))
            card.get_by_role("button", name="拒绝").click()
            expect(page.locator(".approval-log")).to_contain_text("已拒绝")
            self.assertEqual(self.wait_done(pid)["approvals"][0]["tool_outcome"], "declined")
            browser.close()

    def test_hermes_docker_instance_and_mapped_path_after_reload(self):
        pid = setup_hermes(self)
        (self.project / "d3-mode").write_text("restricted")
        with sync_playwright() as pw:
            browser = pw.chromium.launch(channel="chrome")
            desktop = browser.new_page()
            mobile = browser.new_page(viewport={"width":390, "height":844}, is_mobile=True)
            desktop.goto(self.url + "/?lang=zh-TW")
            expect(desktop.locator("#pname")).to_have_text("demo", timeout=30_000)
            self.api(f"projects/{pid}/send", {"agent":"hermes", "instance":"box", "text":"check"})
            card = desktop.locator(".approval")
            expect(card.locator(".approval-context")).to_contain_text("小紫 · Docker · hermes:box")
            expect(card.locator(".approval-cwd code")).to_have_text(["/workspace", str(self.project)])
            mobile.goto(self.url + "/?lang=zh-CN")
            mobile.reload()
            copy = mobile.locator(".approval")
            expect(copy).to_have_attribute("data-approval", card.get_attribute("data-approval"), timeout=30_000)
            expect(copy.locator(".approval-preview")).to_contain_text("<img src=x")
            expect(copy.locator(".approval-preview")).to_contain_text("繁體檔名")
            expect(copy).to_contain_text("本机目录")
            expect(copy.locator("button")).to_have_count(2)
            self.assertFalse(mobile.evaluate("!!window.injected"))
            self.assertTrue(mobile.evaluate("document.documentElement.scrollWidth <= innerWidth"))
            copy.get_by_role("button", name="拒绝").click()
            expect(desktop.locator(".approval-log")).to_contain_text("已拒絕")
            self.assertEqual(self.wait_done(pid)["approvals"][0]["status"], "denied")
            browser.close()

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

    def test_codex_patch_and_network_scopes(self):
        (self.project / "d2-mode").write_text("cards")
        pid = self.api("projects", {"host":"local", "path":str(self.project)})["project"]["id"]
        with sync_playwright() as pw:
            browser = pw.chromium.launch(channel="chrome")
            page = browser.new_page(viewport={"width":390, "height":844}, is_mobile=True)
            page.goto(self.url + "/?lang=zh-CN")
            expect(page.locator("#pname")).to_have_text("demo", timeout=30_000)
            self.api(f"projects/{pid}/send", {"agent":"codex", "text":"check"})
            card = page.locator(".approval")
            expect(card).to_contain_text("Codex")
            expect(card.locator(".approval-preview")).to_have_text("修改 2 个文件")
            expect(card.locator("details")).to_have_count(2)
            for file in card.locator("details").all():
                file.locator("summary").click()
                expect(file.locator("pre")).to_have_text("+<p>測試 & demo</p>")
            card.locator('[data-decision="deny"]').click()
            expect(card).to_contain_text("网络访问涵盖所有目的地")
            expect(card.locator(".approval-preview")).to_have_text("额外访问权限")
            expect(card.locator("button")).to_have_count(2)
            expect(card.locator('[data-decision="allow_permissions"]')).to_have_text("允许本轮使用此权限")
            card.locator('[data-decision="deny"]').click()
            expect(card).to_contain_text("http · localhost · 8000")
            expect(card.locator('[data-decision="allow_run"]')).to_have_count(0)
            self.assertTrue(page.evaluate("document.documentElement.scrollWidth <= innerWidth"))
            card.locator('[data-decision="deny"]').click()
            expect(card.locator(".approval-preview")).to_contain_text("…")
            card.locator("summary").click()
            expect(card.locator("details pre")).to_have_text("echo " + "long-preview-" * 35 + "end")
            card.locator('[data-decision="deny"]').click()
            msg = self.wait_done(pid)
            self.assertEqual([a["status"] for a in msg["approvals"]], ["denied"] * 4)
            self.assertEqual(msg["approvals"][0]["tool_outcome"], "declined")
            self.assertTrue(all(not (self.project / path).exists() for path in ("report", "other")))
            browser.close()
