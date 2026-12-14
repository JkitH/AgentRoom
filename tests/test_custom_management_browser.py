"""Settings regressions in disposable Chrome profiles, with real local CLI processes.

Install the optional Python 'playwright' package in a test environment and Google
Chrome to include these cases in python3 -B -m unittest discover -s tests -v.
"""
from pathlib import Path
import sys
import unittest
from urllib.parse import parse_qs, urlsplit

from test_custom_agents import cli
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
        expect(second.locator(".cli-toggle")).to_have_text("已停用")
        route, response = held[0]
        # This older response still contains the second agent's enabled setting.
        self.assertTrue(next(r for r in response.json()["rows"] if r["agent"]["id"] == "second")["agent"]["enabled"])
        with self.page.expect_request(lambda req: urlsplit(req.url).path == "/api/agents"):
            route.fulfill(response=response)
        expect(first.locator(".cli-toggle")).to_have_text("已停用")
        expect(second.locator(".cli-toggle")).to_have_text("已停用")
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
        expect(self.page.locator("#cliTestHint")).to_contain_text("已移除")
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
        expect(self.page.locator("#cliFound")).to_contain_text("已找到執行檔")
        self.page.locator("#cliTestTab").click()
        self.assertIn(command, self.page.locator("#cliPreview").text_content())
        self.run_button.click()
        expect(self.status).to_have_text("測試成功")
        self.page.locator("#cliSave").click()
        expect(self.page.locator(".cli-card h3")).to_have_text("新名稱")
        row, = self.api("custom-agents")["rows"]
        self.assertEqual(row["agent"]["command"], command)
        self.assertTrue(row["executable"]["available"])
