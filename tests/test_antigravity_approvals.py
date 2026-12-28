"""Exercise real project turns against a disposable Antigravity ACP peer."""
import json
import time
import unittest
from urllib.error import HTTPError

from test_project_locations import ProjectService
import antigravity_acp


class EditPreview(unittest.TestCase):
    def test_invalid_or_ambiguous_batch_cannot_inherit_a_grant(self):
        pair = dict(Target="a", Replacement="b")
        for fields in (dict(Edits=[]), dict(Edits=None), dict(Edits=pair), dict(Edits=[pair, None]),
                       dict(Edits=[pair, dict(Target="missing")]), dict(Edits=[dict(pair, Replacement=False)]),
                       dict(Edits=[dict(pair, Path="/other")]), dict(Edits=[pair], **pair),
                       dict(Edits=[pair], Target="a"), dict(edits=[pair], **pair)):
            tool = dict(name="edit_file", kind="edit", rawInput=dict(Path="/sample.txt", **fields))
            with self.subTest(fields=fields), self.assertRaises(antigravity_acp.ProtocolError):
                antigravity_acp.approval(tool, True)


class AntigravityApprovals(ProjectService):
    def setUp(self):
        super().setUp()
        self.pid = self.api("projects", {"host": "local", "path": str(self.project)})["project"]["id"]
        self.base = f"projects/{self.pid}/"

    def start(self, mode):
        (self.project / "d4-mode").write_text(mode)
        self.api(self.base + "send", {"agent": "gemini", "text": "check " + mode})

    def pending(self, op):
        for _ in range(160):
            room = self.api(self.base + "messages")
            self.assertTrue(room["runs"], room["messages"][-1])
            for a in room["runs"][0]["approvals"]:
                if a["status"] == "pending" and a["operation_type"] == op:
                    return a
            time.sleep(.025)
        self.fail("missing " + op)

    def decide(self, card, choice):
        path = f'runs/{card["run_id"]}/approvals/{card["approval_id"]}'
        return self.api(self.base + path, {"decision": choice})

    def calls(self):
        return [json.loads(line) for line in (self.project / "d4-calls").read_text().splitlines()]

    def test_allow_once_deny_and_receipts(self):
        self.start("once")
        cmd = self.pending("bash")
        self.assertEqual(cmd["agent"], "gemini")
        self.assertEqual(cmd["native"]["requestId"], 0)
        self.assertIn("<img", cmd["tool_input"]["command"])
        self.assertEqual(cmd["tool_input"]["cwd"], str(self.project / "sub"))
        self.assertEqual(cmd, self.pending("bash"))
        self.decide(cmd, "allow_once")
        write = self.pending("write")
        self.assertEqual(write["tool_input"]["content"], "private patch")
        self.assertEqual(write["tool_input"]["diff"][0]["newText"], "private patch")
        with self.assertRaises(HTTPError) as err:
            self.decide(cmd, "deny")
        self.assertEqual(err.exception.code, 409)
        self.decide(write, "deny")
        msg = self.wait_done(self.pid)
        self.assertFalse(msg.get("error"))
        self.assertEqual(msg["text"], "All done")
        self.assertEqual(msg["model"], "test-high")
        self.assertEqual([a["tool_outcome"] for a in msg["approvals"]], ["completed", "declined"])
        self.assertEqual(msg["approvals"][-1]["target"], str(self.project / "demo.txt"))
        saved = (self.data / "rooms" / self.pid / "chat.jsonl").read_text()
        self.assertNotIn("private patch", saved)
        self.assertNotIn("onerror", saved)

    def test_run_grant_is_local_and_does_not_cover_other_tools_or_replay(self):
        self.start("grant")
        self.decide(self.pending("bash"), "allow_run")
        other = self.pending("tool")
        self.assertNotIn("allow_run", other["supported_decisions"])
        self.decide(other, "deny")
        msg = self.wait_done(self.pid)
        self.assertFalse(msg.get("error"))
        self.assertEqual(msg["agent"], "gemini")
        self.assertEqual([a["decision"] for a in msg["approvals"]], ["allow_run", "allow_run", "deny"])
        self.assertEqual(msg["approvals"][1]["tool_outcome"], "failed")
        self.start("deny")
        self.decide(self.pending("bash"), "deny")
        msg = self.wait_done(self.pid)
        self.assertEqual(msg["text"], "已拒絕操作。")
        self.assertEqual(msg["approvals"][0]["status"], "denied")
        self.assertIn("session/resume", dict(self.calls()))

    def test_load_and_missing_session_recovery(self):
        self.start("")
        self.wait_done(self.pid)
        for mode in ("load", "gone"):
            self.start(mode)
            self.assertEqual(self.wait_done(self.pid)["text"], "continued")
        names = [k for k, _ in self.calls()]
        self.assertEqual(names.count("session/load"), 2)
        self.assertEqual(names.count("session/new"), 2)
        self.assertEqual(names.count("session/prompt"), 3)
        self.assertIn("check load", self.calls()[-1][1]["prompt"][0]["text"])

    def test_cancellation_and_stale_decision(self):
        self.start("stop")
        card = self.pending("bash")
        self.api(self.base + "stop", {"run_id": card["run_id"]})
        msg = self.wait_done(self.pid)
        self.assertTrue(msg["stopped"])
        self.assertEqual(msg["approvals"][0]["status"], "cancelled")
        self.assertTrue((self.project / "cancel-received").exists())
        with self.assertRaises(HTTPError):
            self.decide(card, "allow_once")

    def test_persistent_only_options_cannot_grant(self):
        self.start("persistent")
        card = self.pending("bash")
        self.assertEqual(card["supported_decisions"], ["deny"])
        with self.assertRaises(HTTPError) as err:
            self.decide(card, "allow_run")
        self.assertEqual(err.exception.code, 400)
        self.decide(card, "deny")
        self.assertFalse(self.wait_done(self.pid).get("error"))
        self.assertEqual(json.loads((self.project / "d4-results").read_text()), {"outcome": "cancelled"})

    def test_foreign_and_withdrawn_requests(self):
        self.start("foreign")
        self.assertFalse(self.wait_done(self.pid)["approvals"])
        for mode in ("withdraw", "revised"):
            self.start(mode)
            msg = self.wait_done(self.pid)
            self.assertFalse(msg.get("error"))
            self.assertEqual(msg["approvals"][0]["status"], "cancelled")

    def test_multi_edit_has_one_decision_and_one_receipt(self):
        self.start("multi-edit")
        card = self.pending("edit")
        self.assertEqual(card["tool_input"]["edits"], [
            dict(old_string="demo", new_string="done"), dict(old_string="<remove>", new_string="")])
        self.decide(card, "allow_once")
        msg = self.wait_done(self.pid)
        self.assertFalse(msg.get("error"), msg)
        receipt, = msg["approvals"]
        self.assertEqual(receipt["target"], str(self.project / "sample.txt"))
        self.assertEqual(receipt["tool_outcome"], "completed")
        self.assertNotIn("<remove>", (self.data / "rooms" / self.pid / "chat.jsonl").read_text())

    def test_concurrent_permissions_resolve_in_reverse_order(self):
        self.start("concurrent")
        edit = self.pending("edit")
        self.assertEqual(edit["tool_input"]["old_string"], "demo")
        self.assertEqual(edit["tool_input"]["new_string"], "done")
        self.decide(self.pending("bash"), "allow_run")
        # Let the peer consume the second request's reply before deciding the
        # first. Decisions made in a single poll cycle can arrive in either order.
        for _ in range(120):
            if (self.project / "d4-results").exists():
                break
            time.sleep(.025)
        else:
            self.fail("The second request was blocked by the first")
        self.decide(self.pending("edit"), "deny")
        msg = self.wait_done(self.pid)
        self.assertFalse(msg.get("error"), msg)
        self.assertEqual([a["tool_outcome"] for a in msg["approvals"]], ["declined", "completed"])

    def test_handoff_has_its_own_approval(self):
        self.api("settings", {"general": {"handoff_limit": 1}})
        (self.project / "d4-mode").write_text("deny")
        self.api(self.base + "send", {"agent": "claude", "allow_handoff": True, "text": "RELAY_TEST"})
        card = self.pending("bash")
        self.assertEqual(card["agent"], "gemini")
        self.decide(card, "deny")
        msg = self.wait_done(self.pid)
        self.assertFalse(msg.get("error"), msg)
        self.assertEqual(msg["phase"], "nickname_work")
        self.assertEqual(msg["approvals"][0]["status"], "denied")

    def test_non_default_mode_while_setting_up_blocks_prompt(self):
        for mode in ("setup-mode", "setup-config"):
            with self.subTest(mode=mode):
                self.start(mode)
                msg = self.wait_done(self.pid, timeout=10)
                self.assertIn("已離開預設核准模式", msg.get("error", ""))
                methods = [method for method, _ in self.calls()]
                self.assertEqual(methods[-1], "session/set_mode")
                self.assertNotIn("session/prompt", methods)

    def test_bad_requests_and_mode_fail_closed(self):
        for mode in ("unsupported", "unsafe", "duplicate", "malformed"):
            with self.subTest(mode=mode):
                self.start(mode)
                if mode == "malformed":
                    self.decide(self.pending("bash"), "allow_run")
                msg = self.wait_done(self.pid)
                self.assertTrue(msg.get("error"), msg)
                if mode == "unsupported":
                    self.assertNotIn("session/prompt", dict(self.calls()))
                elif mode == "malformed":
                    self.assertIn("寫檔格式錯誤", msg["error"])
                    self.assertEqual(len(msg["approvals"]), 1)
