"""Live updates use disposable rooms and offline ACP / App Server peers."""
import json
import time
from urllib.error import HTTPError

from test_assign import step
from test_project_locations import ProjectService


class LiveTask(ProjectService):
    def setUp(self):
        super().setUp()
        self.pid = self.api("projects", {"host": "local", "path": str(self.project)})["project"]["id"]
        self.base = f"projects/{self.pid}/"
        self.api("agents/refresh?pid=" + self.pid, {})
        self.policy = self.room()["policy"]["revision"]

    def room(self):
        return self.api(self.base + "messages")

    def until(self, ready):
        for _ in range(200):
            room = self.room()
            if ready(room):
                return room
            time.sleep(.03)
        self.fail(str(room))

    def change(self, run, action, agent="gemini", text="revise", **extra):
        return self.api(self.base + "live", dict(run_id=run["run_id"], request_id=run["request_id"],
                        action=action, agent=agent, expected_recipient=agent, expected_policy_revision=self.policy,
                        expected_approval="readonly" if action == "assist" else "interactive", text=text, **extra))

    def start_steps(self):
        (self.project / "d4-mode").write_text("stop")
        self.api(self.base + "send", {"text": "original", "steps": [
            step("gemini", "implement"), step("claude", "review")]})
        return self.until(lambda r: r["running"] and r["running"]["approvals"])["running"]

    def test_add_read_only_codex_then_steer_and_run_queue_after_all_steps(self):
        lead = self.start_steps()
        self.change(lead, "assist", "codex", "ANALYSIS_TEST")
        writer, helper = self.until(lambda r: len(r["runs"]) == 2 and r["runs"][1]["text"])["runs"]
        self.assertEqual(writer["run_id"], lead["run_id"])
        self.assertTrue(helper["assisting"] and helper["readonly"])
        with self.assertRaises(HTTPError) as err:
            self.change(helper, "steer", "codex")
        self.assertEqual(err.exception.code, 409)
        self.change(lead, "queue", text="afterwards")
        (self.project / "release").touch()
        (self.project / "d4-mode").write_text("")
        self.change(lead, "steer")
        self.wait_done(self.pid, 15)
        msgs = self.room()["messages"]
        self.assertTrue((self.project / "cancel-received").exists())
        self.assertFalse([m for m in msgs if m.get("error")], msgs)
        self.assertEqual([m["step"]["index"] for m in msgs if m.get("step")], [0, 0, 1])
        self.assertGreaterEqual(sum(bool(m.get("assisting")) for m in msgs), 2)
        self.assertEqual((msgs[-2]["text"], msgs[-1]["agent"]), ("afterwards", "gemini"))
        prompts = [p["prompt"][0]["text"] for method, p in map(json.loads,
                   (self.project / "d4-calls").read_text().splitlines()) if method == "session/prompt"]
        self.assertIn("revise", prompts[1])
        self.assertIn("implement", prompts[1])

    def test_pause_recovers_queue_and_resumes_without_replaying_it(self):
        lead = self.start_steps()
        self.change(lead, "queue", text="save for later")
        self.change(lead, "pause")
        self.wait_done(self.pid, 10)
        room = self.room()
        self.assertEqual([m["unsent"]["text"] for m in room["messages"] if "unsent" in m], ["save for later"])
        self.change(room["paused"], "resume", "codex")
        self.wait_done(self.pid, 10)
        self.assertIsNone(self.room()["paused"])
        self.assertEqual([m["agent"] for m in self.room()["messages"][-2:]], ["codex", "claude"])
        with self.assertRaises(HTTPError) as err:
            self.change(lead, "resume")
        self.assertEqual(err.exception.code, 409)

    def test_only_explicit_takeover_replaces_the_writer(self):
        lead = self.start_steps()
        with self.assertRaises(HTTPError) as err:
            self.change(lead, "steer", "codex")
        self.assertEqual(err.exception.code, 409)
        self.change(lead, "takeover", "codex")
        self.wait_done(self.pid, 10)
        msgs = self.room()["messages"]
        self.assertTrue((self.project / "cancel-received").exists())
        self.assertTrue(msgs[1]["interrupted"])
        self.assertEqual([m["agent"] for m in msgs if m.get("step")], ["gemini", "codex", "claude"])
        self.assertEqual([m["step"]["index"] for m in msgs if m.get("step")], [0, 0, 1])
        self.assertFalse([m for m in msgs if m.get("error")], msgs)

    def test_codex_steers_in_place(self):
        (self.project / "d2-mode").write_text("steer")
        self.api(self.base + "send", {"agent": "codex", "text": "first"})
        lead = self.until(lambda r: r["running"] and r["running"]["text"])["running"]
        self.change(lead, "steer", "codex", "second")
        reply = self.wait_done(self.pid, 10)
        self.assertEqual(reply["run_id"], lead["run_id"])
        self.assertIn("second", reply["text"])
        self.assertEqual(len(self.room()["messages"]), 3)
