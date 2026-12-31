"""Finding a conversation that was put away, taking it back up, and what a folder remembers."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock
import urllib.error

from test_project_locations import ROOT

sys.path.insert(0, str(ROOT / "server"))
with tempfile.TemporaryDirectory() as home, mock.patch.dict("os.environ", {"AGENTROOM_DATA": home}):
    import agentroom  # the service loads its token at import
import folder_notes
import past_chats
from test_live_plan import Room


def said(role, text, ts, **more):
    return {"id": f"m{ts}", "role": role, "text": text, "ts": ts, **({"agent": "claude"} if role == "agent" else {}), **more}


class Kept(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.room = Path(folder.name)

    def talk(self, *messages, state=None):
        (self.room / "chat.jsonl").write_text("".join(json.dumps(m, ensure_ascii=False) + "\n" for m in messages), "utf-8")
        (self.room / "state.json").write_text(json.dumps(state or {}))

    def test_list_search_and_take_back(self):
        self.assertEqual(past_chats.listing(self.room), [])
        self.assertIsNone(past_chats.put_away(self.room))
        self.talk(said("user", "幫我改\n首頁的標題", 1), said("agent", "標題改成 Hello World 了", 2, instance="i1", instance_name="小幫手"), state={"sessions": {"claude": "a"}})
        with mock.patch.object(past_chats.time, "strftime", return_value="20260101-000000"):
            first = past_chats.put_away(self.room)
            self.talk(said("user", "付款壞掉了", 3), said("agent", "修好 [付款] 了", 4), state={"sessions": {"claude": "b"}})
            (self.room / "meetings.json").write_text("{}")
            second = past_chats.put_away(self.room)
        self.assertEqual((first, second), ("20260101-000000", "20260101-000000-1"))  # the same second never overwrites
        self.assertFalse(any((self.room / n).exists() for n in past_chats.PARTS))
        newest, oldest = past_chats.listing(self.room)
        self.assertEqual((newest["id"], newest["first"], newest["ts"]), (second, "付款壞掉了", 4))
        self.assertEqual((oldest["first"], oldest["count"], oldest["who"]),
                         ("幫我改 首頁的標題", 1, [{"agent": "claude", "instance": "i1", "instance_name": "小幫手"}]))
        found, = past_chats.listing(self.room, "hello 標題")
        self.assertEqual((found["id"], found["match"]["text"], found["match"]["mine"]), (first, "標題改成 Hello World 了", False))
        self.assertEqual(past_chats.listing(self.room, "hello 付款"), [])  # not in the same conversation
        self.assertEqual([c["id"] for c in past_chats.listing(self.room, "[付款]")], [second])

        self.talk(said("user", "現在這段", 5))
        self.assertTrue(past_chats.take_back(self.room, second))
        self.assertEqual([m["ts"] for m in past_chats.load(self.room / "chat.jsonl")], [3, 4])
        self.assertEqual(json.loads((self.room / "state.json").read_text())["sessions"], {"claude": "b"})
        self.assertTrue((self.room / "meetings.json").exists())
        self.assertEqual([c["first"] for c in past_chats.listing(self.room)], ["現在這段", "幫我改 首頁的標題"])

    def test_names_that_lead_elsewhere(self):
        self.talk(said("user", "secret", 1))
        for name in ("..", "../..", ".", "", "20260101-000000/../..", "x", None, 5):
            with self.subTest(name):
                self.assertIsNone(past_chats.folder_of(self.room, name))
                self.assertFalse(past_chats.take_back(self.room, name))
        self.assertTrue((self.room / "chat.jsonl").exists())

    def test_a_damaged_file_does_not_hide_the_others(self):
        for name, text in (("20260101-000000", b"\xff\xfe\n"), ("20260102-000000", b'not json\n{"role":"user","text":"ok","ts":9}\n[]\n'), ("20260103-000000", b"")):
            (self.room / "archive" / name).mkdir(parents=True)
            (self.room / "archive" / name / "chat.jsonl").write_bytes(text)
        (self.room / "archive" / "20260104-000000").mkdir()
        self.assertEqual([c["first"] for c in past_chats.listing(self.room)], ["ok"])
        self.assertEqual([c["first"] for c in past_chats.listing(self.room, "OK")], ["ok"])

    def test_a_piece_around_the_word(self):
        found = past_chats.match([said("agent", "前" * 100 + "找我" + "後" * 100, 1)], ["找我"])["text"]
        self.assertTrue(found.startswith("…前") and found.endswith("後…") and "找我" in found and len(found) < 120)


class Remembered(unittest.TestCase):
    def test_what_may_be_kept(self):
        self.assertEqual(folder_notes.checked([" 用  繁體\u202e中文 ", "", "用 繁體 中文", "別動 old"]), ["用 繁體 中文", "別動 old"])
        self.assertEqual(folder_notes.checked(["密碼欄位要有提示", "測試用的 token 不要顯示在畫面"]), ["密碼欄位要有提示", "測試用的 token 不要顯示在畫面"])
        for bad in ("x", [1], ["a" * 201], [str(n) for n in range(21)], ["密碼是 hunter2222"], ["API key: abcdef123"], ["用 sk-" + "a1" * 15]):
            with self.subTest(bad), self.assertRaises(ValueError):
                folder_notes.checked(bad)

    def prompt(self, notes, st, **more):
        cfg = {"context_chars": 9000, "per_message_chars": 900}
        return agentroom.build_prompt({"path": "/p", "id": "p"}, "claude", [said("user", "做吧", 1)], st, "做吧", cfg, notes=notes, **more)

    def test_told_once_and_again_after_a_change(self):
        notes = ["用繁體中文"]
        self.assertIn("【使用者要你記住的事】\n- 用繁體中文", self.prompt(notes, {"seen": {}}, fresh=True))
        for more in ({"analysis": True}, {"analysis": True, "worktree": True}):
            self.assertIn("- 用繁體中文", self.prompt(notes, {"seen": {}}, fresh=True, **more))
        knows = {"seen": {"claude": 1}, "notes": {"claude": folder_notes.mark(notes)}}
        self.assertNotIn("記住的事", self.prompt(notes, knows, fresh=False))
        self.assertIn("剛改過，以這份為準）】\n- 別動 old", self.prompt(["別動 old"], knows, fresh=False))
        self.assertIn("之前那些不用再照做", self.prompt([], knows, fresh=False))
        self.assertIn("- 用繁體中文", self.prompt(notes, {"seen": {"claude": 1}}, fresh=False))  # a session from before there were any
        for fresh in (True, False):
            self.assertNotIn("記住的事", self.prompt([], {"seen": {"claude": 1}}, fresh=fresh))


class PastRoom(Room):
    def refused(self, path, body=None):
        with self.assertRaises(urllib.error.HTTPError) as stop:
            self.api(self.base + path, body)
        with stop.exception:
            return stop.exception.code, json.load(stop.exception)

    def test_through_the_app(self):
        kept = self.api(self.base + "notes")
        self.assertEqual(kept, {"notes": [], "revision": ""})
        kept = self.api(self.base + "notes", {"notes": ["用繁體中文"], "revision": ""})
        self.assertEqual(self.refused("notes", {"notes": [], "revision": ""})[0], 409)
        self.assertEqual(self.refused("notes", {"notes": ["密碼：abcdef99"], "revision": kept["revision"]})[0], 400)
        self.assertEqual(self.refused("notes", {"notes": []})[0], 400)
        self.assertEqual(self.api(self.base + "notes"), kept)
        self.assertFalse(list(self.project.glob("**/notes.json")))  # never inside the person's folder

        self.assertFalse(self.api(self.base + "messages")["past"])
        self.start()
        run = self.wait_active()
        self.assertEqual(self.refused("past/20260101-000000", {})[0], 404)
        self.assertIn("- 用繁體中文", self.acp_prompt())
        self.edit(run, "pause")
        self.finish()
        self.edit(self.room()["paused"], "dismiss")
        before = self.api(self.base + "messages")["messages"]
        self.api(self.base + "reset", {})
        self.assertTrue(self.api(self.base + "messages")["past"])
        chat, = self.api(self.base + "past")["chats"]
        self.assertEqual(self.api(self.base + "past/" + chat["id"])["messages"], before)
        self.assertEqual(self.api(self.base + "past?q=nothing-like-this")["chats"], [])
        self.start()
        run = self.wait_active()
        self.assertEqual(self.refused("past/" + chat["id"], {})[0], 409)  # someone is working
        self.edit(run, "pause")
        self.finish()
        self.assertEqual(self.refused("past/" + chat["id"], {})[0], 409)  # a task rests halfway
        self.edit(self.room()["paused"], "dismiss")
        self.api(self.base + "past/" + chat["id"], {})
        self.assertEqual(self.api(self.base + "messages")["messages"], before)
        self.assertEqual(len(self.api(self.base + "past")["chats"]), 1)
        self.assertEqual(self.api(self.base + "notes"), kept)


if __name__ == "__main__":
    unittest.main()
