"""One message, several jobs: parsing, order, access and the real room on both computers."""
import json
import os
import shutil
import subprocess
import sys
import time
import unittest
import urllib.error

from test_custom_agents import cli
from test_project_locations import ROOT, ProjectService
import test_remote_approvals as remote
from test_remote_approvals import RemoteService

try:
    from playwright.sync_api import expect, sync_playwright
except ModuleNotFoundError as exc:
    if exc.name != "playwright":
        raise
    sync_playwright = None

BROWSER = unittest.skipUnless(sync_playwright, "Browser tests require Python Playwright and Google Chrome")
APPROVAL = {"claude": "interactive", "codex": "interactive", "gemini": "interactive", "hermes": "legacy_handoff"}


def step(agent, text, readonly=False, **override):
    return {"agent": agent, "text": text, "readonly": readonly,
            "expected_recipient": "native" if agent == "hermes" else agent,
            "expected_approval": "readonly" if readonly else APPROVAL.get(agent, "custom_cli"), **override}


class Assigned(ProjectService):
    def setUp(self):
        super().setUp()
        self.pid = self.api("projects", {"host": "local", "path": str(self.project)})["project"]["id"]
        self.base = f"projects/{self.pid}/"
        self.api("agents/refresh?pid=" + self.pid, {})

    def assign(self, *steps, text="@… all of it", context="", **body):
        return self.api(self.base + "send", dict(text=text, context=context, steps=list(steps), **body))["message"]

    def refused(self, *steps, code=409, **body):
        with self.assertRaises(urllib.error.HTTPError) as exc:
            self.assign(*steps, **body)
        self.assertEqual(exc.exception.code, code)
        self.assertEqual(self.api(self.base + "messages")["messages"], [])
        return json.load(exc.exception)["error"]

    def replies(self, msg):
        self.wait_done(self.pid)
        return [m for m in self.api(self.base + "messages")["messages"] if m.get("request_id") == msg["id"]]

    def prompts(self, name="plain"):
        """A custom companion that repeats what it was given."""
        self.cfg["custom_agents"] = [cli(name, "text", "-c", "import sys; print(sys.stdin.read())")]
        self.configure()

    def test_steps_run_in_order_and_pass_results_on(self):
        self.prompts()
        (self.project / "release").touch()
        msg = self.assign(step("claude", "SINGLE_EDIT_TEST find the path"), step("codex", "ANALYSIS_TEST look at it", True),
                          step("plain", "put it together"), context="Background facts",
                          text="Background facts @claude SINGLE_EDIT_TEST find the path @codex …")
        self.assertEqual([s["name"] for s in msg["steps"]], ["Claude", "Codex", "Python plain"])
        self.assertTrue(msg["text"].startswith("Background facts @claude"))
        replies = self.replies(msg)
        self.assertEqual([m["agent"] for m in replies], ["claude", "codex", "plain"])
        self.assertEqual([m["step"]["index"] for m in replies], [0, 1, 2])
        self.assertEqual([m["step"]["readonly"] for m in replies], [False, True, False])
        self.assertFalse([m for m in replies if m.get("error") or m.get("limit_reached")], replies)
        self.assertTrue((self.project / "single.txt").exists())
        prompt = replies[-1]["text"]
        for part in ("Background facts", "1. Claude：SINGLE_EDIT_TEST find the path", "【Claude 的結果】\n" + str(self.project),
                     "【Codex 的結果】\nCodex started and finished", "【你的工作】\nput it together", "負責第 3 段"):
            self.assertIn(part, prompt)

    def test_group_cannot_switch_the_selected_hermes_instance(self):
        with self.assertRaises(urllib.error.HTTPError) as exc:
            self.api(self.base + "send", {"agents": ["hermes", "claude"], "text": "ANALYSIS_TEST",
                                          "expected_recipient": "instance:other"})
        self.assertEqual(exc.exception.code, 409)
        self.assertIn("Hermes", json.load(exc.exception)["error"])
        self.assertEqual(self.api(self.base + "messages")["messages"], [])

    def test_the_same_companion_can_return_and_replies_never_dispatch(self):
        self.prompts()
        # RELAY_TEST makes the fixture answer "@Antigravity 請繼續", which would normally hand the work over.
        msg = self.assign(step("claude", "RELAY_TEST"), step("codex", "check"), step("claude", "RELAY_TEST again"))
        replies = self.replies(msg)
        self.assertEqual([m["agent"] for m in replies], ["claude", "codex", "claude"])
        self.assertTrue(replies[0]["text"].startswith("@Antigravity"))
        self.assertFalse([m for m in replies if m.get("error") or m.get("limit_reached")], replies)

    def test_failure_and_stop_leave_the_rest_undone(self):
        self.cfg["custom_agents"] = [cli("broken", "text", "-c", "import sys; print('partial'); sys.exit(3)")]
        self.configure()
        msg = self.assign(step("broken", "try"), step("claude", "SINGLE_EDIT_TEST"))
        reply, = self.replies(msg)
        self.assertIn("3", reply["error"])
        self.assertFalse((self.project / "single.txt").exists())
        msg = self.assign(step("codex", "WAIT_FOR_STOP"), step("claude", "SINGLE_EDIT_TEST"))
        time.sleep(.5)
        self.api(self.base + "stop", {"request_id": msg["id"]})
        reply, = self.replies(msg)
        self.assertTrue(reply["stopped"])
        self.assertFalse((self.project / "single.txt").exists())

    def test_older_hermes_asks_before_taking_over(self):
        msg = self.assign(step("claude", "find it"), step("hermes", "HANDOFF_LEGACY_TEST"), step("codex", "finish"))
        for decision in ("deny", "allow_run"):
            for _ in range(200):
                cards = [a for r in self.api(self.base + "messages")["runs"] for a in r["approvals"] if a["status"] == "pending"]
                if cards:
                    break
                time.sleep(.05)
            card, = cards
            self.assertEqual((card["operation_type"], card["phase"], card["handoff_from"]), ("legacy_handoff", "assigned", "Claude"))
            self.assertFalse((self.project / "legacy-started").exists())
            self.api(self.base + f"runs/{card['run_id']}/approvals/{card['approval_id']}", {"decision": decision})
            replies = self.replies(msg)
            if decision == "deny":
                self.assertEqual([m["agent"] for m in replies], ["claude", "hermes"])
                msg = self.assign(step("claude", "find it"), step("hermes", "HANDOFF_LEGACY_TEST"), step("codex", "finish"))
        self.assertEqual([m["agent"] for m in replies], ["claude", "hermes", "codex"])

    def test_nothing_starts_unless_every_step_matches_what_was_shown(self):
        self.prompts()
        fine = step("claude", "SINGLE_EDIT_TEST")
        for bad in ([fine], [fine] * 9, [fine, step("codex", "  ")], [fine, step("codex", "x", "yes")], [fine, "codex"], "x",
                    [fine, dict(step("codex", "x"), agent=None)], [fine, dict(step("codex", "x"), mention=["a"])]):
            self.assertIn("分派", self.refused(*bad, code=400))
        self.refused(fine, step("codex", "x"), code=400, agents=["claude", "codex"])
        self.assertIn("不認識", self.refused(fine, step("nobody", "x")))
        self.assertIn("收件的夥伴變了", self.refused(fine, step("codex", "x", expected_recipient="claude")))
        self.assertIn("問你的方式變了", self.refused(fine, step("codex", "x", expected_approval="readonly")))
        self.assertIn("問你的方式變了", self.refused(fine, step("codex", "x", True, expected_approval="interactive")))
        self.assertIn("已變更", self.refused(fine, step("codex", "x", expected_remote_revision="a" * 64)))
        self.assertIn("暱稱", self.refused(fine, step("hermes", "x", mention="沒有這位")))
        self.assertIn("只看", self.refused(fine, step("plain", "x", True)))
        self.cfg["agents"]["codex"]["enabled"] = False
        self.configure()
        self.assertIn("關閉", self.refused(fine, step("codex", "x")))
        self.assertFalse((self.project / "single.txt").exists())

    def test_a_change_during_the_first_step_stops_before_the_next(self):
        self.cfg["agents"]["hermes"]["nicknames"] = {"native": "小紫"}
        self.cfg["custom_agents"] = [cli("slow", "text", "-c", "import pathlib, time\nwhile not pathlib.Path('go').exists(): time.sleep(.05)\nprint('done')")]
        self.configure()
        msg = self.assign(step("slow", "wait"), step("hermes", "HANDOFF_LEGACY_TEST", mention="小紫"))
        self.assertEqual(msg["steps"][1]["name"], "小紫")
        self.api("agents/hermes/nickname", {"key": "native", "nickname": "小藍"})
        (self.project / "go").touch()
        reply, = self.replies(msg)
        self.assertIn("小紫 沒有接手", reply["error"])
        self.assertFalse((self.project / "legacy-started").exists())


class RemoteAssigned(RemoteService):
    def setUp(self):
        super().setUp()
        shutil.copyfile(self.cli, self.peer)
        catalog = self.api("agents?pid=" + self.pid)
        self.group = catalog["group_revision"]
        self.catalog = catalog["agents"]

    def step(self, agent, text, readonly=False):
        revision = self.group if readonly else self.catalog[agent]["approval"]["remote_revision"]
        return step(agent, text, readonly, expected_approval="readonly" if readonly else "ssh_interactive",
                    expected_remote_revision=revision)

    def assign(self, *steps):
        return self.api(self.base + "send", {"text": "all", "steps": list(steps)})["message"]

    def test_reader_then_writer_ask_on_the_paired_computer(self):
        (self.mini / "release").touch()
        msg = self.assign(self.step("codex", "ANALYSIS_TEST look", True), self.step("claude", "SSH_APPROVAL_CHAIN put it together"),
                          self.step("codex", "ANALYSIS_TEST check", True))
        card, = self.cards()
        self.assertEqual((card["agent"], card["remote_target"], card["phase"]), ("claude", self.target, "assigned"))
        before = [m for m in self.api(self.base + "messages")["messages"] if m.get("request_id") == msg["id"]]
        self.assertEqual([m["text"] for m in before], ["Codex started and finished"])
        self.decide(card, "allow_once")
        self.wait_done(self.pid)
        replies = [m for m in self.api(self.base + "messages")["messages"] if m.get("request_id") == msg["id"]]
        self.assertEqual([(m["agent"], m["step"]["readonly"]) for m in replies], [("codex", True), ("claude", False), ("codex", True)])
        self.assertFalse([m for m in replies if m.get("error")], replies)
        self.assertEqual(replies[1]["text"], str(self.mini))

    break_link, tries = remote.Reconnect.break_link, property(lambda self: self.root / "tries")

    def live(self, run, action, agent):
        return self.api(self.base + "live", dict(
            action=action, run_id=run["run_id"], request_id=run["request_id"], revision=run["live"]["revision"], agent=agent,
            expected_policy_revision=self.api(self.base + "messages")["policy"]["revision"], expected_recipient=agent,
            expected_approval="ssh_interactive", expected_remote_revision=self.catalog[agent]["approval"]["remote_revision"]))

    def test_a_lost_connection_keeps_the_plan_and_ends_the_old_run_before_going_on(self):
        self.break_link(255, "Broken pipe", times=1, after_start=True, verbs=("run-interactive",))
        self.assign(self.step("claude", "SSH_APPROVAL_CHAIN"), self.step("codex", "ANALYSIS_TEST check", True))
        self.wait_done(self.pid)
        room = self.api(self.base + "messages")
        self.assertIn("結果未知", room["messages"][-1]["error"])
        paused = room["paused"]
        self.assertEqual((paused["live"]["index"], paused["live"]["blocked"]), (0, "failed"))
        # Something of that run is still working over there. Nobody may write next to it.
        left = subprocess.Popen(["sleep", "60"], start_new_session=True)
        self.addCleanup(left.kill)
        runs = self.gate / "runs"
        runs.mkdir(exist_ok=True)
        (runs / (paused["run_id"] + ".pid")).write_text(str(left.pid))
        relay = self.ssh.read_text()
        self.ssh.write_text(f"#!{sys.executable}\nraise SystemExit(255)\n")
        with self.assertRaises(urllib.error.HTTPError) as err:
            self.live(paused, "resume", "claude")
        self.assertIn("還連不上另一台電腦", json.load(err.exception)["error"])
        self.assertIsNone(left.poll())
        self.assertIsNotNone(self.api(self.base + "messages")["paused"])
        self.ssh.write_text(relay)
        (self.mini / "release").touch()
        self.live(paused, "resume", "claude")
        self.assertIsNotNone(left.wait(10))
        card, = self.cards()
        self.decide(card, "allow_once")
        self.wait_done(self.pid)
        room = self.api(self.base + "messages")
        self.assertIsNone(room["paused"])
        self.assertEqual([bool(m.get("error")) for m in room["messages"] if m.get("step")], [True, False, False])

    def test_stop_ignores_a_number_from_before_the_computer_restarted(self):
        other = subprocess.Popen(["sleep", "60"], start_new_session=True)
        self.addCleanup(other.kill)
        old = self.gate / "runs" / ("a" * 16 + ".pid")
        old.parent.mkdir(exist_ok=True)
        old.write_text(str(other.pid))
        os.utime(old, (1, 1))
        subprocess.run([sys.executable, str(self.gate / "gate.py")], check=True,
                       env={**os.environ, "HOME": str(self.mini.parent), "SSH_ORIGINAL_COMMAND": "stop " + "a" * 16})
        self.assertIsNone(other.poll())
        self.assertFalse(old.exists())

    def test_stale_pairing_is_refused_before_and_between_steps(self):
        reader, writer = self.step("codex", "ANALYSIS_TEST look", True), self.step("claude", "SSH_APPROVAL_CHAIN")
        for bad in (dict(writer, expected_remote_revision=None), dict(reader, expected_remote_revision="old")):
            self.refused(self.base + "send", {"text": "all", "steps": [reader, bad]})
        self.assertEqual(self.api(self.base + "messages")["messages"], [])
        msg = self.assign(reader, writer)
        for _ in range(200):
            if any("started" in r["text"] for r in self.api(self.base + "messages")["runs"]):
                break
            time.sleep(.05)
        self.cfg = json.loads((self.data / "config.json").read_text())
        self.cfg["agents"]["claude"]["enabled"] = False
        self.configure()
        (self.mini / "release").touch()
        self.wait_done(self.pid)
        reply, = [m for m in self.api(self.base + "messages")["messages"] if m.get("request_id") == msg["id"]]
        self.assertIn("Claude 沒有接手", reply["error"])


@BROWSER
class Parsing(unittest.TestCase):
    """web/assign.js on its own. Names: claude, Claude, codex, hermes, gemini, Antigravity, 小紫, My Bot (custom)."""
    @classmethod
    def setUpClass(cls):
        cls.pw = sync_playwright().start()
        cls.addClassCleanup(cls.pw.stop)
        browser = cls.pw.chromium.launch(channel="chrome")
        cls.addClassCleanup(browser.close)
        cls.page = browser.new_page()
        cls.page.add_script_tag(content=(ROOT / "web" / "assign.js").read_text() + """
            const names = [..."claude,Claude,codex,hermes,gemini,Antigravity,小紫".split(",").map(name => ({name})), {name: "My Bot", custom: true}];
            window.split = (text, plain) => {
              const r = Assign.parse(text, names, new Set(plain));
              return r.steps ? [r.context, r.steps.map(s => [s.name.name, s.text]), r.unknown.map(u => u.word)] : null;
            };
            window.found = text => Assign.scan(text, names).map(x => x.name ? x.name.name : "?" + x.word);""")

    def split(self, text, *plain):
        return self.page.evaluate("([t, p]) => split(t, p)", [text, list(plain)])

    def test_the_request_that_started_this(self):
        text = "hermes 上有許多代理，他們都綁著各自的記憶obsidian\n請 @hermes 提供資料路徑 @antigravity 設計神經線路圖介面 @"
        context, steps, unknown = self.split(text + "整合程式到面板")
        self.assertEqual(context, "hermes 上有許多代理，他們都綁著各自的記憶obsidian")
        self.assertEqual(steps[0], ["hermes", "提供資料路徑"])
        self.assertEqual(unknown, ["整合程式到面板"])
        self.assertEqual(self.split(text + "claude 整合程式到面板")[1:],
                         [[["hermes", "提供資料路徑"], ["Antigravity", "設計神經線路圖介面"], ["claude", "整合程式到面板"]], []])

    def test_spacing_case_and_repeats(self):
        for text, steps in {
            "請@HERMES提供路徑，再請@Antigravity設計，最後 @小紫整合": [["hermes", "提供路徑"], ["Antigravity", "設計"], ["小紫", "整合"]],
            "＠claude：看 ＠codex，寫": [["claude", "看"], ["codex", "寫"]],
            "@claude look, then @codex write, and @claude check.": [["claude", "look"], ["codex", "write"], ["claude", "check."]],
            "@claude 和 @codex 一起看 @hermes 寫": [["claude", "一起看"], ["codex", "一起看"], ["hermes", "寫"]],
            "看一下 @claude @hermes": [["claude", "看一下"], ["hermes", "看一下"]],
            "@my bot do it @claude check": [["My Bot", "do it"], ["claude", "check"]],
            "@claude 看 @codex": [["claude", "看"], ["codex", ""]],
        }.items():
            with self.subTest(text=text):
                self.assertEqual(self.split(text)[1], steps)

    def test_messages_that_are_not_split(self):
        for text in ("", "hello", "@claude 做這個", "請 @claude 做這個", "@claude @codex 一起看", "@claude, @codex：一起看"):
            with self.subTest(text=text):
                self.assertIsNone(self.split(text))

    def test_an_at_sign_that_is_not_a_name(self):
        for text, found in {
            "mail a@claude.com or git@codex:x": [], "`@claude` ```\n@codex\n``` @hermes": ["hermes"], "```\n@claude": [],
            "https://x.com/@claude \\@codex": [], "@types/node @claude's": [], "@claude.md": [],
            "@claude-code": ["?claude-code"], "@claudette": ["?claudette"], "@ @media": ["?", "?media"],
        }.items():
            with self.subTest(text=text):
                self.assertEqual(self.page.evaluate("found", text), found)
        self.assertEqual(self.split("@claude 改 @media 規則 @codex 看")[2], ["media"])
        self.assertEqual(self.split("@claude 改 @media 規則 @codex 看", "media")[1:],
                         [[["claude", "改 @media 規則"], ["codex", "看"]], []])


@BROWSER
class AssignBrowser(ProjectService):
    @classmethod
    def setUpClass(cls):
        driver = sync_playwright().start()
        cls.addClassCleanup(driver.stop)
        cls.browser = driver.chromium.launch(channel="chrome")
        cls.addClassCleanup(cls.browser.close)

    def setUp(self):
        super().setUp()
        self.cfg["agents"]["hermes"]["nicknames"] = {"native": "小紫"}
        self.cfg["custom_agents"] = [cli("plain", "text", "-c", "import sys; print(sys.stdin.read())")]
        self.configure()
        (self.project / "release").touch()
        self.pid = self.api("projects", {"host": "local", "path": str(self.project)})["project"]["id"]
        self.api("agents/refresh?pid=" + self.pid, {})
        context = self.browser.new_context(viewport={"width": 1180, "height": 800})
        self.addCleanup(context.close)
        self.page = context.new_page()
        self.errors = []
        self.page.on("pageerror", lambda e: self.errors.append(str(e)))
        self.open()

    def open(self, lang="zh-TW"):
        self.page.goto(self.url + "/?lang=" + lang)
        expect(self.page.locator("#pname")).to_have_text("demo", timeout=30_000)
        self.page.locator('[data-a="claude"]').click()
        self.draft = self.page.locator("#input")
        self.plan = self.page.locator("#plan")
        self.go = self.page.locator("#sendBtn")
        self.review = self.page.locator("#assignBox")
        self.access = self.review.locator("select")

    def review_steps(self, expected):
        if self.go.is_enabled():
            self.go.click()
        else:
            # Incomplete jobs can still be inspected via the mode menu.
            self.page.locator("#modeBtn").click()
            self.page.locator(".team-toggle").click()
        expect(self.review).to_be_visible()
        expect(self.access).to_have_count(len(expected))
        self.assertEqual(self.access.evaluate_all("els => els.map(e => e.value)"), expected)

    def edit(self):
        self.page.locator("#assignEdit").click()
        expect(self.draft).to_be_focused()

    def tearDown(self):
        self.assertEqual(self.errors, [])

    def look_together(self):
        self.page.locator("#modeBtn").click()
        self.page.locator(".pair-toggle").click()

    def test_group_address_matches_the_bench_and_the_replies(self):
        page = self.page
        for text in ("@codex @Antigravity看這裡", "＠codex ＠Antigravity 看這裡", "@Codex、@Antigravity：看這裡"):
            self.draft.fill(text)
            expect(self.plan.locator("[data-review]")).to_have_count(0)
            expect(page.locator("#modeBtn")).to_have_text("一起討論")
            expect(page.locator("#switch [aria-pressed=true] .nm")).to_have_text(["Antigravity", "Codex"])
            expect(page.locator("#approvalHint")).to_contain_text("大家只看不改")
        page.once("dialog", lambda d: d.dismiss())
        self.go.click()
        expect(self.draft).to_have_value(text)
        self.assertFalse(self.api(f"projects/{self.pid}/messages")["messages"])
        self.draft.fill("")
        self.look_together()
        self.draft.fill("＠Codex ＠Antigravity看這裡 ANALYSIS_TEST")
        expect(page.locator("#switch [aria-pressed=true] .nm")).to_have_text(["Antigravity", "Codex"])
        with page.expect_response(f"{self.url}/api/projects/{self.pid}/send") as sent:
            self.draft.press("Enter")
        body = sent.value.request.post_data_json
        self.assertEqual((body["mode"], body["agents"], body["text"]),
                         ("analysis", ["codex", "gemini"], "看這裡 ANALYSIS_TEST"))
        self.wait_done(self.pid)
        expect(page.locator(".group .who b")).to_have_text(["Codex", "Antigravity"])
        expect(page.locator(".err-box")).to_have_count(0)

    def test_no_split_keeps_a_leading_nickname_literal(self):
        text = "@小紫 找路徑 @codex 看"
        self.draft.fill(text)
        self.plan.get_by_role("button", name="不要分派").click()
        with self.page.expect_response(f"{self.url}/api/projects/{self.pid}/send") as sent:
            self.go.click()
        self.assertEqual(sent.value.status, 200)
        message = sent.value.json()["message"]
        self.assertEqual((message["agent"], message["text"]), ("claude", text))
        self.assertNotIn("steps", message)
        self.assertEqual(self.wait_done(self.pid)["agent"], "claude")
        expect(self.page.locator(".live")).to_have_count(0)
        self.look_together()
        text = "@codex ANALYSIS_TEST 找路徑 @Antigravity 比較"
        self.draft.fill(text)
        self.plan.get_by_role("button", name="回到一起討論").click()
        with self.page.expect_response(f"{self.url}/api/projects/{self.pid}/send") as sent:
            self.go.click()
        message = sent.value.json()["message"]
        self.assertEqual((message["agents"], message["text"]), (["claude", "hermes"], text))
        self.assertNotIn("steps", message)
        self.wait_done(self.pid)
        expect(self.page.locator(".group .who b")).to_have_text(["Claude", "小紫"])
        expect(self.page.locator(".err-box")).to_have_count(0)

    def test_unresolved_second_name_cannot_fall_back_to_the_default_group(self):
        self.look_together()
        self.draft.fill("@codex 找路徑 @claud 整合")
        expect(self.plan.locator(".lost")).to_contain_text("@claud")
        expect(self.go).to_be_disabled()
        self.draft.press("Enter")
        self.assertEqual(self.api(f"projects/{self.pid}/messages")["messages"], [])
        self.plan.get_by_role("button", name="交給 Claude").click()
        self.review_steps(["read"] * 2)
        expect(self.review.locator(".job span")).to_have_text(["找路徑", "整合"])
        self.edit()
        expect(self.go).to_be_enabled()
        self.draft.fill("@codex 看 @claude 比較 @media")
        self.plan.get_by_role("button", name="當成一般文字").click()
        self.review_steps(["read"] * 2)
        expect(self.review.locator(".job span")).to_have_text(["看", "比較 @media"])
        self.edit()
        expect(self.go).to_be_enabled()

    def test_write_access_cannot_move_to_another_job(self):
        self.look_together()
        self.draft.fill("@hermes 找路徑 @Claude 整合")
        self.review_steps(["read"] * 2)
        self.access.last.select_option("write")
        self.edit()
        self.draft.fill("@Claude 只檢查 @hermes 找路徑 @Claude 整合")
        self.review_steps(["read"] * 3)
        self.edit()
        self.draft.press("Control+4")
        expect(self.draft).to_have_value("@Claude 只檢查 @hermes 找路徑 @Claude 整合 @Codex ")
        self.review_steps(["read"] * 4)
        self.edit()
        self.draft.fill("@Claude 只檢查 @hermes 找路徑 @Claude 整合")
        self.review_steps(["read"] * 3)
        self.access.last.select_option("write")
        self.edit()
        self.draft.fill("@Claude 只檢查 @hermes 找路徑 @Claude 整合 @codex 驗收")
        self.review_steps(["read", "read", "write", "read"])
        self.edit()
        self.draft.fill("@Claude 只檢查 @hermes 找路徑")
        self.draft.fill("@Claude 只檢查 @hermes 找路徑 @Claude 整合")
        self.review_steps(["read"] * 3)
        self.edit()
        self.page.locator("#modeBtn").click()
        self.page.locator(".mode-one").click()
        expect(self.plan).to_be_hidden()
        expect(self.page.locator("#modeBtn")).to_have_text("一位回答")
        expect(self.page.locator("#switch [aria-pressed=true] .nm")).to_have_text(["Claude"])
        expect(self.draft).to_have_value("@Claude 只檢查 @hermes 找路徑 @Claude 整合")

    def test_card_edits_preserve_context_and_revoke_only_changed_steps(self):
        self.page.set_viewport_size({"width": 320, "height": 568})
        text = "請檢查登入 @Claude 讀取 @Codex 改版 @Claude 驗收"
        self.draft.fill(text)
        self.review_steps(["read"] * 3)
        self.access.first.select_option("write")
        self.access.nth(1).select_option("write")
        self.review.locator("#assignAdjust").click()
        self.review.locator(".step-owner").nth(1).select_option(label="Antigravity")
        job = self.review.locator(".step-task").nth(1)
        job.fill("檢查 @Codex")
        confirm = self.review.locator("#assignConfirm")
        confirm.click()
        expect(self.review.locator("#assignRights")).to_contain_text("分工格式")
        expect(self.draft).to_have_value(text)
        job.fill("修正問題\n補上測試")
        expect(confirm).to_be_in_viewport(ratio=1)
        self.assertTrue(self.review.evaluate("el=>el.scrollWidth<=el.clientWidth"))
        confirm.click()
        expect(self.draft).to_have_value("請檢查登入\n@Claude 讀取\n@Antigravity 修正問題\n補上測試\n@Claude 驗收")
        expect(self.review.locator(".job span")).to_have_text(["讀取", "修正問題 補上測試", "驗收"])
        expect(self.access.first).to_have_value("write")
        expect(self.access.nth(1)).to_have_value("read")
        self.review.locator("#assignAdjust").click()
        self.review.locator(".step-task").first.fill("")
        confirm.click()
        expect(self.review.locator("#assignRights")).to_contain_text("請補上")
        self.review.locator("#assignAdjust").click()
        expect(self.access.first).to_have_value("write")
        self.review.locator("#assignAdjust").click()
        self.review.locator(".step-task").first.fill("重新讀取")
        confirm.click()
        expect(self.access.first).to_have_value("read")
        self.assertEqual(self.api(f"projects/{self.pid}/messages")["messages"], [])
        with self.page.expect_response(f"{self.url}/api/projects/{self.pid}/send") as sent:
            confirm.click()
        self.assertEqual(sent.value.status, 200)
        body = sent.value.request.post_data_json
        self.assertEqual(body["context"], "請檢查登入")
        self.assertEqual([(s["agent"], s["text"], s["readonly"]) for s in body["steps"]],
                         [("claude", "重新讀取", True), ("gemini", "修正問題\n補上測試", True),
                          ("claude", "驗收", True)])

    def test_card_permissions_are_staged_and_bound_to_edited_job(self):
        self.page.set_viewport_size({"width": 320, "height": 568})
        text = "ANALYSIS_TEST 訂單 @Claude 找原因 @Codex 修正 @Claude 確認"
        self.draft.fill(text)
        self.review_steps(["read"] * 3)
        self.access.first.select_option("write")
        toggle = self.review.locator("#assignAdjust")
        apply = self.review.locator("#assignConfirm")
        rights = self.review.locator("#assignRights")
        access = self.review.locator(".access")
        job = self.review.locator(".step-task").nth(1)
        owner = self.review.locator(".step-owner").nth(1)
        toggle.click()
        access.first.select_option("read")
        access.nth(1).select_option("write")
        expect(rights).to_have_text("第 2 步可直接修改原檔")
        owner.select_option(label="Antigravity")
        expect(access.nth(1)).to_have_value("read")
        access.nth(1).select_option("write")
        job.fill("重新分析")
        expect(rights).to_have_text("大家只看不改")
        access.nth(1).select_option("write")
        toggle.click()
        expect(self.draft).to_have_value(text)
        expect(access.first).to_have_value("write")
        expect(access.nth(1)).to_have_value("read")
        toggle.click()
        access.first.select_option("read")
        job.fill("修正訂單")
        access.nth(1).select_option("write")
        job.fill("處理重複訂單")
        expect(access.nth(1)).to_have_value("read")
        access.nth(1).select_option("write")
        expect(apply).to_be_in_viewport(ratio=1)
        apply.click()
        expect(access.nth(1)).to_have_value("write")
        expect(rights).to_have_text("第 2 步可直接修改原檔")
        self.assertEqual(self.api(f"projects/{self.pid}/messages")["messages"], [])
        with self.page.expect_response(f"{self.url}/api/projects/{self.pid}/send") as sent:
            apply.click()
        self.assertEqual(sent.value.status, 200)
        steps = sent.value.request.post_data_json["steps"]
        self.assertEqual([(s["agent"], s["text"], s["readonly"]) for s in steps],
                         [("claude", "找原因", True), ("codex", "處理重複訂單", False), ("claude", "確認", True)])

    def test_replacing_literal_draft_and_switching_between_relay_and_groups(self):
        loc = self.page.locator
        self.draft.fill("@claude @codex 一起討論")
        loc("#switch [data-a=claude]").click()
        expect(loc("#modeBtn")).to_have_text("一位回答")
        self.draft.select_text()
        text = "@codex 檢查 @claude 驗收"
        self.page.keyboard.insert_text(text)
        self.review_steps(["read", "read"])
        self.access.first.select_option("write")
        self.edit()
        self.look_together()
        expect(self.plan).to_be_hidden()
        expect(loc("#modeBtn")).to_have_text("一起討論")
        expect(loc("#memberPicker [aria-pressed=true] span")).to_have_text(["Claude", "Codex"])
        expect(self.draft).to_have_value(text)
        loc("#modeBtn").click()
        loc("[data-resume-steps]").click()
        self.review_steps(["write", "read"])
        self.edit()
        self.look_together()
        self.page.set_viewport_size(dict(width=320, height=568))
        loc("[data-participant=gemini]").click()
        expect(loc("#memberPicker [aria-pressed=true]")).to_have_count(3)
        expect(self.go).to_be_in_viewport(ratio=1)
        expect(loc("#memberPicker")).to_be_in_viewport(ratio=1)
        with self.page.expect_request(f"{self.url}/api/projects/{self.pid}/send") as sent:
            self.go.click()
        body = sent.value.post_data_json
        self.assertEqual((body["mode"], body["text"]), ("analysis", text))
        self.assertEqual(body["agents"], ["codex", "claude", "gemini"])
        self.assertNotIn("steps", body)

    def test_team_draft_survives_solo_without_hidden_areas_or_write_access(self):
        loc = self.page.locator
        self.draft.fill("規劃產品")
        loc("#modeBtn").click()
        loc(".team-toggle").click()
        pm = loc(".tmanagers [name=pm]:visible")
        pm.nth(0).check()
        pm.nth(1).check()
        loc(".tadvanced summary").click()
        loc("[name=structure]").select_option("areas")
        area = loc("[name=area]:visible")
        area.nth(0).fill("舊專案甲")
        area.nth(1).fill("舊專案乙")
        job = loc(".tmember[data-id=claude] [name=job]")
        job.fill("整理訪談與需求")
        write = loc(".tmember[data-id=claude] [name=write]")
        write.check()
        loc("[data-action=save]").click()
        loc("#switch [data-a=codex]").click()
        loc("#modeBtn").click()
        loc(".team-toggle").click()
        expect(job).to_have_value("整理訪談與需求")
        expect(write).not_to_be_checked()
        expect(pm.nth(0)).to_be_checked()
        pm.nth(1).uncheck()
        expect(area).to_have_count(0)
        loc("[data-action=save]").click()
        url = f"{self.url}/api/projects/{self.pid}/team"
        self.page.route(url, lambda r: r.fulfill(status=400, json={"error": "fixture"}))
        with self.page.expect_request(url) as sent:
            self.go.click()
        config = sent.value.post_data_json["team"]
        self.assertEqual(config["structure"], "peers")
        self.assertFalse(any(m["write"] or m["area"] for m in config["members"]))
        self.assertEqual(config["members"][0]["job"], "整理訪談與需求")

    def test_step_editor_accepts_trailing_separators_without_extra_recipients(self):
        self.draft.fill("@claude 檢查 @codex 修正")
        self.review_steps(["read", "read"])
        self.access.last.select_option("write")
        self.review.locator("#assignAdjust").click()
        job = self.review.locator(".step-task").last
        job.fill("修改登入流程，")
        self.review.locator("#assignConfirm").click()
        expect(self.review.locator(".job span")).to_have_text(["檢查", "修改登入流程"])
        expect(self.access.last).to_have_value("read")
        expect(self.draft).to_have_value("@claude 檢查\n@codex 修改登入流程，")
        self.review.locator("#assignAdjust").click()
        job.fill("；")
        self.review.locator("#assignConfirm").click()
        expect(job).to_be_focused()
        job.fill("修改 @claude，")
        self.review.locator("#assignConfirm").click()
        expect(self.review.locator("#assignRights")).to_contain_text("分工格式")

    def other_project(self):
        other = self.home / "other"
        other.mkdir()
        pid = self.api("projects", {"host": "local", "path": str(other)})["project"]["id"]
        self.open()
        return pid

    def switch_project(self, pid):
        self.page.locator(f'.proj[data-id="{pid}"]').click()
        expect(self.page.locator("#pname")).to_have_text("demo" if pid == self.pid else "other", timeout=20000)

    def test_project_drafts_isolate_literal_names_and_pending_uploads(self):
        other = self.other_project()
        loc = self.page.locator
        original = "請 Claude 摘錄文件中的 @Codex 這個字"
        self.draft.fill(original)
        self.plan.locator("[data-off]").click()
        uploads = []
        url = self.url + f"/api/projects/{self.pid}/files"
        self.page.route(url, lambda r: uploads.append(r))
        with self.page.expect_request(url):
            loc("#fileInput").set_input_files({"name": "a.txt", "mimeType": "text/plain", "buffer": b"only a"})
        expect(loc("#pending .up")).to_have_count(1)
        self.switch_project(other)
        expect(self.draft).to_have_value("")
        expect(loc("#pending")).to_be_hidden()
        loc('#switch [data-a="codex"]').click()
        self.draft.fill("only B")
        with self.page.expect_response(url) as saved:
            uploads[0].continue_()
        self.assertEqual(saved.value.status, 200)
        expect(loc("#pending")).to_be_hidden()
        self.switch_project(self.pid)
        expect(self.draft).to_have_value(original)
        expect(self.plan).to_be_hidden()
        expect(loc('#switch [aria-pressed=true] .nm')).to_have_text(["Claude"])
        expect(loc("#pending .pend:not(.up):not(.bad)")).to_contain_text("a.txt")
        send = self.url + f"/api/projects/{self.pid}/send"
        self.page.route(send, lambda r: r.fulfill(status=400, json={"error":"fixture"}))
        with self.page.expect_request(send) as sent:
            self.go.click()
        body = sent.value.post_data_json
        self.assertEqual((body["agent"], body["literal"], body["text"]), ("claude", True, original))
        self.assertEqual([f["name"] for f in body["files"]], ["a.txt"])
        expect(self.draft).to_have_value(original)
        self.switch_project(other)
        expect(self.draft).to_have_value("only B")
        expect(loc('#switch [aria-pressed=true] .nm')).to_have_text(["Codex"])
        expect(loc("#pending")).to_be_hidden()

    def test_returning_group_rechecks_mentions_and_manual_choices(self):
        other = self.other_project()
        loc = self.page.locator
        self.look_together()
        loc("[data-participant=gemini]").click()
        choices = loc("#memberPicker [aria-pressed=true] span")
        before = choices.all_text_contents()
        self.assertEqual(len(before), 3)
        self.draft.fill("請一起看")
        self.switch_project(other)
        expect(loc("#memberPicker")).to_be_hidden()
        self.switch_project(self.pid)
        expect(choices).to_have_text(before)
        self.draft.fill("@小紫 @Codex 看這裡")
        self.switch_project(other)
        self.api("agents/hermes/nickname", {"key": "native", "nickname": "小藍"})
        self.switch_project(self.pid)
        expect(loc("#approvalHint")).to_contain_text("收件的夥伴變了")
        self.draft.press("Enter")
        expect(self.draft).to_have_value("@小紫 @Codex 看這裡")
        self.assertFalse(self.api(f"projects/{self.pid}/messages")["messages"])

    def test_returning_to_unversioned_project_requires_a_fresh_writer(self):
        other = self.other_project()
        loc = self.page.locator
        self.draft.fill("整理分類")
        loc("#modeBtn").click()
        loc(".worktree-toggle").click()
        hint = loc("#worktreeHint")
        writer = hint.get_by_role("button", name="只讓 Claude 動手")
        writer.click()
        expect(self.go).to_be_enabled()
        self.switch_project(other)
        expect(hint).to_be_hidden()
        self.switch_project(self.pid)
        expect(self.draft).to_have_value("整理分類")
        expect(writer).to_be_visible()
        expect(self.go).to_be_disabled()
        writer.click()
        expect(self.go).to_be_enabled()
        expect(loc("#approvalHint .changed")).to_have_count(0)
        self.assertFalse(self.api(f"projects/{self.pid}/messages")["messages"])

    def test_relay_quick_edit_undo_and_project_return(self):
        other = self.other_project()
        loc = self.page.locator
        self.draft.fill("@Claude 查 @Codex 改")
        self.plan.locator("[data-review]").click()
        expect(loc(".step-task")).to_have_count(2)
        loc(".step-task").last.fill("修正重複扣款")
        self.review.locator(".access").last.select_option("write")
        loc("#assignConfirm").click()
        expect(loc("#assignConfirm")).to_have_text("確認分派")
        expect(loc("#assignRights")).to_contain_text("第 2 步")
        self.edit()
        self.plan.locator("[data-off]").click()
        expect(self.plan).to_be_hidden()
        loc("#modeBtn").click()
        loc("[data-resume-steps]").click()
        self.review_steps(["read","write"])
        self.edit()
        self.plan.locator("[data-off]").click()
        self.switch_project(other)
        expect(self.draft).to_have_value("")
        self.switch_project(self.pid)
        expect(self.plan).to_be_hidden()
        loc("#modeBtn").click()
        loc("[data-resume-steps]").click()
        self.review_steps(["read","read"])
        expect(self.review.locator(".job span").last).to_have_text("修正重複扣款")
        self.assertFalse(self.api(f"projects/{self.pid}/messages")["messages"])

    def test_team_recheck_keeps_jobs_and_revokes_only_edited_grants(self):
        other = self.other_project()
        loc = self.page.locator
        self.draft.fill("整理結帳頁")
        loc("#modeBtn").click()
        loc(".team-toggle").click()
        loc('.tm-person[data-id=codex] [name=joined]').check()
        fields = lambda k, f: loc(f'.tmember[data-id="{k}"] [name="{f}"]')
        for k, task in [("claude","檢查"), ("codex","修正")]:
            fields(k,"job").fill(task)
            fields(k,"write").check()
        loc('[data-action=save]').click()
        loc("#teamBar [data-edit]").click()
        fields("claude","job").fill("整理摘要")
        expect(fields("claude","write")).not_to_be_checked()
        expect(fields("codex","write")).to_be_checked()
        loc('[data-action=save]').click()
        self.draft.fill("整理結帳頁。")
        self.go.click()
        expect(fields("claude","job")).to_have_value("整理摘要")
        expect(fields("codex","job")).to_have_value("修正")
        expect(fields("codex","write")).not_to_be_checked()
        loc('[data-action=clear-jobs]').click()
        expect(fields("codex","job")).to_have_value("")
        self.page.keyboard.press("Escape")
        self.go.click()
        fields("codex","write").check()
        loc('[data-action=save]').click()
        self.switch_project(other)
        expect(loc("#teamBar")).to_be_hidden()
        self.switch_project(self.pid)
        expect(loc("#teamBar")).to_be_visible()
        self.go.click()
        expect(fields("codex","job")).to_have_value("修正")
        expect(fields("codex","write")).not_to_be_checked()
        loc('[data-action=save]').click()
        url = f"{self.url}/api/projects/{self.pid}/team"
        self.page.route(url, lambda r: r.fulfill(status=400, json={"error":"fixture"}))
        with self.page.expect_request(url) as sent:
            self.go.click()
        members = {m["id"]:m for m in sent.value.post_data_json["team"]["members"]}
        self.assertEqual(members["claude"]["job"],"整理摘要")
        self.assertFalse(any(m["write"] for m in members.values()))

    def test_named_team_jobs_refresh_without_overwriting_manual_edits(self):
        loc = self.page.locator
        self.draft.fill("@Claude 檢查 @Codex 修改")
        loc("#modeBtn").click()
        loc("[data-team-settings]").click()
        reviewer = loc(".tmember[data-id=claude] [name=job]")
        writer = loc(".tmember[data-id=codex] [name=job]")
        expect(reviewer).to_have_value("檢查")
        expect(writer).to_have_value("修改")
        reviewer.fill("只讀說明文件")
        loc("[data-action=save]").click()
        self.draft.fill("@Claude 檢查 @Codex 修改首頁")
        self.go.click()
        expect(reviewer).to_have_value("只讀說明文件")
        expect(writer).to_have_value("修改首頁")
        expect(loc(".tm-recheck")).to_be_visible()
        self.assertFalse(self.api(f"projects/{self.pid}/messages")["messages"])

    def test_home_ideas_and_member_count_follow_the_draft(self):
        loc = self.page.locator
        for width, height in ((1180,800),(390,844),(320,568)):
            self.page.set_viewport_size({"width":width,"height":height})
            self.draft.fill("我自己寫的工作")
            expect(loc("#ideas")).to_be_hidden()
            loc("#ideas button").first.evaluate("b => b.click()")
            expect(self.draft).to_have_value("我自己寫的工作")
            self.draft.fill("")
            expect(loc("#ideas")).to_be_visible()
        loc("#ideas button").first.click()
        expect(self.draft).not_to_have_value("")
        self.look_together()
        count = loc("#memberPicker [role=status]")
        expect(count).to_have_text("已選 2 位")
        loc("#memberPicker [aria-pressed=true]").last.click()
        expect(count).to_have_text("還要選 1 位")
        expect(self.go).to_be_disabled()
        expect(loc("#switch [data-a=codex]")).to_have_attribute("title","只交給 Codex")
        loc("#memberPicker [aria-pressed=false]").last.click()
        expect(self.go).to_be_enabled()
        self.page.evaluate("I18N.set('en')")
        expect(count).to_have_text("2 selected")
        expect(loc("#switch [data-a=codex]")).to_have_attribute("title","Send only to Codex")

    def test_three_modes_keep_member_selection_and_solo_return(self):
        page = self.page
        self.draft.fill("keep my draft")
        self.look_together()
        expect(page.locator("#memberPicker [aria-pressed=true]")).to_have_count(2)
        page.locator("#modeBtn").click()
        menu = page.locator("#modeMenu")
        expect(menu.locator("[data-mode]")).to_have_count(3)
        expect(menu.locator("[data-mode=analysis]")).to_have_attribute("aria-checked", "true")
        menu.locator("[data-pick-members]").click()
        expect(menu).to_be_hidden()
        picker = page.locator("#memberPicker")
        expect(picker.locator("button").first).to_be_focused()
        page.keyboard.press("ArrowRight")
        expect(picker.locator("button").nth(1)).to_be_focused()
        other = picker.locator('[data-participant][aria-pressed=false]').first
        key = other.get_attribute("data-participant")
        other.click()
        expect(page.locator(f'#switch [data-a="{key}"]')).to_have_attribute("aria-pressed", "true")
        page.keyboard.press("Escape")
        page.locator("#switch [data-a=codex]").click()
        expect(page.locator("#modeBtn")).to_have_text("一位回答")
        expect(page.locator("#switch [aria-pressed=true] .nm")).to_have_text(["Codex"])
        expect(self.draft).to_have_value("keep my draft")

    def test_solo_mode_grants_only_one_step_and_edits_revoke_it(self):
        text = "@claude 檢查 @codex 修正 @claude 驗收"
        self.draft.fill(text)
        expect(self.page.locator("#modeBtn")).to_have_text("本次接力")
        expect(self.plan).not_to_contain_text("驗收")
        self.review_steps(["read"] * 3)
        self.access.nth(1).select_option("write")
        expect(self.page.locator("#assignRights")).to_have_text("第 2 步可直接修改原檔")
        self.edit()
        self.draft.fill(text.replace("修正", "重寫"))
        self.draft.press("Enter")
        expect(self.review).to_be_visible()
        expect(self.access.nth(1)).to_have_value("read")
        self.access.nth(1).select_option("write")
        self.edit()
        self.draft.fill("新的背景 " + text.replace("修正", "重寫"))
        self.review_steps(["read"] * 3)
        self.page.keyboard.press("Escape")
        self.draft.fill("next")
        expect(self.page.locator("#modeBtn")).to_have_text("一位回答")
        self.assertFalse(self.api(f"projects/{self.pid}/messages")["messages"])

    def test_long_mobile_group_draft_and_reloaded_status_fit(self):
        page = self.page
        self.look_together()
        mode = page.locator("#modeBtn")
        for width, height in ((320, 568), (390, 780)):
            with self.subTest(width=width):
                page.set_viewport_size({"width": width, "height": height})
                self.draft.fill("＠Hermes、＠Antigravity、＠Claude、＠Codex：ANALYSIS_TEST " + "一起看這份報告。" * 6)
                expect(mode).to_be_in_viewport(ratio=1)
                expect(self.go).to_be_in_viewport(ratio=1)
                mode.click(trial=True, timeout=3000)
                if width == 320:
                    expect(page.locator("#ideas")).to_be_hidden()
                    self.draft.fill("")
                    expect(page.locator("#ideas")).to_be_visible()
        (self.project / "release").unlink()
        self.go.click()
        expect(page.locator(".live")).to_have_count(4, timeout=20_000)
        page.reload()
        expect(page.locator(".live")).to_have_count(4, timeout=20_000)
        self.assertIn("正在忙", self.draft.get_attribute("placeholder"))
        self.assertTrue(self.draft.evaluate("t => t.scrollHeight <= t.clientHeight + 1"))
        (self.project / "release").touch()
        self.wait_done(self.pid)
        expect(page.locator(".err-box")).to_have_count(0)

    def test_three_readers_resume_after_reload_and_the_name_menu_fits(self):
        page = self.page
        self.look_together()
        text = ("ANALYSIS_TEST 專案裡有多份測試報告，要放在同一個面板供大家查閱\n"
                "請 @hermes 提供資料路徑 @antigravity設計報告查詢介面 @Claude整合程式到面板")
        page.set_viewport_size({"width": 390, "height": 680})
        self.draft.fill(text + " @")
        menu = page.locator("#slashMenu")
        expect(menu).to_be_in_viewport(ratio=1)
        expect(self.go).to_be_in_viewport(ratio=1)
        bounds = menu.bounding_box()
        self.assertLessEqual(bounds["y"] + bounds["height"], self.draft.bounding_box()["y"])
        self.draft.fill(text + " @缺少名字 @找資料 @驗收 @檢查")
        expect(self.go).to_be_in_viewport(ratio=1)
        expect(self.plan.locator(".lost").first).to_be_in_viewport()
        self.draft.fill(text)
        expect(self.plan).to_contain_text("大家只看不改")
        page.set_viewport_size({"width": 1040, "height": 640})
        bounds = self.plan.bounding_box()
        self.assertLessEqual(bounds["y"] + bounds["height"], self.draft.bounding_box()["y"])
        page.set_viewport_size({"width": 390, "height": 680})
        (self.project / "release").unlink()
        self.go.click()
        expect(self.page.locator("#assignConfirm")).to_be_in_viewport(ratio=1)
        self.page.locator("#assignConfirm").click()
        expect(page.locator(".live .part")).to_contain_text("提供資料路徑", timeout=15_000)
        page.reload()
        expect(page.locator(".live .part")).to_contain_text("提供資料路徑", timeout=15_000)
        (self.project / "release").touch()
        self.wait_done(self.pid)
        expect(page.locator(".m.agent:not(.live) .part b")).to_have_text(
            ["提供資料路徑", "設計報告查詢介面", "整合程式到面板"], timeout=10_000)
        expect(page.locator(".skipped, .err-box")).to_have_count(0)
        self.assertFalse((self.project / "analysis-write.txt").exists())

    def test_plan_is_shown_before_sending_and_read_only_by_default_in_group_mode(self):
        page, plan = self.page, self.plan
        self.look_together()
        self.draft.fill("ANALYSIS_TEST 大家的背景\n請 @小紫 提供資料路徑 @antigravity 設計介面 @整合程式到面板")
        expect(plan.locator(".route b")).to_have_text("小紫 → Antigravity")
        expect(plan.locator("[data-review]")).to_be_disabled()
        expect(plan.locator(".lost")).to_contain_text("@整合程式到面板")
        expect(self.go).to_be_disabled()
        self.draft.press("Enter")
        expect(page.locator("#toast")).to_contain_text("對不到夥伴")
        self.assertEqual(self.api(f"projects/{self.pid}/messages")["messages"], [])
        plan.get_by_role("button", name="交給 Claude").click()
        expect(plan.locator(".lost")).to_have_count(0)
        expect(page.locator("#modeBtn")).to_have_text("本次接力")
        self.review_steps(["read"] * 3)
        rows = self.review.locator("li")
        expect(self.review.locator(".shared")).to_contain_text("ANALYSIS_TEST 大家的背景")
        expect(rows.nth(0)).to_contain_text("提供資料路徑")
        expect(rows.nth(2)).to_contain_text("整合程式到面板")
        self.access.nth(2).select_option("write")
        expect(self.access.nth(2)).to_be_focused()
        self.edit()
        self.assertFalse(self.api(f"projects/{self.pid}/messages")["messages"])
        expect(plan.locator(".rule")).to_contain_text("第 3 步可直接修改原檔")
        self.go.click()
        expect(rows.nth(2)).to_contain_text("會先問你")
        with page.expect_response(f"{self.url}/api/projects/{self.pid}/send") as sent:
            page.locator("#assignConfirm").click()
        self.assertEqual(sent.value.status, 200)
        body = sent.value.request.post_data_json
        self.assertEqual([(s["agent"], s.get("mention"), s["readonly"]) for s in body["steps"]],
                         [("hermes", "小紫", True), ("gemini", None, True), ("claude", None, False)])
        self.wait_done(self.pid)
        expect(page.locator(".m.agent .part")).to_have_count(3, timeout=10_000)
        expect(page.locator(".part").nth(2)).to_contain_text("第 3 段，共 3 段")
        expect(page.locator(".m.user .to")).to_have_text("依序進行：小紫 → Antigravity → Claude")
        expect(page.locator(".skipped, .err-box")).to_have_count(0)
        expect(plan).to_be_hidden()

    def test_name_menu_with_keyboard_and_on_a_phone(self):
        page, menu = self.page, self.page.locator("#slashMenu")
        self.draft.press_sequentially("請@")
        expect(menu.locator("[role=option]")).to_have_count(5)
        self.draft.press_sequentially("an")
        expect(menu.locator("[role=option] b")).to_have_text(["@Antigravity"])
        self.draft.press("Enter")
        expect(self.draft).to_have_value("請@Antigravity ")
        self.draft.press_sequentially("畫圖 @herm")
        expect(menu.locator("[role=option] b")).to_have_text(["@小紫"])
        self.draft.press("Tab")
        expect(self.draft).to_have_value("請@Antigravity 畫圖 @小紫 ")
        self.draft.press_sequentially("寫檔 @")
        self.draft.press("ArrowDown")
        expect(menu.locator("[aria-selected=true]")).to_contain_text("@小紫")
        self.draft.press("Escape")
        expect(menu).to_be_hidden()
        page.set_viewport_size({"width": 390, "height": 844})
        self.draft.fill("")
        self.draft.press_sequentially("@co")
        menu.locator("[role=option]").click()
        expect(self.draft).to_have_value("@Codex ")
        self.draft.press_sequentially("先看 ")
        page.locator('[data-a="gemini"]').click()  # a plan needs two names, so this still just picks one
        self.draft.press_sequentially("@claude 再寫 ")
        expect(self.plan.locator("[data-review]")).to_be_visible()
        page.locator('[data-a="gemini"]').click()
        expect(self.draft).to_have_value("@Codex 先看 @claude 再寫 @Antigravity ")
        expect(self.plan).to_contain_text("還沒寫要做什麼")
        expect(self.go).to_be_disabled()
        self.assertTrue(page.evaluate("document.documentElement.scrollWidth <= innerWidth"))
        self.review_steps(["read"] * 3)
        self.assertGreaterEqual(self.access.first.bounding_box()["height"], 44)
        expect(page.locator("#assignConfirm")).to_be_disabled()

    def test_ordinary_messages_keep_working_and_a_plan_can_be_refused(self):
        self.draft.fill("@codex hello")
        expect(self.plan).to_be_hidden()
        self.draft.fill("@claude @gemini compare")
        expect(self.plan).to_be_hidden()
        self.draft.fill("寄到 me@codex.com，看 `@codex @hermes`")
        expect(self.plan).to_be_hidden()
        self.draft.fill("請 @codex 看這裡")
        expect(self.plan).to_contain_text("這句話會交給 Codex。")
        self.draft.fill("@沒有這位 看這裡")
        expect(self.plan).to_contain_text("沒有夥伴叫「沒有這位」，整句會交給 Claude。")
        text = "比較 @codex 說的 @hermes 說的"
        self.draft.fill(text)
        expect(self.plan.locator("[data-review]")).to_be_visible()
        self.plan.get_by_role("button", name="不要分派").click()
        expect(self.plan).to_be_hidden()
        with self.page.expect_response(f"{self.url}/api/projects/{self.pid}/send") as sent:
            self.draft.press("Enter")
        self.assertEqual((sent.value.request.post_data_json["agent"], sent.value.request.post_data_json["text"]), ("claude", text))
        self.wait_done(self.pid)
        self.draft.fill("@plain one @claude two")
        expect(self.plan).to_contain_text("自己加的夥伴沒辦法限制成只看")
        expect(self.go).to_be_disabled()
        self.review_steps(["read"] * 2)
        expect(self.page.locator("#assignConfirm")).to_be_disabled()
        self.access.first.select_option("write")
        expect(self.review.locator("li").first).to_contain_text("不會先問你")
        expect(self.page.locator("#assignConfirm")).to_be_enabled()

    def test_renamed_companion_never_changes_who_gets_a_step(self):
        for text in ("@claude 看 @小紫 寫", "請 @小紫 寫"):
            with self.subTest(text=text):
                self.draft.fill(text)
                expect(self.plan).to_be_visible()
                self.api("agents/hermes/nickname", {"key": "native", "nickname": "小藍"})
                self.page.evaluate('window.dispatchEvent(new Event("focus"))')
                hint = self.page.locator("#approvalHint")
                expect(hint).to_contain_text("收件的夥伴變了", timeout=20_000)
                for draft in (text, text + "，快"):
                    self.draft.fill(draft)
                    self.draft.press("Enter")
                    expect(self.draft).to_have_value(draft)
                self.assertEqual(self.api(f"projects/{self.pid}/messages")["messages"], [])
                self.draft.fill(text.replace("小紫", "小藍"))
                expect(hint).not_to_contain_text("收件的夥伴變了")
                self.draft.fill("")
                self.api("agents/hermes/nickname", {"key": "native", "nickname": "小紫"})
                self.page.evaluate('window.dispatchEvent(new Event("focus"))')
                expect(self.page.locator('[data-a="hermes"]')).to_contain_text("小紫", timeout=20_000)

    def test_steps_that_never_started_are_named(self):
        self.draft.fill("@codex WAIT_FOR_STOP @claude 寫")
        self.draft.press("Enter")
        self.access.first.select_option("write")
        self.page.locator("#assignConfirm").click()
        expect(self.go).to_have_attribute("title", "停止這次分派", timeout=10_000)
        self.go.click()
        expect(self.page.locator(".skipped")).to_have_text("沒有執行：Claude（寫）", timeout=20_000)
        self.page.reload()
        expect(self.page.locator(".skipped")).to_have_text("沒有執行：Claude（寫）", timeout=20_000)

    def test_english(self):
        self.open("en")
        self.look_together()
        self.draft.fill("@小紫 找路徑 @codex write it @nobody x")
        expect(self.page.locator("#modeBtn")).to_have_text("In order")
        expect(self.plan).to_contain_text("Everyone only reads")
        labels = self.plan.evaluate("""el => { const c = el.cloneNode(true);
            c.querySelectorAll(".no-i18n").forEach(n => n.remove()); return c.textContent; }""")
        self.assertNotRegex(labels, "[\\u3400-\\u9fff]")
        self.draft.fill("@小紫 找路徑 @codex write it")
        self.review_steps(["read", "read"])
        expect(self.review.locator("option:checked")).to_have_text(["Read only", "Read only"])
        self.access.last.select_option("write")
        expect(self.review).to_contain_text("Original files can be edited in step 2")


if __name__ == "__main__":
    unittest.main()
