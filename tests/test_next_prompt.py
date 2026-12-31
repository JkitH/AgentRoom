"""What the person may say next, and what they already said that nobody read."""
import json
import time

from test_live_plan import Room, target


class Typing(Room):
    def until(self, ready, seconds=12):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            room = self.room()
            if ready(room):
                return room
            time.sleep(.05)
        self.fail(json.dumps(room, ensure_ascii=False)[-3000:])


class NextPrompt(Typing):
    def ask_codex(self, guess="Now add a test for it."):
        (self.project / "d2-guess").write_text(guess)
        self.start(agent="codex", mode="")

    def test_codex_guesses_after_its_reply(self):
        self.ask_codex("  Now add\n a test for it. ")
        room = self.until(lambda r: r["next_prompt"])
        self.assertEqual(room["next_prompt"], {"after": room["messages"][-1]["id"], "text": "Now add a test for it."})
        self.assertEqual(len(room["messages"]), 2)  # It never enters the conversation.
        # The next message replaces it.
        (self.project / "d2-guess").unlink()
        self.start(agent="codex", mode="")
        self.assertIsNone(self.finish()["next_prompt"])

    def test_claude_guesses_after_its_reply_without_holding_it_up(self):
        self.cli.write_text(self.cli.read_text().replace(
            '    print(json.dumps({"type":"result","result":reply,"text":reply,"session_id":"test-session"}), flush=True)\n',
            '    print(json.dumps({"type":"result","result":reply,"text":reply,"session_id":"test-session"}), flush=True)\n'
            '    if "--permission-prompt-tool" in sys.argv:\n'
            '        Path(__file__).with_suffix(".asked").write_text(json.dumps(init["request"]))\n'
            '    if init["request"].get("promptSuggestions") and "SLOW" in prompt:\n'
            '        sys.exit(1 if sys.stdin.readline() else 0)\n'
            '    if init["request"].get("promptSuggestions"):\n'
            '        time.sleep(1)\n'
            '        emit({"type":"prompt_suggestion","suggestion":"Commit it"})\n'
            '        assert not sys.stdin.readline()\n'))
        self.start(agent="claude", mode="")
        room = self.finish()
        self.assertFalse(room["messages"][-1].get("error"), room["messages"][-1])
        self.assertIsNone(room["next_prompt"])  # The reply was there first.
        self.assertEqual(self.until(lambda r: r["next_prompt"])["next_prompt"]["text"], "Commit it")
        # Sending while it still thinks does not wait for the guess.
        self.api(self.base + "send", dict(agent="claude", text="SLOW", expected_policy_revision=self.policy))
        self.finish()
        began = time.monotonic()
        self.api(self.base + "send", dict(agent="claude", text="next", expected_policy_revision=self.policy))
        self.finish()
        self.assertLess(time.monotonic() - began, 3)
        # Turned off, it is not even asked.
        self.api("settings", {"general": {"suggest_next": False}})
        self.start(agent="claude", mode="")
        self.finish()
        self.assertEqual(json.loads(self.cli.with_suffix(".asked").read_text()), {"subtype": "initialize"})

    def test_nothing_useful_shows_nothing(self):
        for guess in ("", "   ", "long " * 60):
            with self.subTest(guess=guess[:10]):
                self.ask_codex(guess)
                self.finish()
                time.sleep(.5)
                self.assertIsNone(self.room()["next_prompt"])

    def test_plans_and_a_switched_off_setting_ask_nothing(self):
        from test_assign import step
        (self.project / "d2-guess").write_text("anything")
        self.start(step("codex", "work"), step("claude", "check"), mode="")
        self.finish()
        self.api("settings", {"general": {"suggest_next": False}})
        self.start(agent="codex", mode="")
        self.finish()
        time.sleep(.5)
        self.assertIsNone(self.room()["next_prompt"])

    def test_clearing_the_chat_clears_the_guess(self):
        self.ask_codex()
        self.until(lambda r: r["next_prompt"])
        self.api(self.base + "reset", {})
        self.assertIsNone(self.room()["next_prompt"])


class Unread(Typing):
    def add(self, mode, text="also the footer"):
        (self.project / "d2-mode").write_text(mode)
        self.start(agent="codex", mode="")
        run = self.until(lambda r: r["running"] and r["running"]["text"])["running"]
        self.edit(run, "steer", **target("codex"), text=text)
        return run

    def test_what_codex_read_is_not_said_twice(self):
        run = self.add("steer-read")
        room = self.finish()
        self.assertEqual([m.get("run_id") for m in room["messages"] if m["role"] == "agent"], [run["run_id"]])
        self.start(agent="codex", mode="")
        self.finish()
        self.assertNotIn("also the footer", self.codex_prompt())

    def test_a_message_it_never_read_follows_at_once(self):
        run = self.add("steer-missed")
        room = self.until(lambda r: not r["running"] and len([m for m in r["messages"] if m["role"] == "agent"]) == 2)
        first, second = [m for m in room["messages"] if m["role"] == "agent"]
        self.assertEqual(first["run_id"], run["run_id"])
        self.assertFalse(first.get("interrupted"))
        self.assertFalse(second.get("error"), second)
        self.assertIn("also the footer", self.codex_prompt())
        self.assertEqual([m["text"] for m in room["messages"] if m["role"] == "user"], ["original request", "also the footer"])

    def test_after_stop_it_waits_for_the_next_message(self):
        run = self.add("steer-stopped")
        self.until(lambda r: r["running"] and "finished" in r["running"]["text"])
        self.api(self.base + "stop", {"run_id": run["run_id"]})
        room = self.finish()
        self.assertEqual(room["messages"][-1]["unread"], 1)
        self.assertEqual(len([m for m in room["messages"] if m["role"] == "agent"]), 1)  # Stop means stop.
        for expected in (self.assertIn, self.assertNotIn):
            self.start(agent="codex", mode="")
            self.finish()
            expected("also the footer", self.codex_prompt())

    def test_a_pause_keeps_it_for_the_same_task(self):
        run = self.add("steer-stopped")
        run = self.until(lambda r: r["running"] and "finished" in r["running"]["text"])["running"]
        self.edit(run, "pause")
        paused = self.finish()["paused"]
        self.assertEqual([(n["text"], n["pending"]) for n in paused["live"]["notes"]], [("also the footer", True)])
        self.edit(paused, "resume", **target("codex"))
        self.finish()
        self.assertIn("also the footer", self.codex_prompt())
