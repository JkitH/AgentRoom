"""What the person just did stays in sight: room to type, the newest message, the same team, and who is waiting."""
import json
import time

from test_assign import BROWSER, sync_playwright
from test_live_plan_browser import RoomBrowser

if sync_playwright:
    from playwright.sync_api import expect


@BROWSER
class FollowUp(RoomBrowser):
    def history(self, count=14):
        folder = self.data / "rooms" / self.pid
        folder.mkdir(parents=True, exist_ok=True)
        now = int(time.time() * 1000)
        (folder / "chat.jsonl").write_text("".join(json.dumps(dict(
            id=f"m_{i}", ts=now + i, role=role, agent="gemini", text=f"{role} {i}\n\nMore about it.", tools=[], files=[])) + "\n"
            for i in range(count) for role in [("user", "agent")[i % 2]]))

    def in_sight(self, selector):
        self.page.wait_for_function("""s => { const e = document.querySelector(s)?.getBoundingClientRect(), b = document.querySelector("#msgs").getBoundingClientRect();
            return e && e.top >= b.top - 1 && e.bottom <= b.bottom + 1; }""", arg=selector)

    def card(self):
        for _ in range(200):
            cards = [a for r in self.api(self.base + "messages")["runs"] for a in r["approvals"] if a["status"] == "pending"]
            if cards:
                return cards[0]
            time.sleep(.05)
        self.fail("no approval card")

    def test_a_discussion_leaves_room_to_type(self):
        for lang in ("zh-TW", "en"):
            for width in (390, 360, 320):
                with self.subTest(lang=lang, width=width):
                    self.page.set_viewport_size(dict(width=width, height=780))
                    self.open(lang)
                    self.page.locator("#modeBtn").click()
                    self.page.locator(".pair-toggle").click()
                    expect(self.page.locator("#approvalHint .with-aside")).to_be_visible()
                    self.assertGreater(self.draft.evaluate("e => e.getBoundingClientRect().width"), width * .5)
                    self.assertTrue(self.page.evaluate("document.documentElement.scrollWidth <= innerWidth"))

    def test_sending_and_the_status_line_bring_the_question_into_view(self):
        self.history()
        (self.project / "d4-mode").write_text("stop")
        self.page.set_viewport_size(dict(width=1180, height=760))
        self.open()
        scroll = self.page.locator("#msgs")
        up = lambda: (scroll.evaluate("e => e.scrollTop = 0"), self.assertEqual(scroll.evaluate("e => e.scrollTop"), 0))
        self.page.locator('#switch [data-a="gemini"]').click()
        up()
        self.draft.fill("build")
        self.draft.press("Enter")
        expect(self.page.locator(".approval")).to_be_visible()
        self.in_sight(".approval")
        up()
        self.page.wait_for_timeout(1300)  # The clock on a running reply ticks. It must not pull the reader away.
        self.assertEqual(scroll.evaluate("e => e.scrollTop"), 0)
        self.page.locator("#taskLead").click()
        self.in_sight(".approval")
        expect(self.dialog).to_be_hidden()
        self.page.locator("#taskMore").click()
        self.page.locator("#taskSummary").click()
        expect(self.dialog).to_be_visible()

    def test_the_folder_list_says_who_waits_elsewhere(self):
        other = self.home / "other"
        other.mkdir()
        self.api("projects", {"host": "local", "path": str(other)})
        (self.project / "d4-mode").write_text("stop")
        self.api(self.base + "send", {"agent": "gemini", "text": "build"})
        card = self.card()
        self.page.set_viewport_size(dict(width=390, height=780))
        self.page.goto(self.url + "/?lang=zh-TW")
        name = self.page.locator("#pname")
        expect(name).to_have_text("other", timeout=20000)
        row, menu = self.page.locator(f'.proj[data-id="{self.pid}"]'), self.page.locator("#menuBtn")
        expect(menu).to_have_attribute("aria-label", "打開專案列表，有資料夾在等你決定")
        menu.click()
        row.click()
        expect(name).to_have_text("demo")
        expect(menu).to_have_attribute("aria-label", "打開專案列表")  # The open folder already shows its own card.
        menu.click()
        self.page.locator(".proj", has_text="other").click()
        expect(name).to_have_text("other")
        expect(menu).to_have_attribute("aria-label", "打開專案列表，有資料夾在等你決定")
        menu.click()
        expect(row.locator("small")).to_have_text("等你決定")
        expect(row.locator(".is-ask")).to_have_count(1)
        # Answered in another window.
        self.api(self.base + "runs/{run_id}/approvals/{approval_id}".format(**card), dict(decision="deny"))
        expect(row.locator("small")).to_have_count(0)
        expect(menu).to_have_attribute("aria-label", "打開專案列表")

    def start_team(self, text):
        loc = self.page.locator
        loc("#modeBtn").click()
        loc(".team-toggle").click()
        for row in loc(".tm-person").all():
            row.locator("[name=joined]").set_checked(row.get_attribute("data-id") in ("claude", "codex"))
        claude = loc(".tmember[data-id=claude]")
        claude.locator("[name=job]").fill("SSH_APPROVAL_CHAIN")
        claude.locator("[name=write]").check()
        loc("[data-action=save]").click()
        self.draft.fill(text)
        with self.page.expect_request("**/team") as sent:
            self.draft.press("Enter")
        return {m["id"]: m for m in sent.value.post_data_json["team"]["members"]}

    def test_a_team_stops_from_the_room_and_takes_the_next_message(self):
        (self.project / "release").touch()
        self.open()
        loc = self.page.locator
        self.page.on("dialog", lambda d: d.accept())
        first = self.start_team("ANALYSIS_TEST")
        self.assertEqual((first["claude"]["job"], first["claude"]["write"]), ("SSH_APPROVAL_CHAIN", True))
        expect(loc(".approval")).to_be_visible(timeout=20000)
        expect(loc("#sendBtn")).to_be_disabled()  # Nothing to send. The journal has its own button.
        self.draft.fill("SSH_APPROVAL_CHAIN again")
        loc("#sendBtn").click()
        expect(loc("#toast")).to_contain_text("還沒送出")
        expect(loc("dialog[open]")).to_have_count(0)
        expect(self.draft).to_have_value("SSH_APPROVAL_CHAIN again")
        self.click("#teamBar [data-stop]", "team")
        expect(loc("#teamBar [data-stop]")).to_have_count(0, timeout=20000)
        self.wait_done(self.pid, 15)
        # The same people are ready, and nothing claims they changed.
        expect(loc("#switch .pill.on")).to_have_count(2)
        expect(loc("#approvalHint .changed")).to_have_count(0)
        expect(loc("#approvalHint .ask")).to_have_text("一律詢問")
        self.draft.focus()
        with self.page.expect_request("**/team") as sent:
            self.draft.press("Enter")
        body = sent.value.post_data_json
        self.assertNotIn("ask", body)
        self.assertEqual({m["id"]: (m["job"], m["write"]) for m in body["team"]["members"]},
                         dict(claude=("", True), codex=("", False)))
        expect(self.draft).to_have_value("")
        expect(loc(".approval")).to_be_visible(timeout=20000)  # Every edit is still asked about.
        self.click("#teamBar [data-stop]", "team")
        expect(loc("#teamBar [data-stop]")).to_have_count(0, timeout=20000)
        self.wait_done(self.pid, 15)
        # Names in the text mean new jobs, so the team is looked over first.
        self.draft.fill("@Claude ANALYSIS_TEST @Codex ANALYSIS_TEST")
        loc("#sendBtn").click()
        expect(loc(".tmember[data-id=claude] [name=job]")).to_have_value("ANALYSIS_TEST")
        expect(loc(".tmember [name=write]:checked")).to_have_count(0)
        self.page.keyboard.press("Escape")
        # So does a connection that changed meanwhile.
        self.draft.fill("ANALYSIS_TEST once more")
        self.page.evaluate("AG.codex.approval = {...AG.codex.approval, mode: 'other'}")
        loc("#sendBtn").click()
        expect(loc("[data-action=save]")).to_be_visible()

    def test_a_team_for_one_task_is_chosen_again(self):
        (self.project / "release").touch()
        self.open()
        loc = self.page.locator
        self.page.on("dialog", lambda d: d.accept())
        loc("#modeBtn").click()
        loc(".team-toggle").click()
        expect(loc(".tm-write")).to_contain_text("接著說也一樣")
        loc(".tadvanced summary").click()
        loc("[name=term]").select_option("task")
        expect(loc(".tm-write")).to_contain_text("這次任務")
        self.page.keyboard.press("Escape")
        self.assertFalse(self.api(self.base + "messages")["messages"])
