"""Exercise live plan edits, ownership and quota recovery with disposable CLI peers."""
import json
import time
from urllib.error import HTTPError

from test_assign import step
from test_project_locations import ProjectService


def target(agent, readonly=False):
    return dict(agent=agent, expected_recipient=agent, expected_approval="readonly" if readonly else "interactive")


class Room(ProjectService):
    def setUp(self):
        super().setUp()
        self.pid = self.api("projects", {"host": "local", "path": str(self.project)})["project"]["id"]
        self.base = f"projects/{self.pid}/"
        self.api("agents/refresh?pid=" + self.pid, {})
        self.policy = self.room()["policy"]["revision"]

    def room(self):
        return self.api(self.base + "messages")

    def start(self, *steps, mode="stop", **fields):
        (self.project / "d4-mode").write_text(mode)
        body = dict(text="original request", expected_policy_revision=self.policy, **fields)
        if steps:
            body["steps"] = steps
        else:
            body.setdefault("agent", "gemini")
        self.api(self.base + "send", body)

    def wait_active(self):
        for _ in range(250):
            room = self.room()
            run = room["running"]
            self.assertIsNotNone(run, room["messages"])
            if run["approvals"] or run["text"]:
                return run
            time.sleep(.03)
        self.fail("The fixture never reached its waiting point")

    def edit(self, run, action, **fields):
        body = dict(run_id=run["run_id"], request_id=run["request_id"], action=action,
                    revision=run["live"]["revision"], expected_policy_revision=self.policy)
        return self.api(self.base + "live", {**body, **fields})

    def refused(self, run, action, **fields):
        with self.assertRaises(HTTPError) as err:
            self.edit(run, action, **fields)
        self.assertEqual(err.exception.code, 409)

    def finish(self):
        self.wait_done(self.pid, 15)
        return self.room()

    def attachment(self, name):
        path = self.project / ".agentroom" / "files" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("sample")
        return {"name": name, "path": str(path.relative_to(self.project))}

    def codex_prompt(self):
        return json.loads(self.cli.with_suffix(".turn-args").read_text())["turn"]["input"][0]["text"]

    def acp_prompt(self):
        calls = map(json.loads, (self.project / "d4-calls").read_text().splitlines())
        return [p["prompt"][0]["text"] for method, p in calls if method == "session/prompt"][-1]


class LivePlan(Room):
    def test_reassign_running_and_same_owner_only_preserves_access(self):
        self.start(step("gemini", "implement"), step("claude", "verify"),
                   step("gemini", "ANALYSIS_TEST inspect", True))
        lead = self.wait_active()
        (self.project / "release").touch()
        self.edit(lead, "reassign", **target("codex"), index=0, remaining=True)
        room = self.finish()
        self.assertTrue((self.project / "cancel-received").exists())
        replies = [m for m in room["messages"] if m.get("step")]
        self.assertTrue(replies[0]["interrupted"])
        self.assertEqual([(m["agent"], m["step"]["index"], m["step"]["readonly"]) for m in replies],
                         [("gemini", 0, False), ("codex", 0, False), ("claude", 1, False), ("codex", 2, True)])
        self.assertFalse([m for m in replies if m.get("error")], replies)
        self.assertEqual(replies[-1]["text"], "Codex started and finished")

    def test_stash_during_cancellation_reaches_only_the_next_writer(self):
        self.start(mode="hold-cancel")
        self.edit(self.wait_active(), "takeover", **target("codex"), text="desktop only")
        try:
            stopping = self.room()["running"]
            self.assertTrue(stopping["switching"])
            self.edit(stopping, "stash", text="also support small phones", scope="all")
            self.assertFalse(self.cli.with_suffix(".turn-args").exists())
        finally:
            (self.project / "release-cancel").touch()
        room = self.finish()
        self.assertTrue((self.project / "cancel-received").exists())
        self.assertEqual(room["messages"][-1]["agent"], "codex")
        prompt = self.codex_prompt().split("【使用者補充")[-1]
        self.assertLess(prompt.index("desktop only"), prompt.index("also support small phones"))
        self.assertNotIn("also support small phones", self.acp_prompt())

    def test_future_reassignment_and_conflicts_do_not_interrupt_the_writer(self):
        self.start(step("gemini", "draft"), step("claude", "review"), step("claude", "finish"))
        original = self.wait_active()
        self.edit(original, "reassign", **target("codex"), index=1, remaining=False)
        run = self.room()["running"]
        self.assertEqual(run["run_id"], original["run_id"])
        self.assertEqual([s["agent"] for s in run["live"]["steps"]], ["gemini", "codex", "claude"])
        self.refused(original, "reassign", **target("codex"), index=2, remaining=False)
        for override in (dict(index=-1), dict(index=99), dict(expected_recipient="claude"),
                         dict(expected_approval="readonly"), dict(expected_policy_revision="old")):
            with self.subTest(override=override):
                self.refused(run, "reassign", **{**target("codex"), "index": 0, "remaining": False, **override})
        insert = dict(target("codex", True), readonly=True, position="next", text="verify")
        for bad in (dict(readonly=False), dict(position="first"), dict(files=[{"path": "missing.txt"}])):
            with self.subTest(bad=bad):
                self.refused(run, "insert", **{**insert, **bad})
        self.assertEqual(self.room()["running"]["live"], run["live"])
        self.assertFalse((self.project / "cancel-received").exists())
        self.edit(run, "pause")
        paused = self.finish()["paused"]
        self.edit(paused, "reassign", **target("claude"), index=0, remaining=False)
        room = self.finish()
        self.assertEqual([m["agent"] for m in room["messages"] if m.get("step")],
                         ["gemini", "claude", "codex", "claude"])

    def test_single_request_becomes_plan_with_next_and_last_while_codex_keeps_running(self):
        (self.project / "d2-mode").write_text("steer")
        self.start(agent="codex", mode="")
        first = self.wait_active()
        self.edit(first, "insert", **target("claude"), readonly=False, position="last", text="wrap up")
        self.edit(self.room()["running"], "insert", **target("gemini"), readonly=False,
                  position="next", text="check the layout", files=[self.attachment("layout.txt")])
        run = self.room()["running"]
        self.assertEqual(first["run_id"], run["run_id"])
        self.assertEqual([s["text"] for s in run["live"]["steps"]],
                         ["original request", "check the layout", "wrap up"])
        self.edit(run, "steer", **target("codex"), text="hide private notes", scope="all")
        room = self.finish()
        replies = [m for m in room["messages"] if m.get("step")]
        self.assertEqual([m["agent"] for m in replies], ["codex", "gemini", "claude"])
        self.assertEqual(replies[0]["run_id"], first["run_id"])
        self.assertFalse([m for m in replies if m.get("error")], replies)
        prompt = self.acp_prompt().split("【你的工作】")[-1]
        for marker in ("check the layout", "layout.txt", "hide private notes"):
            self.assertIn(marker, prompt)

    def test_stashed_requirements_have_separate_scopes_and_attachments(self):
        self.start(step("gemini", "design"), step("gemini", "verify"), mode="hold-cancel")
        self.edit(self.wait_active(), "pause")
        try:
            self.edit(self.room()["running"], "stash", text="show only the replay", scope="all",
                      files=[self.attachment("shared.txt")])
        finally:
            (self.project / "release-cancel").touch()
        paused = self.finish()["paused"]
        self.edit(paused, "stash", text="one-time instruction", scope="step",
                  files=[self.attachment("local.txt")])
        saved = self.room()["paused"]
        self.assertEqual([(n["scope"], n["pending"]) for n in saved["live"]["notes"]],
                         [("all", True), ("step", True)])
        (self.project / "d4-mode").write_text("")
        self.edit(saved, "reassign", **target("codex"), index=0, remaining=False)
        room = self.finish()
        self.assertIsNone(room["paused"])
        self.assertEqual([m["agent"] for m in room["messages"] if m.get("step")], ["gemini", "codex", "gemini"])
        current = self.codex_prompt().split("【你的工作】")[-1]
        following = self.acp_prompt()
        for marker in ("show only the replay", "shared.txt"):
            self.assertIn(marker, current)
            self.assertIn(marker, following)
        for marker in ("one-time instruction", "local.txt"):
            self.assertIn(marker, current)
            self.assertNotIn(marker, following)

    def test_unavailable_next_agent_keeps_completed_result_and_can_be_replaced(self):
        (self.project / "d2-mode").write_text("steer")
        self.start(agent="codex", mode="")
        self.edit(self.wait_active(), "insert", **target("claude"), readonly=False, position="next", text="verify")
        self.cfg["agents"]["claude"]["enabled"] = False
        self.configure()
        self.edit(self.room()["running"], "steer", **target("codex"), text="keep the results")
        waiting = self.finish()["paused"]
        self.assertEqual((waiting["live"]["index"], waiting["live"]["blocked"]), (1, "handoff"))
        self.assertTrue(waiting["live"]["notes"][0]["pending"])
        self.edit(waiting, "reassign", **target("gemini"), index=1)
        room = self.finish()
        self.assertIsNone(room["paused"])
        self.assertEqual([m["agent"] for m in room["messages"] if m.get("step")], ["codex", "gemini"])
        self.assertIn("【Codex 的結果】", self.acp_prompt())
        self.assertIn("keep the results", self.acp_prompt())

    def test_another_tab_cannot_replace_pause_and_discarded_stash_is_not_history(self):
        self.start(mode="quota")
        self.edit(self.finish()["paused"], "stash", text="unsent note", files=[self.attachment("unsent.txt")])
        with self.assertRaises(HTTPError) as err:
            self.start(agent="codex")
        self.assertEqual(err.exception.code, 409)
        self.edit(self.room()["paused"], "dismiss")
        self.start(agent="codex")
        self.finish()
        self.assertNotIn("unsent", self.codex_prompt())

    def test_quota_defaults_to_waiting_and_can_resume_without_retyping(self):
        self.start(step("gemini", "implement"), step("claude", "ANALYSIS_TEST verify", True),
                   step("gemini", "finish work"), mode="quota")
        room = self.finish()
        paused = room["paused"]
        self.assertEqual(paused["live"]["blocked"], "quota")
        self.assertIsNone(paused["live"]["fallback"])
        self.assertEqual([m["agent"] for m in room["messages"] if m.get("step")], ["gemini"])
        (self.project / "release").touch()
        self.edit(paused, "reassign", **target("codex"), index=0, remaining=False)
        room = self.finish()
        # The original owner still has the last step. Pause *before* opening another session.
        last = room["paused"]
        self.assertEqual((last["live"]["index"], last["live"]["blocked"]), (2, "quota"))
        self.assertEqual((self.project / "d4-calls").read_text().count('"session/prompt"'), 1)
        self.assertEqual([m["agent"] for m in room["messages"] if m.get("step")], ["gemini", "codex", "claude"])
        self.assertIn("partial work before interruption", self.codex_prompt())
        (self.project / "d4-mode").write_text("")
        self.edit(last, "reassign", **target("gemini"), index=2, remaining=False)
        room = self.finish()
        self.assertIsNone(room["paused"])
        self.assertEqual(room["messages"][-1]["step"]["index"], 2)
        self.assertIn("finish work", self.acp_prompt())

    def test_preselected_fallback_handles_fast_quota_before_any_manual_action(self):
        self.start(step("gemini", "build"), step("claude", "check"), step("gemini", "summarize"),
                   mode="quota", live_fallback=target("codex"))
        room = self.finish()
        self.assertIsNone(room["paused"])
        self.assertEqual([m["agent"] for m in room["messages"] if m.get("action") == "auto_takeover"], ["codex"])
        self.assertEqual([(m["agent"], m["step"]["index"]) for m in room["messages"] if m.get("step")],
                         [("gemini", 0), ("codex", 0), ("claude", 1), ("codex", 2)])

    def test_invalid_preselection_starts_nothing(self):
        body = dict(agent="gemini", text="do not start", live_fallback=target("codex"))
        wrong_agent = dict(target("codex"), expected_recipient="claude")
        for fields in ({}, dict(expected_policy_revision="old"),
                       dict(expected_policy_revision=self.policy, live_fallback=wrong_agent)):
            with self.subTest(fields=fields):
                with self.assertRaises(HTTPError) as err:
                    self.api(self.base + "send", {**body, **fields})
                self.assertEqual(err.exception.code, 409)
        self.assertEqual(self.room()["messages"], [])

    def test_unconfirmed_quota_notice_needs_a_person_even_with_fallback(self):
        self.start(mode="quota-notice", live_fallback=target("codex"))
        room = self.finish()
        self.assertEqual(room["messages"][-1]["quota"], "unconfirmed")
        self.assertIsNotNone(room["paused"])
        self.assertFalse(self.cli.with_suffix(".turn-args").exists())

    def test_live_fallback_stops_if_the_backup_is_exhausted_too(self):
        self.start()
        self.edit(self.wait_active(), "fallback", **target("codex"))
        run = self.room()["running"]
        self.assertEqual(run["live"]["fallback"]["recipient"], "codex")
        (self.project / "d4-mode").write_text("quota")
        (self.project / "d2-mode").write_text("quota")
        self.edit(run, "steer", **target("gemini"), text="continue", scope="all")
        room = self.finish()
        self.assertEqual(room["paused"]["live"]["blocked"], "quota")
        self.assertCountEqual(room["paused"]["live"]["exhausted"], ["gemini", "codex"])
        self.assertEqual([m["agent"] for m in room["messages"] if m.get("action") == "auto_takeover"], ["codex"])
        self.assertIn("continue", self.codex_prompt())

    def test_cancelled_backup_cannot_take_over(self):
        self.start()
        self.edit(self.wait_active(), "fallback", **target("codex"))
        self.edit(self.room()["running"], "fallback", clear=True)
        (self.project / "d4-mode").write_text("quota")
        self.edit(self.room()["running"], "steer", **target("gemini"), text="continue")
        room = self.finish()
        self.assertEqual(room["paused"]["live"]["blocked"], "quota")
        self.assertIsNone(room["paused"]["live"]["fallback"])
        self.assertFalse(self.cli.with_suffix(".turn-args").exists())

    def test_disabled_backup_is_revalidated_before_launch_and_does_not_lose_the_job(self):
        self.start(live_fallback=target("codex"))
        lead = self.wait_active()
        self.cfg["agents"]["codex"]["enabled"] = False
        self.configure()
        (self.project / "d4-mode").write_text("quota")
        self.edit(lead, "steer", **target("gemini"), text="keep the current layout")
        paused = self.finish()["paused"]
        self.assertEqual(paused["live"]["blocked"], "handoff")
        self.assertFalse(self.cli.with_suffix(".turn-args").exists())
        self.assertEqual(paused["live"]["notes"][0]["text"], "keep the current layout")
        self.edit(paused, "reassign", index=0, remaining=False, **target("claude"))
        room = self.finish()
        self.assertIsNone(room["paused"])
        self.assertEqual(room["messages"][-1]["agent"], "claude")

    def test_no_automatic_handoff_for_chat_text_or_short_term_throttling(self):
        for mode in ("quoted-quota", "rate-limit"):
            with self.subTest(mode=mode):
                self.start(mode=mode, live_fallback=target("codex"))
                room = self.finish()
                self.assertFalse([m for m in room["messages"] if m.get("action") == "auto_takeover"])
                self.assertFalse(self.cli.with_suffix(".turn-args").exists())
                if mode == "quoted-quota":
                    self.assertIsNone(room["paused"])
                    self.assertIn("exhausted your quota", room["messages"][-1]["text"])
                else:
                    self.assertEqual(room["paused"]["live"]["blocked"], "rate_limit")
                    self.assertEqual(room["paused"]["live"]["exhausted"], [])

    def test_throttling_without_backup_keeps_new_steps_and_notes(self):
        self.start()
        self.edit(self.wait_active(), "insert", **target("codex"), readonly=False, position="next", text="check layout")
        (self.project / "d4-mode").write_text("rate-limit")
        self.edit(self.room()["running"], "steer", **target("gemini"), text="use dark mode")
        paused = self.finish()["paused"]
        self.assertEqual(paused["live"]["blocked"], "rate_limit")
        self.assertEqual(paused["live"]["exhausted"], [])
        self.assertFalse(self.cli.with_suffix(".turn-args").exists())
        self.edit(paused, "reassign", **target("claude"), index=0)
        room = self.finish()
        self.assertIsNone(room["paused"])
        self.assertEqual(room["messages"][-1]["agent"], "codex")
        self.assertIn("use dark mode", self.codex_prompt())
        self.assertIn("check layout", self.codex_prompt())

    def queued_limit(self, backup=False):
        self.start()
        self.edit(self.wait_active(), "queue", **target("gemini"), text="check contrast",
                  files=[self.attachment("contrast.txt")], scope="step")
        if backup:
            self.edit(self.room()["running"], "fallback", **target("codex"))
        (self.project / "d4-mode").write_text("quota")
        self.edit(self.room()["running"], "steer", **target("gemini"), text="use dark mode")
        return self.finish()["paused"]

    def test_paused_queue_moves_to_notes_exactly_once(self):
        paused = self.queued_limit()
        queued = paused["live"]["queue"]["id"]
        self.refused(paused, "stash", queued_id="wrong")
        self.assertEqual(self.room()["paused"]["live"]["queue"]["id"], queued)
        self.edit(paused, "stash", queued_id=queued)
        self.refused(paused, "stash", queued_id=queued)
        paused = self.room()["paused"]
        self.assertIsNone(paused["live"]["queue"])
        note = paused["live"]["notes"][-1]
        self.assertEqual((note["text"], note["scope"], note["pending"]), ("check contrast", "step", True))
        self.edit(paused, "fallback", **target("codex"), take_over=True)
        room = self.finish()
        self.assertEqual(room["messages"][-1]["agent"], "codex")
        self.assertEqual(sum(m.get("quota") == "exhausted" for m in room["messages"]), 1)
        self.assertEqual(self.codex_prompt().count("check contrast"), 1)
        self.assertIn("contrast.txt", self.codex_prompt())

    def test_exhausted_queue_requires_a_separate_destination_decision(self):
        paused = self.queued_limit(backup=True)
        self.assertEqual(paused["live"]["blocked"], "queue")
        self.assertEqual(paused["live"]["suggested"], "codex")
        queued = paused["live"]["queue"]["id"]
        self.assertNotIn("check contrast", self.codex_prompt())
        self.refused(paused, "resume", **target("gemini"))
        self.refused(paused, "send_queue", **target("codex"), id="wrong")
        self.refused(paused, "send_queue", **target("codex", True), id=queued)
        self.edit(paused, "send_queue", **target("codex"), id=queued)
        self.refused(paused, "send_queue", **target("codex"), id=queued)
        room = self.finish()
        self.assertIsNone(room["paused"])
        self.assertEqual(sum(m.get("quota") == "exhausted" for m in room["messages"]), 1)
        self.assertEqual([m["agent"] for m in room["messages"] if m.get("action") == "queue"], ["codex"])
        self.assertIn("check contrast", self.codex_prompt())
        self.assertIn("contrast.txt", self.codex_prompt())

    def test_held_queue_can_be_cancelled_without_replaying_finished_work(self):
        paused = self.queued_limit(backup=True)
        self.assertEqual(paused["live"]["blocked"], "queue")
        self.edit(paused, "cancel_queue", id=paused["live"]["queue"]["id"])
        room = self.room()
        self.assertFalse(room["paused"] or room["runs"])
        self.assertFalse(any(m.get("action") == "queue" for m in room["messages"]))

    def test_held_queue_can_retry_the_original_agent_after_reset(self):
        paused = self.queued_limit(backup=True)
        (self.project / "d4-mode").write_text("")
        self.edit(paused, "send_queue", id=paused["live"]["queue"]["id"], **target("gemini"))
        room = self.finish()
        self.assertIsNone(room["paused"])
        self.assertEqual(room["messages"][-1]["agent"], "gemini")
        self.assertIn("check contrast", self.acp_prompt())

    def test_rate_limit_can_retry_without_auto_switching(self):
        self.start(mode="rate-limit")
        paused = self.finish()["paused"]
        self.assertEqual(paused["live"]["blocked"], "rate_limit")
        self.refused(paused, "fallback", **target("codex"), take_over=True)
        (self.project / "d4-mode").write_text("")
        self.edit(paused, "resume", **target("gemini"))
        room = self.finish()
        self.assertIsNone(room["paused"])
        self.assertEqual(room["messages"][-1]["text"], "done")

    def test_new_backup_takes_over_remaining_steps_without_retrying_exhausted_agent(self):
        self.start(step("gemini", "build"), step("claude", "check"), step("gemini", "finish"), mode="quota")
        paused = self.finish()["paused"]
        self.refused(paused, "fallback", **target("gemini"), take_over=True)
        self.edit(paused, "fallback", **target("codex"), take_over=True)
        room = self.finish()
        self.assertIsNone(room["paused"])
        self.assertEqual([m["agent"] for m in room["messages"] if m.get("step")],
                         ["gemini", "codex", "claude", "codex"])
        self.assertIn("finish", self.codex_prompt())

    def test_a_failed_step_keeps_the_rest_of_the_plan(self):
        self.start(step("claude", "look"), step("gemini", "build"), step("codex", "check"), mode="broken")
        room = self.finish()
        paused = room["paused"]
        self.assertEqual((paused["live"]["index"], paused["live"]["blocked"]), (1, "failed"))
        failed = room["messages"][-1]
        self.assertIn("失敗", failed["error"])
        self.assertNotIn("help", failed)
        self.assertEqual([m["agent"] for m in room["messages"] if m.get("step")], ["claude", "gemini"])  # The next one waits.
        self.edit(paused, "resume", **target("gemini"))  # It may fail again without losing anything.
        paused = self.finish()["paused"]
        self.assertEqual((paused["live"]["index"], paused["live"]["blocked"]), (1, "failed"))
        (self.project / "d4-mode").write_text("")
        self.edit(paused, "resume", **target("gemini"))
        room = self.finish()
        self.assertIsNone(room["paused"])
        self.assertEqual([m["agent"] for m in room["messages"] if m.get("step")], ["claude", "gemini", "gemini", "gemini", "codex"])
        self.assertIn("【Antigravity 的結果】", self.codex_prompt())

    def test_someone_else_can_finish_a_failed_step(self):
        self.start(step("gemini", "build"), step("claude", "check"), mode="broken")
        self.edit(self.finish()["paused"], "reassign", **target("codex"), index=0)
        room = self.finish()
        self.assertIsNone(room["paused"])
        self.assertEqual([m["agent"] for m in room["messages"] if m.get("step")], ["gemini", "codex", "claude"])

    def test_a_broken_reply_offers_to_carry_on_and_asks_nobody_to_wait(self):
        self.start(mode="broken")
        room = self.finish()
        self.assertIsNone(room["paused"])
        self.assertEqual(room["messages"][-1]["help"], "continue")

    def test_only_real_work_keeps_the_mac_awake(self):
        busy = lambda: self.api("activity")["projects"][0]["busy"]
        self.assertFalse(busy())
        self.start()
        self.wait_active()
        self.assertFalse(busy())  # It waits for an answer.
        self.edit(self.room()["running"], "pause")
        self.edit(self.finish()["paused"], "dismiss")
        self.start(step("codex", "ANALYSIS_TEST look", True), step("claude", "check"), mode="")
        self.wait_active()
        self.assertTrue(busy())
        (self.project / "release").touch()
        self.finish()
        self.assertFalse(busy())

    def test_setting_backup_never_starts_a_manually_paused_task(self):
        self.start()
        self.edit(self.wait_active(), "pause")
        paused = self.finish()["paused"]
        self.refused(paused, "fallback", **target("codex"), take_over=True)
        self.edit(paused, "fallback", **target("codex"))
        self.assertIsNotNone(self.room()["paused"])
        self.assertFalse(self.cli.with_suffix(".turn-args").exists())
