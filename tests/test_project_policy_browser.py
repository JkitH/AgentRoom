"""D7 project policy, confirmation, cross-tab drafts and responsive UI."""
import re
import shutil
import time
import unittest

from test_project_locations import ProjectService, ROOT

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
        manual, auto = panel.locator('input[value="manual"]'), panel.locator('input[value="auto"]')
        folder = panel.locator("#policyProject option:checked")
        expect(panel).to_contain_text("要不要先问你")
        expect(panel).to_contain_text("一律询问")
        # Two folders share a name, so each one also shows where it is.
        expect(folder).to_contain_text("/" + self.project.name)
        panel.locator("#policyProject").select_option(pid)
        expect(manual).to_be_checked(timeout=20_000)
        expect(folder).to_contain_text("/Beta")
        panel.locator("#policyProject").select_option(self.pid)
        dialog = page.locator("#policyConfirm")
        for method in ("escape", "cancel", "enable"):
            expect(manual).to_be_checked(timeout=20_000)
            auto.click()
            expect(dialog).to_be_visible()
            expect(dialog).to_contain_text("可能会直接改到或删掉文件")
            expect(dialog.locator("strong")).to_have_text("demo")
            expect(dialog.locator("code")).to_have_text(str(self.project))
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
        expect(auto).to_be_checked(timeout=20_000)
        self.assertEqual(self.api(f"projects/{pid}/approval-policy")["mode"], "manual")
        page.locator("#settingsPage .sp-x").click()
        ask = page.locator("#approvalHint .ask")
        expect(ask).to_have_text("自动")
        page.reload()
        expect(ask).to_have_text("自动", timeout=20_000)
        # The same choice sits beside the message box.
        ask.click()
        page.locator('#askMenu [data-ask="manual"]').click()
        expect(ask).to_have_text("一律询问", timeout=20_000)
        self.assertEqual(self.api(self.route)["mode"], "manual")

    def pending_card(self):
        for _ in range(400):
            for run in self.api(self.base + "messages")["runs"]:
                for card in run["approvals"]:
                    if card["status"] == "pending":
                        return card
            time.sleep(.025)
        self.fail("No pending request")

    def test_three_modes_and_one_line_thoughts(self):
        (self.project / "d4-mode").write_text("thought")
        page = self.view()
        page.locator('[data-a="gemini"]').click()
        ask = page.locator("#approvalHint .ask")
        expect(ask).to_have_text("一律詢問")
        ask.click()
        expect(page.locator("#askMenu [data-ask] b")).to_have_text(["一律詢問", "自動", "一律同意"])
        page.keyboard.press("ArrowUp")  # wraps around from the first to the last
        expect(page.locator('#askMenu [data-ask="allow"]')).to_be_focused()
        page.keyboard.press("Escape")

        # While it waits for you, what it said so far folds into one line and the box below starts over.
        self.api(self.base + "send", dict(agent="gemini", text="check", expected_policy_revision=self.api(self.route)["revision"]))
        live = page.locator(".m.live")
        expect(live.locator(".thought summary")).to_contain_text("先看一下資料夾。", timeout=15_000)
        expect(live.locator(".said > .body")).not_to_contain_text("先看一下")
        card = self.pending_card()
        self.api(self.base + f'runs/{card["run_id"]}/approvals/{card["approval_id"]}', {"decision": "allow_once"})

        # Done: the reply is in sight, the notes on the way are one line that opens.
        reply = page.locator(".m.agent").last
        expect(reply.locator(".said > .body")).to_have_text("找到了，答案是 42。", timeout=15_000)
        summary = reply.locator(".thought > summary")
        expect(summary).to_have_text(re.compile(r"^思考\s*再確認一次。$"))
        self.assertLess(summary.bounding_box()["height"], 32)
        summary.click()
        expect(reply.locator(".thought > .body")).to_contain_text("先看一下資料夾。")
        expect(reply.locator(".thought > .body")).to_contain_text("再確認一次。")

        # Always allow: one more yes, then nothing waits for you.
        ask.click()
        page.locator('#askMenu [data-ask="allow"]').click()
        dialog = page.locator("#policyConfirm")
        expect(dialog.locator("h2")).to_have_text("以後都不用問你？")
        expect(dialog).to_contain_text("連上網路、使用外部工具")
        dialog.locator("[value=enable]").click()
        expect(ask).to_have_text("一律同意", timeout=20_000)
        expect(page.locator("#approvalHint .approval-mode.allow")).to_be_visible()
        self.assertEqual(self.api(self.route)["mode"], "allow")
        self.api(self.base + "send", dict(agent="gemini", text="check", expected_policy_revision=self.api(self.route)["revision"]))
        expect(page.locator(".m.agent")).to_have_count(2, timeout=15_000)
        expect(page.locator(".m.live")).to_have_count(0, timeout=15_000)
        last = page.locator(".m.agent").last
        expect(last.locator(".approval-log")).to_contain_text("照你的設定，沒有先問")
        expect(last.locator(".said > .body")).to_have_text("找到了，答案是 42。")

        # Other languages and a phone keep it on one line too.
        phone = self.view(True)
        reply = phone.locator(".m.agent").last
        expect(reply.locator(".thought > summary b")).to_have_text("思考")
        self.assertTrue(reply.locator(".thought").evaluate("(e) => e.scrollWidth <= e.clientWidth"))
        phone.goto(self.url + "/?lang=en")
        expect(phone.locator(".m.agent").last.locator(".thought > summary b")).to_have_text("Thinking", timeout=30_000)
        expect(phone.locator("#approvalHint .ask")).to_have_text("Always allow")

    def test_claude_keeps_its_thought_line_after_it_finishes(self):
        cli = self.root / "claude-test"
        shutil.copyfile(ROOT / "tests" / "approval_cli.py", cli)
        cli.chmod(0o700)
        self.cfg["agents"]["claude"]["bin"] = str(cli)
        self.configure()
        page = self.view()
        # Its reply stays whole, even when it starts with the same word as the note before it.
        replies = (("thought", "答案是 42。", "先看一下資料夾。"), ("status", "Status: AR37 written.", "Status"))
        for scenario, text, note in replies:
            with self.subTest(scenario):
                (self.project / "file-1").unlink(missing_ok=True)  # the stand-in CLI creates it on every run
                (self.project / "scenario").write_text(scenario)
                self.api(self.base + "send", dict(agent="claude", text="check"))
                card = self.pending_card()
                # While it waits, the one line shows its newest step and the file it is about.
                expect(page.locator(".m.live .thought > summary")).to_have_text(re.compile(r"^思考\s*改\s*\S*file-1$"), timeout=15_000)
                self.api(self.base + f'runs/{card["run_id"]}/approvals/{card["approval_id"]}', {"decision": "allow_once"})
                expect(page.locator(".m.live")).to_have_count(0, timeout=15_000)
                reply = page.locator(".m.agent").last
                expect(reply.locator(".said > .body")).to_have_text(text, timeout=15_000)
                expect(reply.locator(".thought > summary")).to_have_text(re.compile(rf"^思考\s*{note}$"))
        page.reload()
        reply = page.locator(".m.agent").last
        expect(reply.locator(".said > .body")).to_have_text("Status: AR37 written.", timeout=30_000)
        expect(reply.locator(".thought > summary")).to_have_text(re.compile(r"^思考\s*Status$"))

    def test_emoji_stay_whole_on_both_sides_of_the_fold(self):
        (self.project / "d4-mode").write_text("emoji")
        page = self.view()
        page.locator('[data-a="gemini"]').click()
        self.api(self.base + "send", dict(agent="gemini", text="check", expected_policy_revision=self.api(self.route)["revision"]))
        note = re.compile(r"^思考\s*🔎 Checking sample\. 🙂👍$")
        live = page.locator(".m.live")
        expect(live.locator(".thought > summary")).to_have_text(note, timeout=15_000)
        expect(live.locator(".said > .body")).to_have_text("")  # nothing of the note slips below it while it waits
        card = self.pending_card()
        self.api(self.base + f'runs/{card["run_id"]}/approvals/{card["approval_id"]}', {"decision": "allow_once"})
        for view in ("done", "reloaded"):
            with self.subTest(view):
                if view == "reloaded":
                    page.reload()
                reply = page.locator(".m.agent").last
                expect(reply.locator(".said > .body")).to_have_text("AR37-456a3b ✅", timeout=30_000)
                expect(reply.locator(".thought > summary")).to_have_text(note)

    def test_companion_card_shows_the_setting_in_force(self):
        page = self.view()
        pill, card = page.locator('[data-a="gemini"]'), page.locator("#agentPopover")

        def look():
            page.mouse.move(1, 1)
            if card.is_visible():
                page.keyboard.press("Escape")
            expect(card).to_be_hidden()
            pill.hover()  # resting on a companion opens its card
            expect(card).to_be_visible()
            return card.locator(".approval-mode")

        expect(look()).to_contain_text("一律詢問")
        # Switched beside the message box: the card says the same, and never promises to ask.
        ask = page.locator("#approvalHint .ask")
        ask.click()
        page.locator('#askMenu [data-ask="allow"]').click()
        page.locator("#policyConfirm [value=enable]").click()
        expect(ask).to_have_text("一律同意", timeout=20_000)
        mode = look()
        expect(mode).to_contain_text("一律同意")
        expect(mode).not_to_contain_text("會先問你")
        expect(card.locator(".approval-mode.allow")).to_be_visible()
        # Changed in another tab while the card is open: it follows.
        policy = self.api(self.route)
        self.api(self.route, dict(mode="auto", expected_revision=policy["revision"], confirmed=True))
        expect(mode).to_contain_text("自動", timeout=15_000)
        page.reload()
        expect(page.locator("#pname")).to_have_text("demo", timeout=30_000)
        expect(ask).to_have_text("自動", timeout=20_000)
        expect(look()).to_contain_text("自動")
        mode.locator(".ask").click()
        page.locator('#askMenu [data-ask="manual"]').click()
        expect(ask).to_have_text("一律詢問")

    def test_settings_card_shows_the_setting_in_force(self):
        page = self.view()
        policy = self.api(self.route)
        self.api(self.route, dict(mode="allow", expected_revision=policy["revision"], confirmed=True))
        expect(page.locator("#approvalHint .ask")).to_have_text("一律同意", timeout=20_000)
        # Opened from the companion's card, settings says what the chat says, and never promises to ask.
        card = page.locator("#agentPopover")
        page.mouse.move(1, 1)
        if card.is_visible():
            page.keyboard.press("Escape")
        expect(card).to_be_hidden()
        page.locator('[data-a="gemini"]').hover()
        expect(card.locator("h3")).to_have_text("Antigravity")
        card.locator("[data-pop-settings]").click()
        line = page.locator("#sp-agent-gemini .approval-mode")
        expect(line).to_contain_text("一律同意")
        expect(line).not_to_contain_text("會先問你")
        expect(line).to_have_class(re.compile(r"\ballow\b"))
        expect(line.locator(".explain")).to_have_attribute("aria-label", "目前資料夾的設定。自動同意請求，辨識出高風險時才會問你。")
        # Changed in another tab while settings is open: only that line follows, so a half-typed field stays.
        page.locator("#spExtraHosts").evaluate("(e) => { e.value = 'still typing'; }")
        policy = self.api(self.route)
        self.api(self.route, dict(mode="auto", expected_revision=policy["revision"], confirmed=True))
        expect(line).to_contain_text("自動", timeout=15_000)
        expect(page.locator("#spExtraHosts")).to_have_value("still typing")
        line.locator(".ask").click()
        page.locator('#askMenu [data-ask="allow"]').click()
        page.locator("#policyConfirm [value=enable]").click()
        expect(line.locator(".ask")).to_have_text("一律同意")
        expect(page.locator("#spExtraHosts")).to_have_value("still typing")
        # Changed in settings itself, then back to the companion.
        page.locator('[data-sp-jump="sp-policy"]').click()
        page.locator('#sp-policy input[value="manual"]').click()
        expect(page.locator('#sp-policy input[value="manual"]')).to_be_checked(timeout=20_000)
        page.locator('[data-sp-jump="sp-agents"]').click()
        expect(line).to_contain_text("一律詢問")
        expect(line).not_to_have_class(re.compile(r"\b(auto|allow)\b"))
        page.reload()
        expect(page.locator("#pname")).to_have_text("demo", timeout=30_000)
        page.locator("#settingsBtn").click()
        page.locator('.cast [data-cast="gemini"]').click()
        expect(line).to_contain_text("一律詢問", timeout=20_000)

    def test_replayed_guide_keeps_first_message_when_policy_changes(self):
        page = self.view()
        page.locator("#settingsBtn").click()
        page.locator(".sp-guide").click()
        expect(page.locator(".first input")).to_be_visible(timeout=30_000)
        page.locator('[data-seat="codex"]').click()
        first = page.locator(".first input")
        first.fill("review before sending")
        policy = self.api(self.route)
        self.api(self.route, dict(mode="auto", expected_revision=policy["revision"], confirmed=True))
        expect(page.locator("#approvalHint")).to_contain_text("自動", timeout=15_000)
        first.press("Enter")
        expect(page.locator("#setup")).to_be_hidden(timeout=10_000)
        expect(page.locator("#input")).to_have_value("review before sending")
        self.assertEqual(self.api(self.base + "messages")["messages"], [])
        page.locator("#settingsBtn").click()
        page.locator(".sp-guide").click()
        expect(page.locator(".first input")).to_be_visible(timeout=30_000)
        expect(page.locator(".first + .risk")).to_contain_text("一般的事不會先問你")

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
            expect(page.locator("#policyProject")).to_have_value(pid)
            expect(page.locator('#sp-policy input[value="auto"]')).to_be_enabled(timeout=20_000)
        editor.locator('#sp-policy input[value="auto"]').click()
        editor.locator("#policyConfirm [value=enable]").click()
        for page in (editor, watcher):
            expect(page.locator('#sp-policy input[value="auto"]')).to_be_checked(timeout=20_000)
        self.assertEqual(self.api(self.route)["mode"], "manual")
        watcher.locator("#settingsPage .sp-x").click()
        expect(watcher.locator("#pname")).to_have_text("demo")
        expect(watcher.locator("#approvalHint .ask")).to_have_text("一律詢問")

    def test_other_tab_change_keeps_text_and_attachment_then_auto_receipt(self):
        desk = self.view()
        other = self.view()
        draft = other.locator("#input")
        draft.fill("check my attachment")
        other.locator("#fileInput").set_input_files(
            {"name": "draft.txt", "mimeType": "text/plain", "buffer": b"draft contents"})
        expect(other.locator("#pending .pend:not(.up):not(.bad)")).to_have_count(1)
        self.settings(desk)
        desk.locator('#sp-policy input[value="auto"]').click()
        desk.locator("#policyConfirm [value=enable]").click()
        expect(other.locator("#approvalHint")).to_contain_text("剛剛改過", timeout=15_000)
        other.locator("#sendBtn").click()
        expect(draft).to_have_value("check my attachment")
        expect(other.locator("#pending")).to_contain_text("draft.txt")
        self.assertEqual(self.api(self.base + "messages")["messages"], [])
        other.locator("#sendBtn").click()
        expect(other.locator(".approval-log")).to_contain_text("照你的設定，沒有先問", timeout=15_000)
        expect(other.locator(".approval")).to_have_count(0)
        self.assertTrue((self.project / "first").exists())
        self.wait_done(self.pid)
        other.reload()
        expect(other.locator(".approval-log")).to_contain_text("照你的設定，沒有先問", timeout=15_000)
