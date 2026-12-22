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
    def test_legacy_handoff_shows_route_and_stops_before_launch(self):
        pid = self.api("projects", {"host": "local", "path": str(self.project)})["project"]["id"]
        with sync_playwright() as pw:
            browser = pw.chromium.launch(channel="chrome")
            page = browser.new_page(viewport={"width": 390, "height": 844}, is_mobile=True)
            page.goto(self.url + "/?lang=zh-TW")
            expect(page.locator("#pname")).to_have_text("demo", timeout=30_000)
            self.api(f"projects/{pid}/send", {"agent": "claude", "allow_handoff": True, "text": "HANDOFF_LEGACY_TEST"})
            card = page.locator(".approval")
            expect(card.locator(".approval-place")).to_contain_text("Claude 交給它的工作", timeout=20_000)
            expect(card.locator(".approval-preview")).to_contain_text("Please inspect the checkout.")
            expect(page.locator("#approvalHint")).to_contain_text("接手前會先問你")
            expect(card.locator(".approval-scope")).to_contain_text("不會再問你")
            page.get_by_role("button", name="停止整條交接").click()
            expect(page.locator(".approval-log")).to_contain_text("已取消")
            self.assertTrue(self.wait_done(pid)["stopped"])
            self.assertFalse((self.project / "legacy-started").exists())
            browser.close()

    def test_independent_writer_cards_and_mobile_navigation(self):
        pid = self.api("projects", {"host": "local", "path": str(self.project)})["project"]["id"]
        base = f"projects/{pid}/"
        self.api(base + "repository", {})
        self.api(f"agents/refresh?pid={pid}", {})
        with sync_playwright() as pw:
            browser = pw.chromium.launch(channel="chrome")
            page = browser.new_page(viewport={"width": 390, "height": 844}, is_mobile=True)
            page.goto(self.url + "/?lang=zh-TW")
            expect(page.locator("#pname")).to_have_text("demo", timeout=30_000)
            expect(page.locator('[data-a="claude"]')).to_have_attribute("aria-pressed", "true")
            page.locator("#modeBtn").click()
            page.locator(".worktree-toggle").click()
            expect(page.locator("#approvalHint")).to_contain_text("每位動手前都會先問你")
            page.locator("#input").fill("@claude @codex WORKTREE_TEST HOLD_WRITER <img src=x onerror=window.injected=true>")
            page.locator("#sendBtn").click()
            queue = page.locator("#approvalQueue")
            expect(queue.locator("button")).to_have_count(2, timeout=20_000)
            cards = self.pending_writers(pid, ["claude", "codex"])
            page.reload()
            expect(queue.locator("button")).to_have_count(2, timeout=30_000)
            expect(page.locator("#sendBtn")).to_have_text("在等你決定")
            expect(page.locator("#input")).to_have_attribute("placeholder", "Claude、Codex 在等你決定…")
            self.assertFalse(page.evaluate("!!window.injected"))
            self.assertTrue(page.evaluate("document.documentElement.scrollWidth <= innerWidth"))
            for agent, decision in [("codex", "allow_run"), ("claude", "deny")]:
                card = cards[agent]
                queue.locator(f'button[data-run="{card["run_id"]}"]').click()
                panel = page.locator(f'.approval[data-approval="{card["approval_id"]}"]')
                expect(panel).to_be_focused()
                # A late review response or SSE sync redraws the room while
                # the user is inspecting a different writer's pending card.
                page.evaluate("render()")
                expect(panel).to_be_focused()
                expect(panel).to_contain_text("想開始改自己的那一版")
                expect(panel).to_contain_text("從哪裡開始")
                expect(panel).to_contain_text(card["cwd"])
                expect(panel.locator("[data-decision]")).to_have_count(2)
                panel.locator(f'[data-decision="{decision}"]').click()
                expect(panel).to_have_count(0)
                if agent == "codex":
                    expect(queue.locator("button")).to_have_count(1)
                    expect(page.locator("#sendBtn")).to_have_text("改檔中")
                    expect(page.locator("#input")).to_have_attribute("placeholder", "Codex 正在忙…")
                    (self.root / "release").touch()
                    expect(page.locator(".review")).to_contain_text("codex.txt", timeout=20_000)
                    expect(page.locator("#sendBtn")).to_have_text("在等你決定")
            expect(queue).to_be_hidden()
            self.wait_done(pid)
            expect(page.locator(".approval-log[data-status=denied]")).to_have_count(1)
            expect(page.locator(".review")).to_have_count(1)
            browser.close()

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
            expect(card.locator("h3")).to_contain_text("Antigravity", timeout=20_000)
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
            expect(card.locator("h3")).to_contain_text("小紫")
            expect(card.locator(".approval-cwd code")).to_have_text(["小紫 · Docker · hermes:box", "/workspace", str(self.project)])
            mobile.goto(self.url + "/?lang=zh-CN")
            mobile.reload()
            copy = mobile.locator(".approval")
            expect(copy).to_have_attribute("data-approval", card.get_attribute("data-approval"), timeout=30_000)
            expect(copy.locator(".approval-preview")).to_contain_text("<img src=x")
            expect(copy.locator(".approval-preview")).to_contain_text("繁體檔名")
            expect(copy).to_contain_text("这台电脑上的文件夹")
            expect(copy.locator("[data-decision]")).to_have_count(2)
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
            # Observe the first paint even if a slow test runner polls after the guard has expired.
            desktop.evaluate("""() => {
                const watch = new MutationObserver(() => {
                    const buttons = document.querySelectorAll(".approval [data-decision]");
                    if (!buttons.length) return;
                    window.initiallyHeld = [...buttons].every(b => b.disabled);
                    watch.disconnect();
                });
                watch.observe(document.querySelector("#msgs"), {childList: true, subtree: true});
            }""")
            self.api(f"projects/{pid}/send", {"agent":"claude", "text":"test"})
            card = desktop.locator(".approval")
            expect(card).to_be_visible()
            self.assertTrue(desktop.evaluate("window.initiallyHeld"))
            expect(card.locator("[data-decision]").first).to_be_enabled()
            aid = card.get_attribute("data-approval")
            mobile.goto(self.url + "/?lang=zh-CN")
            mobile.reload()
            copy = mobile.locator(".approval")
            expect(copy).to_have_attribute("data-approval", aid, timeout=30_000)
            # What will be written is in sight without opening anything.
            text = copy.locator(".now pre")
            expect(text).to_contain_text("<img src=x")
            expect(text).to_contain_text("繁體檔名")
            self.assertFalse(mobile.evaluate("!!window.injected"))
            self.assertTrue(mobile.evaluate("document.documentElement.scrollWidth <= innerWidth"))
            expect(copy.locator("[data-decision]")).to_have_count(3)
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
                card = page.locator(".approval").filter(has_text=name)
                expect(card.locator(".approval-preview")).to_have_text(f"{name} file_path: shared.txt label: A & B")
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
            expect(card).to_contain_text("Codex", timeout=20_000)
            expect(card.locator("h3")).to_contain_text("想改 2 个文件")
            files = card.locator("details:not(.approval-more)")
            expect(files.locator("summary code")).to_have_text(["report", "other"])
            expect(files.locator("pre")).to_have_text(["+<p>測試 & demo</p>"] * 2)
            expect(files.first.locator("pre")).to_be_visible()  # the first one is already open
            files.last.locator("summary").click()
            expect(files.last.locator("pre")).to_be_visible()
            card.locator('[data-decision="deny"]').click()
            expect(card).to_contain_text("可以连到任何网站")
            expect(card.locator("h3")).to_contain_text("想多要一些权限")
            expect(card.locator("[data-decision]")).to_have_count(2)
            expect(card.locator('[data-decision="allow_permissions"]')).to_have_text("这次先给它")
            card.locator('[data-decision="deny"]').click()
            expect(card).to_contain_text("http · localhost · 8000")
            expect(card.locator('[data-decision="allow_run"]')).to_have_count(0)
            self.assertTrue(page.evaluate("document.documentElement.scrollWidth <= innerWidth"))
            card.locator('[data-decision="deny"]').click()
            expect(card.locator(".approval-preview")).to_have_text("echo " + "long-preview-" * 35 + "end")
            # Long text starts short and says that there is more.
            short = card.locator(".approval-preview").bounding_box()["height"]
            card.get_by_role("button", name="看全部").click()
            self.assertGreater(card.locator(".approval-preview").bounding_box()["height"], short)
            card.locator('[data-decision="deny"]').click()
            msg = self.wait_done(pid)
            self.assertEqual([a["status"] for a in msg["approvals"]], ["denied"] * 4)
            self.assertEqual(msg["approvals"][0]["tool_outcome"], "declined")
            self.assertTrue(all(not (self.project / path).exists() for path in ("report", "other")))
            browser.close()
