"""Who waits for the person, and when the Mac app says it again."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))
import reminders
from test_live_plan import Room

MINUTE = 60_000


class Steps(unittest.TestCase):
    def test_once_then_after_fifteen_minutes_then_after_four_hours(self):
        for minutes, step in ((0, 0), (14.9, 0), (15, 1), (239, 1), (240, 2), (60 * 24 * 9, 2)):
            with self.subTest(minutes=minutes):
                self.assertEqual(reminders.step(1000, 1000 + int(minutes * MINUTE)), step)
        self.assertEqual(reminders.step(5000, 1000), 0)  # a clock that was set back


class Waiting(Room):
    def waiting(self):
        return self.api("activity")["waiting"]

    def test_a_card_is_listed_until_it_is_answered(self):
        self.assertEqual(self.waiting(), [])
        self.start()
        run = self.wait_active()
        card, = [a for a in run["approvals"] if a["status"] == "pending"]
        found, = self.waiting()
        self.assertEqual((found["id"], found["pid"], found["project"], found["agent"], found["step"], found["said"]),
                         (card["approval_id"], self.pid, "demo", "gemini", 0, False))
        self.assertEqual(found["asked"], card["created_at"])
        # A notification can show on a locked screen, so what it would run stays on the card.
        self.assertFalse({"tool_input", "description"} & found.keys())
        self.edit(run, "pause")
        self.finish()
        self.assertEqual(self.waiting(), [])
