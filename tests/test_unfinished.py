"""Closing the app, a crash, and a quota that comes back: the work is still there, and nothing starts twice."""
import json
import time
from datetime import datetime, timedelta

from test_assign import step
from test_live_plan import Room, target


class Unfinished(Room):
    def path(self):
        return self.data / "rooms" / self.pid / "unfinished.json"

    def prompts(self):
        calls = map(json.loads, (self.project / "d4-calls").read_text().splitlines())
        return [p["prompt"][0]["text"] for method, p in calls if method == "session/prompt"]

    def reopen(self, *, crash=False, change=None):
        if crash:
            self.srv.kill()
            self.srv.wait()
        else:
            self.stop_service()
        if change:
            saved = json.loads(self.path().read_text())
            change(saved)
            self.path().write_text(json.dumps(saved))
        self.start_service()
        self.api("agents/refresh?pid=" + self.pid, {})
        return self.room()

    def three_steps(self, mode="stop", **fields):
        self.start(step("gemini", "implement"), step("claude", "check"), step("gemini", "summarize"), mode=mode, **fields)

    def until(self, ready, seconds=12):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            room = self.room()
            if ready(room):
                return room
            time.sleep(.1)
        self.fail(json.dumps(room, ensure_ascii=False)[-3000:])


class Reopened(Unfinished):
    def check_the_plan_is_back(self, crash):
        self.three_steps(live_fallback=target("codex"))
        run = self.wait_active()
        self.edit(run, "queue", **target("gemini"), text="a later question")
        room = self.reopen(crash=crash)
        self.assertIsNone(room["running"])
        paused = room["paused"]
        self.assertEqual((paused["run_id"], paused["live"]["blocked"], paused["live"]["index"]), (run["run_id"], "closed", 0))
        self.assertEqual([s["agent"] for s in paused["live"]["steps"]], ["gemini", "claude", "gemini"])
        self.assertEqual(paused["live"]["fallback"]["recipient"], "codex")
        self.assertEqual(paused["live"]["queue"]["text"], "a later question")
        self.assertEqual(paused["approvals"], [])
        last = room["messages"][-1]
        self.assertEqual((last["run_id"], last["closed"], last["interrupted"], last.get("error")), (run["run_id"], True, True, None))
        self.assertEqual(last["step"]["index"], 0)
        # Nothing runs until the person says so, also after opening it a second time.
        self.assertEqual(len(self.prompts()), 1)
        paused = self.reopen()["paused"]
        self.assertEqual(paused["live"]["blocked"], "closed")
        self.assertEqual(len(self.prompts()), 1)
        (self.project / "d4-mode").write_text("")
        self.edit(paused, "stash", text="and keep it short")
        self.edit(self.room()["paused"], "resume", **target("gemini"))
        room = self.finish()
        self.assertIsNone(room["paused"])
        self.assertEqual([m["step"]["index"] for m in room["messages"] if m.get("step")], [0, 0, 1, 2])
        self.assertIn("a later question", [m["text"] for m in room["messages"]])
        resumed = self.prompts()[1]
        self.assertIn("接續剛才中斷的任務", resumed)
        self.assertIn("implement", resumed)
        self.assertIn("and keep it short", resumed)
        self.assertFalse(self.path().exists())

    def test_closing_the_app_keeps_the_plan(self):
        self.check_the_plan_is_back(crash=False)

    def test_a_crash_keeps_the_plan(self):
        self.check_the_plan_is_back(crash=True)

    def test_one_plain_message_comes_back_too_and_can_be_let_go(self):
        self.start()
        self.wait_active()
        paused = self.reopen()["paused"]
        self.assertEqual(paused["live"]["blocked"], "closed")
        self.edit(paused, "dismiss")
        self.assertFalse(self.path().exists())
        self.assertIsNone(self.reopen()["paused"])
        # The next message starts clean, and tells it that its last work was cut off.
        self.start(mode="")
        self.finish()
        self.assertIn("因為程式關閉而中斷", self.prompts()[-1])
        self.start(mode="")
        self.finish()
        self.assertNotIn("因為程式關閉而中斷", self.prompts()[-1])

    def test_what_the_person_stopped_or_finished_does_not_come_back(self):
        self.start()
        run = self.wait_active()
        self.api(self.base + "stop", {"run_id": run["run_id"]})
        self.finish()
        self.assertFalse(self.path().exists())
        self.start(mode="")
        self.finish()
        self.assertFalse(self.path().exists())
        self.assertIsNone(self.reopen()["paused"])

    def test_a_pause_keeps_its_notes_and_its_reason(self):
        self.three_steps()
        self.edit(self.wait_active(), "pause")
        self.edit(self.finish()["paused"], "stash", text="use the small layout")
        paused = self.reopen()["paused"]
        self.assertEqual((paused["live"]["blocked"], paused["live"]["reason"]), ("paused", ""))
        self.assertEqual([(n["text"], n["pending"]) for n in paused["live"]["notes"]], [("use the small layout", True)])
        (self.project / "d4-mode").write_text("")
        self.edit(paused, "resume", **target("gemini"))
        self.assertIsNone(self.finish()["paused"])
        self.assertIn("use the small layout", self.prompts()[1])

    def test_an_unsent_change_of_direction_is_kept_when_the_app_closes(self):
        self.start(mode="hold-cancel")
        self.edit(self.wait_active(), "takeover", **target("codex"), text="only the header")
        room = self.reopen()
        self.assertIsNone(room["running"])
        self.assertEqual([n["text"] for n in room["paused"]["live"]["notes"]] or
                         [m["text"] for m in room["messages"] if m.get("text") == "only the header"], ["only the header"])
        self.assertFalse(self.cli.with_suffix(".turn-args").exists())

    def test_clearing_the_chat_or_removing_the_folder_forgets_it(self):
        self.start()
        self.edit(self.wait_active(), "pause")
        self.finish()
        self.assertTrue(self.path().exists())
        self.api(self.base + "reset", {})
        self.assertFalse(self.path().exists())
        self.start()
        self.edit(self.wait_active(), "pause")
        self.finish()
        self.api("projects/" + self.pid, method="DELETE")
        self.assertFalse(self.path().exists())

    def test_a_damaged_file_never_stops_the_service(self):
        self.stop_service()
        self.path().parent.mkdir(parents=True, exist_ok=True)
        for text in ("", "[]", "{}", '{"run": {}, "plan": {}, "queue": null}'):
            with self.subTest(text=text):
                self.path().write_text(text)
                self.start_service()
                self.assertIsNone(self.room()["paused"])
                self.stop_service()


class QuotaBack(Unfinished):
    def run_out(self, **fields):
        at = datetime.now() + timedelta(hours=2)
        (self.project / "d4-when").write_text(at.strftime("%I:%M %p"))
        self.three_steps(mode="quota", **fields)
        paused = self.finish()["paused"]
        return paused, at.replace(second=0, microsecond=0).timestamp() * 1000 + 60_000

    def test_it_goes_on_by_itself_at_the_time_its_provider_gave(self):
        paused, at = self.run_out()
        self.assertEqual((paused["live"]["blocked"], paused["live"]["resume_at"]), ("quota", at))
        (self.project / "d4-mode").write_text("")
        self.edit(paused, "stash", text="use metric units")

        def almost_there(saved):
            saved["plan"]["resume_at"] = int(time.time() * 1000) + 3000
        paused = self.reopen(change=almost_there)["paused"]
        self.assertIsNotNone(paused["live"]["resume_at"])
        self.assertEqual(len(self.prompts()), 1)
        room = self.until(lambda r: not r["paused"] and not r["running"] and r["messages"][-1].get("step", {}).get("index") == 2, 20)
        resumed, = [m for m in room["messages"] if m.get("action") == "auto_resume"]
        self.assertEqual((resumed["agent"], resumed["text"]), ("gemini", ""))
        self.assertEqual([m["agent"] for m in room["messages"] if m.get("step")], ["gemini", "gemini", "claude", "gemini"])
        self.assertIn("use metric units", self.prompts()[1])
        self.assertIn("partial work before interruption", self.prompts()[1])

    def test_a_successful_reply_with_a_reset_time_never_schedules_work(self):
        (self.project / "d4-when").write_text((datetime.now() + timedelta(hours=2)).strftime("%I:%M %p"))
        self.start(mode="quota-notice")
        room = self.finish()
        self.assertEqual(room["messages"][-1]["quota"], "unconfirmed")
        self.assertIsNone(room["paused"]["live"]["resume_at"])

    def test_another_quota_error_with_progress_waits_after_one_auto_resume(self):
        self.run_out()
        self.reopen(change=lambda s: s["plan"].update(resume_at=int(time.time() * 1000) + 3000))
        room = self.until(lambda r: r["paused"] and any(m.get("action") == "auto_resume" for m in r["messages"]))
        self.assertEqual(len(self.prompts()), 2)
        self.assertIsNone(room["paused"]["live"]["resume_at"])

    def test_a_changed_policy_does_not_authorize_a_sleeping_task(self):
        self.run_out()
        self.api(self.base + "approval-policy", dict(mode="allow", confirmed=True, expected_revision=self.policy))
        self.reopen(change=lambda s: s["plan"].update(resume_at=int(time.time() * 1000) + 3000))
        room = self.until(lambda r: r["paused"] and not r["paused"]["live"]["resume_at"])
        self.assertEqual(len(self.prompts()), 1)
        self.assertIn("要不要先問你", room["paused"]["live"]["reason"])

    def test_the_person_can_ask_it_to_wait(self):
        paused, _ = self.run_out()
        self.edit(paused, "wait")
        paused = self.room()["paused"]
        self.assertEqual((paused["live"]["blocked"], paused["live"]["resume_at"]), ("quota", None))
        self.assertIn("等額度恢復", paused["live"]["reason"])
        self.refused(paused, "wait")
        self.assertIsNone(self.reopen()["paused"]["live"]["resume_at"])

    def test_a_reset_that_passed_while_closed_waits_for_the_person(self):
        self.run_out()

        def long_ago(saved):
            saved["plan"]["resume_at"] = int(time.time() * 1000) - 60_000
        paused = self.reopen(change=long_ago)["paused"]
        self.assertEqual((paused["live"]["blocked"], paused["live"]["resume_at"]), ("quota", None))
        self.assertIn("應該恢復了", paused["live"]["reason"])
        time.sleep(6)  # longer than one look at the clock
        self.assertEqual(len(self.prompts()), 1)

    def test_a_backup_still_comes_first(self):
        paused, _ = self.run_out(live_fallback=target("codex"))
        self.assertIsNone(paused)
        self.assertIn("auto_takeover", [m.get("action") for m in self.room()["messages"]])

    def test_no_stated_time_means_no_guess(self):
        self.three_steps(mode="quota")
        self.assertIsNone(self.finish()["paused"]["live"]["resume_at"])

    def test_it_tries_again_later_when_the_agent_is_not_ready(self):
        self.run_out()
        self.cfg["agents"]["gemini"]["enabled"] = False
        self.configure()
        soon = int(time.time() * 1000) + 1500

        def now(saved):
            saved["plan"]["resume_at"] = soon
        self.reopen(change=now)
        paused = self.until(lambda r: r["paused"]["live"]["resume_at"] != soon)["paused"]
        self.assertGreater(paused["live"]["resume_at"], time.time() * 1000 + 4 * 60_000)
        self.assertIn("還接不上", paused["live"]["reason"])
        self.assertEqual(len(self.prompts()), 1)
