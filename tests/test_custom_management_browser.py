"""Settings regressions in disposable Chrome profiles, with real local CLI processes.

Install the optional Python 'playwright' package in a test environment and Google
Chrome to include these cases in python3 -B -m unittest discover -s tests -v.
"""
from pathlib import Path
import re
import sys
import unittest
from urllib.parse import parse_qs, urlsplit

from test_custom_agents import cli
from test_hermes_approvals import setup_hermes
from test_project_locations import ProjectService, ROOT

try:
    from playwright.sync_api import expect, sync_playwright
except ModuleNotFoundError as exc:
    if exc.name != "playwright":
        raise
    sync_playwright = None


@unittest.skipUnless(sync_playwright, "Browser tests require Python Playwright and Google Chrome")
class CustomManagementBrowser(ProjectService):
    script = str(ROOT / "examples/custom_agents/demo_text.py")

    @classmethod
    def setUpClass(cls):
        driver = sync_playwright().start()
        cls.addClassCleanup(driver.stop)
        cls.browser = driver.chromium.launch(channel="chrome")
        cls.addClassCleanup(cls.browser.close)

    def setUp(self):
        super().setUp()
        self.context = self.browser.new_context(locale="zh-TW")
        self.addCleanup(self.context.close)
        self.page = self.context.new_page()
        self.run_button = self.page.locator("#cliRun")
        self.stop_button = self.page.locator("#cliStop")
        self.status = self.page.locator("#cliStatus")
        self.output = self.page.locator("#cliOutput")

    def open_settings(self, page):
        page.goto(self.url)
        page.locator("#settingsBtn").click()
        page.locator('[data-sp-jump="sp-custom"]').click()
        expect(page.locator("#cliAdd")).to_be_enabled()

    def seed(self, *agents):
        self.cfg["custom_agents"] = list(agents)
        self.configure()
        self.open_settings(self.page)

    def interrupt_stream(self):
        # Hold the second chunk until the browser has observed the disconnection.
        self.release = self.home / "continue"
        script = ("from pathlib import Path\nimport sys, time\nmessage = sys.stdin.read()\n"
                  "print('第一段', end='', flush=True)\n"
                  "while not Path(sys.argv[1]).exists(): time.sleep(.02)\n"
                  "print('\\n第二段\\n' + message, end='')")
        agent = cli("demo", "text", "-uc", script, str(self.release))
        self.seed(agent)
        self.page.locator(".cli-try").click()
        starts = []

        def record_start(request):
            if request.method == "POST" and urlsplit(request.url).path.endswith("/tests"):
                starts.append(request.post_data_json["test_id"])

        self.page.on("request", record_start)

        def interrupt_after_first_chunk(route):
            offset = int(parse_qs(urlsplit(route.request.url).query)["offset"][0])
            if offset:
                route.abort()
            else:
                route.continue_()

        polls = "**/api/custom-agents/tests/*?offset=*"
        self.page.route(polls, interrupt_after_first_chunk)
        self.run_button.click()
        expect(self.output).to_contain_text("第一段")
        expect(self.status).to_contain_text("重新連線")
        expect(self.run_button).to_be_disabled()
        expect(self.stop_button).to_be_visible()
        expect(self.stop_button).to_be_enabled()
        self.assertEqual(len(starts), 1)
        return polls, starts

    def test_reconnect_resumes_same_test_from_last_offset(self):
        polls, starts = self.interrupt_stream()
        before = self.output.text_content()
        self.release.touch()
        self.page.unroute(polls)
        expect(self.status).to_have_text("測試成功")
        prompt = self.page.locator("#cliPrompt").input_value()
        expected = before + "\n第二段\n" + prompt
        self.assertEqual(len(starts), 1)
        self.assertEqual(self.output.text_content(), expected)
        self.assertEqual(self.api("custom-agents/tests/" + starts[0])["output"], expected)

    def test_approval_notice_in_settings_draft_and_test_directory(self):
        pid = self.api("projects", {"host": "local", "path": str(self.project)})["project"]["id"]
        self.seed(cli("plain", "text", "-u", self.script, "0"), cli("events", "jsonl"))
        cards = self.page.locator(".cli-card .approval-mode")
        expect(cards).to_have_count(2)
        expect(cards.first).to_contain_text("不會先問你")
        expect(cards.last).to_contain_text("可能直接改檔案")
        self.page.locator(".cli-edit").first.click()
        expect(self.page.locator("#cliSetupApproval")).to_contain_text("照自己原本的設定做事")
        self.page.locator("#cliTestTab").click()
        warning = self.page.locator("#cliTestApproval")
        expect(warning).to_contain_text("從一個暫時的資料夾開始跑")
        self.page.locator("#cliProject").select_option(pid)
        expect(warning).to_contain_text("在你選的資料夾裡跑")
        expect(self.page.locator("#cliCwd")).to_have_text(str(self.project))
        expect(self.run_button).to_be_enabled()
        self.assertEqual(self.api("custom-agents")["running"], [])
        self.run_button.click()
        expect(self.status).to_have_text("測試成功")
        self.assertEqual(self.api(f"projects/{pid}/messages")["messages"], [])

    def test_approval_notice_follows_mobile_selection_and_mentions(self):
        pid = self.api("projects", {"host": "local", "path": str(self.project)})["project"]["id"]
        self.cfg["custom_agents"] = [cli("plain", "text", "-c", "import sys; print(sys.stdin.read())")]
        self.cfg["agents"]["hermes"]["nicknames"] = {"native": "阿紫"}
        self.configure()
        self.page.set_viewport_size({"width": 390, "height": 844})
        self.page.goto(self.url + "/?lang=zh-CN")
        page = self.page
        hint = page.locator("#approvalHint")
        text = page.locator("#input")
        expect(page.locator("#pname")).to_have_text("demo", timeout=30_000)
        page.locator('[data-a="claude"]').click()
        expect(hint.locator("strong, .ask")).to_have_text("一律询问")
        text.fill("@阿紫 check")
        expect(hint).to_contain_text("不会先问你")
        expect(hint).to_contain_text("阿紫")
        expect(hint.locator(".explain")).to_have_attribute("data-tip", re.compile("Hermes"))
        text.fill("@claude @gemini compare")
        expect(hint).to_contain_text("大家只看不改")
        text.fill("@hermes keep this literal")
        page.locator('[data-a="plain"]').click()
        expect(hint).to_contain_text("不会先问你")
        self.assertTrue(page.evaluate("document.documentElement.scrollWidth <= innerWidth"))
        self.assertEqual(self.api(f"projects/{pid}/messages")["messages"], [])
        page.locator("#sendBtn").click()
        expect(page.locator("#input")).to_have_value("")
        self.assertEqual(self.wait_done(pid)["text"].strip(), "@hermes keep this literal")
        page.locator('[data-a="hermes"]').click()
        expect(hint).to_contain_text("不会先问你")
        page.locator('[data-a="codex"]').click()
        expect(hint.locator("strong, .ask")).to_have_text("一律询问")

    def test_approval_change_preserves_draft_before_legacy_execution(self):
        pid = setup_hermes(self)
        page = self.page
        page.goto(self.url)
        expect(page.locator("#pname")).to_have_text("demo", timeout=30_000)
        page.locator('[data-a="hermes"]').click()
        hint = page.locator("#approvalHint")
        expect(hint.locator("strong, .ask")).to_have_text("一律詢問")
        draft = page.locator("#input")
        draft.fill("HERMES_ENV_TEST")
        # The local gateway disappears before the client refreshes its catalog.
        del self.cfg["agents"]["hermes"]["native_gateway"]
        self.configure()
        with page.expect_response(f"{self.url}/api/projects/{pid}/send") as sent:
            page.locator("#sendBtn").click()
        self.assertEqual(sent.value.status, 409)
        expect(hint).to_contain_text("不會先問你")
        expect(draft).to_have_value("HERMES_ENV_TEST")
        self.assertEqual(self.api(f"projects/{pid}/messages")["messages"], [])
        draft.fill("@小紫 check")
        expect(hint.locator("strong, .ask")).to_have_text("一律詢問")
        draft.fill("HERMES_ENV_TEST")
        expect(hint).to_contain_text("不會先問你")
        with page.expect_response(f"{self.url}/api/projects/{pid}/send") as sent:
            draft.press("Enter")
        self.assertEqual(sent.value.status, 200)
        self.assertEqual(self.wait_done(pid)["text"], "1")

    def test_focus_refresh_does_not_retarget_a_renamed_hermes_draft(self):
        pid = setup_hermes(self)
        del self.cfg["agents"]["hermes"]["native_gateway"]
        self.configure()
        self.api("agents/refresh?pid=" + pid, {})
        page = self.page
        page.goto(self.url + "/?lang=zh-TW")
        expect(page.locator("#pname")).to_have_text("demo", timeout=30_000)
        page.locator('[data-a="hermes"]').click()
        hint, draft = page.locator("#approvalHint"), page.locator("#input")
        expect(hint).to_contain_text("不會先問你")
        draft.fill("@小紫 HERMES_ENV_TEST")
        expect(hint.locator("strong, .ask")).to_have_text("一律詢問")
        self.api("agents/hermes/nickname", {"key": "instance:box", "nickname": "小藍"})
        page.evaluate('window.dispatchEvent(new Event("focus"))')
        expect(hint).to_contain_text("收件的夥伴變了", timeout=20_000)
        draft.press("Enter")
        expect(draft).to_have_value("@小紫 HERMES_ENV_TEST")
        # Editing the body or trying again must not send the literal @name to legacy Hermes.
        draft.fill("@小紫 HERMES_ENV_TEST again")
        page.locator("#sendBtn").click()
        expect(draft).to_have_value("@小紫 HERMES_ENV_TEST again")
        self.assertEqual(self.api(f"projects/{pid}/messages")["messages"], [])
        (self.project / "d3-mode").write_text("restricted")
        draft.fill("@小藍 HERMES_ENV_TEST")
        expect(hint.locator("strong, .ask")).to_have_text("一律詢問")
        with page.expect_response(f"{self.url}/api/projects/{pid}/send") as sent:
            draft.press("Enter")
        self.assertEqual(sent.value.status, 200)
        self.assertEqual(sent.value.request.post_data_json["expected_recipient"], "instance:box")
        page.locator(".approval").get_by_role("button", name="拒絕").click()
        self.assertEqual(self.wait_done(pid)["approvals"][0]["status"], "denied")

    def test_renamed_mention_cannot_turn_a_group_draft_into_a_single_send(self):
        pid = setup_hermes(self)
        page = self.page
        page.goto(self.url + "/?lang=zh-TW")
        expect(page.locator("#pname")).to_have_text("demo", timeout=30_000)
        page.locator('[data-a="claude"]').click()
        self.check_renamed_group(pid, "instance:box")

    def test_renamed_mention_cannot_fall_back_to_manually_selected_participants(self):
        self.cfg["agents"]["hermes"]["nicknames"] = {"native": "小紫"}
        self.configure()
        (self.project / "release").touch()
        pid = self.api("projects", {"host": "local", "path": str(self.project)})["project"]["id"]
        self.api("agents/refresh?pid=" + pid, {})
        page = self.page
        page.goto(self.url + "/?lang=zh-TW")
        expect(page.locator("#pname")).to_have_text("demo", timeout=30_000)
        page.locator('[data-a="codex"]').click()
        page.locator("#modeBtn").click()
        page.locator(".pair-toggle").click()
        draft = page.locator("#input")
        draft.fill("compare")
        page.locator("#modeBtn").click()
        page.locator("[data-pick-members]").click()
        page.locator('[data-participant="gemini"]').click()
        page.keyboard.press("Escape")
        expect(page.locator('[data-a="gemini"]')).to_have_attribute("aria-pressed", "true")
        expect(page.locator("#approvalHint")).to_contain_text("大家只看不改")
        expect(page.locator("#sendBtn")).to_be_enabled()
        self.check_renamed_group(pid, "native")
        draft.fill("@claude @小藍 ANALYSIS_TEST")
        with page.expect_response(f"{self.url}/api/projects/{pid}/send") as sent:
            draft.press("Enter")
        self.assertEqual(sent.value.status, 200)
        self.assertEqual(sent.value.request.post_data_json["agents"], ["claude", "hermes"])
        self.assertEqual(sent.value.request.post_data_json["expected_recipient"], "native")
        self.wait_done(pid, 15)

    def check_renamed_group(self, pid, key):
        page = self.page
        draft = page.locator("#input")
        draft.fill("@claude @小紫 check")
        expect(page.locator("#approvalHint")).to_contain_text("大家只看不改")
        expect(page.locator("#approvalHint .changed")).to_have_count(0)
        self.api("agents/hermes/nickname", {"key": key, "nickname": "小藍"})
        page.evaluate('window.dispatchEvent(new Event("focus"))')
        expect(page.locator("#approvalHint")).to_contain_text("收件的夥伴變了", timeout=20_000)
        draft.press("Enter")
        expect(draft).to_have_value("@claude @小紫 check")
        draft.fill("@claude @小紫 check again")
        expect(page.locator("#sendBtn")).to_be_disabled()
        draft.press("Enter")
        expect(draft).to_have_value("@claude @小紫 check again")
        self.assertEqual(self.api(f"projects/{pid}/messages")["messages"], [])
        draft.fill("@claude @小藍 check")
        expect(page.locator("#approvalHint .changed")).to_have_count(0)

    def test_late_rejection_preserves_new_draft_and_recovers_old_attachments(self):
        pid = setup_hermes(self)
        page = self.page
        page.goto(self.url + "/?lang=zh-TW")
        expect(page.locator("#pname")).to_have_text("demo", timeout=30_000)
        draft = page.locator("#input")
        draft.fill("@小紫 original message")
        url = f"{self.url}/api/projects/{pid}/send"
        held = []
        page.route(url, lambda route: held.append(route))

        def attach(name):
            page.locator("#fileInput").set_input_files(
                {"name": name, "mimeType": "text/plain", "buffer": b"attachment"})
            expect(page.locator("#pending .pend:not(.up):not(.bad)").filter(has_text=name)).to_be_visible()

        attach("first.txt")
        with page.expect_request(url):
            draft.press("Enter")
        expect(draft).to_have_value("")
        self.api("agents/hermes/nickname", {"key": "instance:box", "nickname": "小藍"})
        draft.fill("second message")
        attach("second.txt")
        with page.expect_response(url) as sent:
            held[0].continue_()
        self.assertEqual(sent.value.status, 409)
        expect(page.locator("#toast")).to_contain_text("暱稱")
        expect(draft).to_have_value("second message")
        expect(page.locator("#pending .pend span")).to_have_text(["second.txt"])
        restore = page.locator("#restoreDraft")
        expect(restore).to_be_disabled()
        draft.fill("")
        expect(restore).to_be_disabled()
        page.locator("#pending .rm").click()
        restore.click()
        expect(draft).to_have_value("@小紫 original message")
        expect(page.locator("#pending .pend span")).to_have_text(["first.txt"])
        expect(page.locator("#approvalHint")).to_contain_text("收件的夥伴變了")
        expect(restore).to_be_hidden()
        self.assertEqual(self.api(f"projects/{pid}/messages")["messages"], [])

    def test_failed_draft_is_available_only_in_the_original_project(self):
        other = self.home / "other"
        other.mkdir()
        second = self.api("projects", {"host": "local", "path": str(other)})["project"]["id"]
        first = setup_hermes(self)
        page = self.page
        page.goto(self.url + "/?lang=zh-TW")
        expect(page.locator("#pname")).to_have_text("demo", timeout=30_000)
        url = f"{self.url}/api/projects/{first}/send"
        held = []
        page.route(url, lambda route: held.append(route))
        draft = page.locator("#input")
        draft.fill("@小紫 original message")
        with page.expect_request(url):
            draft.press("Enter")
        page.locator(f'.proj[data-id="{second}"]').click()
        expect(page.locator("#pname")).to_have_text("other")
        with page.expect_response(url):
            held[0].fulfill(status=409, json={"error": "送出失敗"})
        expect(draft).to_have_value("")
        expect(page.locator("#restoreDraft")).to_be_hidden()
        page.locator(f'.proj[data-id="{first}"]').click()
        expect(page.locator("#pname")).to_have_text("demo")
        page.locator("#restoreDraft").click()
        expect(draft).to_have_value("@小紫 original message")

    def test_focus_refresh_does_not_accept_legacy_mode_for_an_existing_draft(self):
        self.check_held_enter("#input")

    def test_held_enter_on_send_button_does_not_confirm_mode_change(self):
        self.check_held_enter("#sendBtn")

    def check_held_enter(self, focus):
        pid = setup_hermes(self)
        page = self.page
        page.goto(self.url + "/?lang=zh-TW")
        expect(page.locator("#pname")).to_have_text("demo", timeout=30_000)
        page.locator('[data-a="hermes"]').click()
        hint, draft = page.locator("#approvalHint"), page.locator("#input")
        expect(hint.locator("strong, .ask")).to_have_text("一律詢問")
        draft.fill("HERMES_ENV_TEST")
        del self.cfg["agents"]["hermes"]["native_gateway"]
        self.configure()
        page.evaluate('window.dispatchEvent(new Event("focus"))')
        expect(hint).to_contain_text("不會先問你", timeout=20_000)
        # Neither a background refresh nor keyboard auto-repeat confirms a downgrade.
        page.locator(focus).focus()
        page.keyboard.down("Enter")
        page.keyboard.down("Enter")
        page.keyboard.up("Enter")
        expect(page.locator("#toast")).to_contain_text("問你的方式變了")
        expect(draft).to_have_value("HERMES_ENV_TEST")
        self.assertEqual(self.api(f"projects/{pid}/messages")["messages"], [])
        with page.expect_response(f"{self.url}/api/projects/{pid}/send") as sent:
            page.locator("#sendBtn").click()
        self.assertEqual(sent.value.status, 200)
        self.assertEqual(sent.value.request.post_data_json["expected_approval"], "legacy_hermes")
        self.assertEqual(self.wait_done(pid)["text"], "1")

    def test_stop_while_output_is_unavailable(self):
        polls, starts = self.interrupt_stream()
        self.stop_button.click()
        self.page.unroute(polls)
        expect(self.status).to_have_text("已停止")
        self.assertEqual(len(starts), 1)
        self.assertEqual(self.api("custom-agents/tests/" + starts[0])["status"], "stopped")
        expect(self.run_button).to_be_enabled()

    def test_recover_when_start_reply_is_lost(self):
        events = str(ROOT / "examples/custom_agents/demo_events.py")
        self.seed(cli("demo", "jsonl", "-u", events, "0"))
        self.page.locator(".cli-try").click()
        starts = []

        def lose_reply(route):
            starts.append(route.request.post_data_json["test_id"])
            self.assertTrue(route.fetch().ok)
            route.abort()

        self.page.route("**/api/custom-agents/tests", lose_reply)
        self.run_button.click()
        expect(self.status).to_have_text("測試成功")
        self.assertEqual(len(starts), 1)
        self.assertEqual(self.api("custom-agents/tests/" + starts[0])["output"], self.output.text_content())

    def test_out_of_order_saves_keep_both_toggles_off(self):
        self.seed(cli("first", "text", "-V"), cli("second", "text", "-V"))
        first = self.page.locator(".cli-card").filter(has_text="Python first")
        second = self.page.locator(".cli-card").filter(has_text="Python second")
        held = []

        def hold_first_reply(route):
            response = route.fetch()
            self.assertTrue(response.ok)
            held.append((route, response))

        self.page.route("**/entries/first", hold_first_reply)
        first.locator(".cli-toggle").click()
        self.page.wait_for_function("""async () => {
            const catalog = await api('/custom-agents');
            return !catalog.rows.find(row => row.agent.id === 'first').agent.enabled;
        }""")
        with self.page.expect_response(lambda r: urlsplit(r.url).path.endswith("/entries/second")):
            second.locator(".cli-toggle").click()
        expect(second.locator(".cli-toggle")).to_contain_text("先休息")
        route, response = held[0]
        # This older response still contains the second agent's enabled setting.
        self.assertTrue(next(r for r in response.json()["rows"] if r["agent"]["id"] == "second")["agent"]["enabled"])
        with self.page.expect_request(lambda req: urlsplit(req.url).path == "/api/agents"):
            route.fulfill(response=response)
        expect(first.locator(".cli-toggle")).to_contain_text("先休息")
        expect(second.locator(".cli-toggle")).to_contain_text("先休息")
        self.assertEqual([r["agent"]["enabled"] for r in self.api("custom-agents")["rows"]], [False, False])

    def test_removed_editor_is_blocked_and_new_draft_can_run(self):
        self.api("projects", {"host": "local", "path": str(self.project)})
        self.seed(cli("saved", "text", "-u", self.script, "0"))
        self.page.locator(".cli-try").click()
        other = self.context.new_page()
        self.open_settings(other)
        other.once("dialog", lambda dialog: dialog.accept())
        other.locator(".cli-remove").click()
        expect(self.page.locator(".cli-card")).to_have_count(0)
        expect(self.run_button).to_be_disabled()
        expect(self.page.locator("#cliTestHint")).to_contain_text("已經離開")
        self.page.locator("#cliCancel").click()
        self.page.locator("#cliAdd").click()
        self.page.locator("#cliName").fill("New draft")
        self.page.locator("#cliCommand").fill("python3")
        for arg in ["-u", self.script, "0"]:
            self.page.locator("#cliAddArg").click()
            self.page.locator("#cliArgs textarea").last.fill(arg)
        self.page.locator("#cliTestTab").click()
        self.run_button.click()
        expect(self.status).to_have_text("測試成功")
        expect(self.output).to_contain_text("第二段")
        self.assertEqual(self.api("custom-agents")["rows"], [])

    def test_server_rejects_removed_editor_before_catalog_refresh(self):
        # Without an open room this window has no project event subscription.
        self.seed(cli("saved", "text", "-u", self.script, "0"))
        self.page.locator(".cli-try").click()
        other = self.context.new_page()
        self.open_settings(other)
        other.once("dialog", lambda dialog: dialog.accept())
        other.locator(".cli-remove").click()
        expect(other.locator(".cli-card")).to_have_count(0)
        with self.page.expect_response("**/api/custom-agents/tests") as response:
            self.run_button.click()
        self.assertEqual(response.value.status, 409)
        expect(self.page.locator("#cliError")).to_contain_text("設定已變更")
        expect(self.run_button).to_be_disabled()
        self.assertEqual(self.api("custom-agents")["running"], [])

    def test_rename_preserves_legacy_executable_with_line_breaks(self):
        command = str(self.home / "第一行\r\n第二行\nPython")
        Path(command).symlink_to(sys.executable)
        self.seed(dict(cli("legacy", "text", "-u", self.script, "0"), command=command))
        self.page.locator(".cli-edit").click()
        self.page.locator("#cliName").fill("新名稱")
        self.page.locator("#cliCheck").click()
        expect(self.page.locator("#cliFound")).to_contain_text("找到了")
        self.page.locator("#cliTestTab").click()
        self.assertIn(command, self.page.locator("#cliPreview").text_content())
        self.run_button.click()
        expect(self.status).to_have_text("測試成功")
        self.page.locator("#cliSave").click()
        expect(self.page.locator(".cli-card h3")).to_have_text("新名稱")
        row, = self.api("custom-agents")["rows"]
        self.assertEqual(row["agent"]["command"], command)
        self.assertTrue(row["executable"]["available"])
