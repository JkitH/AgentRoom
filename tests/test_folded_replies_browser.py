"""Several people answer one request. Their results stay readable, and one failure never ends the work."""
import json
import time

from test_assign import BROWSER, step, sync_playwright
from test_live_plan_browser import RoomBrowser
import team_room as tr

if sync_playwright:
    from playwright.sync_api import expect

LONG = "\n\n".join(["### Findings", "**The button** is covered on phones.", *(f"- Detail {i} about the page" for i in range(9))])


@BROWSER
class Replies(RoomBrowser):
    def seed(self, asked, *replies):
        folder = self.data / "rooms" / self.pid
        folder.mkdir(parents=True, exist_ok=True)
        now = int(time.time() * 1000)
        msgs = [dict(id="m_q", ts=now, role="user", agent="claude", text="Why does checkout fail?", files=[], **asked)]
        for i, (agent, more) in enumerate(replies):
            msgs.append(dict(dict(id=f"m_{i}", ts=now + i, role="agent", agent=agent, text=LONG, tools=[], ms=9000,
                                  run_id=f"r{i}", request_id="m_q"), **more))
        (folder / "chat.jsonl").write_text("".join(json.dumps(m) + "\n" for m in msgs))

    def test_everyone_can_be_told_apart(self):
        far = dict(agent="hermes", remote_target="user@nord", text="ok")
        self.seed({}, ("claude", dict(text="ok")), ("hermes", far),
                  ("hermes", dict(far, profile="editor")), ("hermes", dict(far, profile="editor", instance_name="小編")))
        self.open()
        self.page.evaluate("AG.hermes = {...AG.hermes, name: '現在選的', nickname: '現在選的'}; render()")
        names = self.page.locator(".m.agent .who")
        # A name comes from the reply itself, not from the identity picked now.
        expect(names.locator("b")).to_have_text(["Claude", "Hermes", "Hermes · editor", "小編"])
        expect(names.nth(0).locator(".away")).to_have_count(0)
        for i in (1, 2, 3):
            expect(names.nth(i).locator(".away")).to_have_text("user@nord")
        expect(names.nth(3)).to_contain_text("editor")

    def test_a_discussion_shows_every_answer_at_once(self):
        self.seed(dict(agents=["claude", "codex", "gemini"]), ("claude", {}), ("codex", {}), ("gemini", dict(text="Short answer")))
        self.open()
        cards = self.page.locator(".says .m.agent")
        expect(cards).to_have_count(3)
        self.assertEqual(cards.evaluate_all("c => c.map(x => x.classList.contains('folded'))"), [True, True, False])
        expect(cards.nth(0).locator(".gist")).to_have_text("The button is covered on phones.")
        expect(cards.nth(0).locator(".said > .body")).to_be_hidden()
        expect(cards.nth(2).locator("[data-fold]")).to_have_count(0)
        self.assertTrue(self.page.locator("#msgs").evaluate("e => e.scrollHeight <= e.clientHeight"))
        button = cards.nth(0).locator("[data-fold]")
        expect(button).to_have_attribute("aria-expanded", "false")
        button.press("Enter")
        expect(cards.nth(0).locator(".said > .body")).to_be_visible()
        expect(button).to_have_attribute("aria-expanded", "true")
        expect(cards.nth(0).locator(".gist")).to_be_hidden()
        expect(cards.nth(1).locator(".said > .body")).to_be_hidden()
        cards.nth(1).locator(".gist").click()
        expect(cards.nth(1).locator(".said > .body")).to_be_visible()
        # New messages redraw the room. What the person opened stays open.
        self.api(self.base + "send", dict(agent="claude", text="thanks"))
        self.wait_done(self.pid)
        expect(self.page.locator(".m.agent")).to_have_count(4)
        expect(cards.nth(0).locator(".said > .body")).to_be_visible()

    def test_work_done_in_turn_keeps_the_latest_result_and_every_problem_in_view(self):
        jobs = [step("claude", "find the cause", True), step("codex", "fix it"), step("gemini", "check it", True)]
        part = lambda i: dict(step=dict(index=i, count=3, text=jobs[i]["text"], readonly=jobs[i]["readonly"]))
        self.seed(dict(steps=jobs), ("claude", part(0)), ("codex", dict(part(1), error="It stopped halfway")), ("gemini", part(2)))
        self.page.set_viewport_size(dict(width=390, height=780))
        self.open()
        cards = self.page.locator(".m.agent")
        self.assertEqual(cards.evaluate_all("c => c.map(x => x.classList.contains('folded'))"), [True, True, False])
        expect(cards.nth(0).locator(".job")).to_have_text("find the cause")
        expect(cards.nth(1).locator(".err-box")).to_be_visible()
        expect(cards.nth(2).locator(".said > .body")).to_be_visible()
        self.assertTrue(self.page.evaluate("document.documentElement.scrollWidth <= innerWidth"))

    def test_a_single_long_answer_is_never_folded(self):
        self.seed({}, ("claude", {}))
        self.open()
        expect(self.page.locator(".said > .body")).to_be_visible()
        expect(self.page.locator("[data-fold]")).to_have_count(0)

    def test_a_failed_step_continues_from_the_task_bar(self):
        (self.project / "d4-mode").write_text("broken")
        self.api(self.base + "send", dict(text="all", steps=[step("gemini", "build"), step("claude", "check")]))
        self.open()
        expect(self.page.locator("#taskState")).to_contain_text("這一步沒做完")
        expect(self.page.locator(".skipped")).to_have_count(0)
        (self.project / "d4-mode").write_text("")
        self.click("#taskResume")
        self.wait_done(self.pid, 15)
        expect(self.page.locator("#taskResume")).to_be_hidden()
        self.assertEqual([m["agent"] for m in self.api(self.base + "messages")["messages"] if m.get("step")], ["gemini", "gemini", "claude"])

    def test_a_broken_reply_can_carry_on_without_retyping(self):
        (self.project / "d4-mode").write_text("broken")
        self.api(self.base + "send", dict(agent="gemini", text="build the page"))
        self.open()
        self.page.locator("[data-help=continue]").click()
        expect(self.draft).to_have_value("接著做完剛才中斷的工作。先看哪些已經做好，不要重做。")
        self.assertEqual(len(self.api(self.base + "messages")["messages"]), 2)  # Nothing is sent by itself.

    def test_the_team_bar_tries_a_failed_job_again(self):
        people, options = tr.settings(dict(members=[dict(id=k, key=k, job=k + " job") for k in ("claude", "codex")]))
        for key, person in people.items():
            person["name"] = key.title()
        task = tr.create("m_q", "ANALYSIS_TEST", people, options)
        task.update(english=False, files=[])
        (self.project / "release").touch()
        task["policy"] = self.api(self.base + "messages")["policy"]["revision"]
        team = tr.Team(task)
        team.complete(task["pending"].pop(0), "", "connection lost")
        self.seed(dict(team=True), ("claude", dict(team_result=True, error="connection lost", text="")))
        (self.data / "rooms" / self.pid / "meetings.json").write_text(json.dumps(dict(tasks=[task])))
        self.open()
        self.page.locator("#teamBar [data-journal]").click()
        box = self.page.locator("dialog[open]")
        expect(box.locator('[data-op="retry"], [data-act="retry"], button:has-text("再試一次")').first).to_be_visible()
        self.page.keyboard.press("Escape")
        self.click("#teamBar [data-quick=retry]", "team")
        self.wait_done(self.pid, 15)
        for _ in range(100):
            now = self.api(self.base + "messages")["teams"]["tasks"][-1]
            if now["status"] == "done":
                break
            time.sleep(.05)
        self.assertEqual(now["status"], "done", now["events"][3:])
        expect(self.page.locator("#teamBar .tquick")).to_have_count(0)
