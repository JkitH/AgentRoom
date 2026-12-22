"""Codex approvals through the same API, SSE and stdio paths used by the room."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
import sys
import time
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError
from urllib.request import urlopen

from test_project_locations import ProjectService, ROOT

sys.path.insert(0, str(ROOT / "server"))
from approvals import RunApprovals
from codex_stdio import approval, Channel, ProtocolError


class CodexApprovals(ProjectService):
    def setUp(self):
        super().setUp()
        self.pid = self.api("projects", {"host":"local", "path":str(self.project)})["project"]["id"]
        self.base = f"projects/{self.pid}/"

    def start(self, mode, allow_handoff=False):
        (self.project / "d2-mode").write_text(mode)
        self.api(self.base + "send", {"agent":"codex", "text":"check", "allow_handoff":allow_handoff})

    def pending(self, kind, *, exclude=None):
        for _ in range(120):
            room = self.api(self.base + "messages")
            for run in room["runs"]:
                for a in run["approvals"]:
                    if a["status"] == "pending" and a["operation_type"] == kind and a["approval_id"] != exclude:
                        return a
            self.assertTrue(room["runs"], room["messages"][-1])
            time.sleep(.025)
        self.fail("missing " + kind)

    def decide(self, a, decision):
        return self.api(self.base + f'runs/{a["run_id"]}/approvals/{a["approval_id"]}', {"decision":decision})

    def test_malformed_command_cannot_inherit_grant(self):
        self.start("malformed")
        self.decide(self.pending("bash"), "allow_run")
        msg = self.wait_done(self.pid)
        self.assertFalse((self.project / "unexpected-accept").exists())
        self.assertIn("格式錯誤", msg["error"])
        self.assertEqual(len(msg["approvals"]), 1)

    def test_patch_updates_replace_pending_preview_and_expire_old_id(self):
        self.start("patch_update")
        before = self.pending("file_change")
        (self.project / "release").touch()
        self.assertEqual(before["tool_input"]["changes"][0]["path"], "before")
        after = self.pending("file_change", exclude=before["approval_id"])
        self.assertEqual(after["native"], before["native"])
        self.assertEqual(after["tool_input"]["changes"][0]["diff"], "+after")
        with self.assertRaises(HTTPError) as err:
            self.decide(before, "allow_run")
        self.assertEqual(err.exception.code, 409)
        self.decide(after, "allow_once")
        msg = self.wait_done(self.pid)
        self.assertFalse(msg.get("error"))
        self.assertEqual([a["status"] for a in msg["approvals"]], ["cancelled", "allowed"])
        self.assertEqual(msg["approvals"][1]["tool_outcome"], "completed")
        self.assertTrue((self.project / "after").exists())

    def test_only_final_answer_invokes_nickname_handoff(self):
        self.api("settings", {"general": {"handoff_limit": 1}})
        for mode, agents in [("progress_mention", ["codex"]), ("progress_only", ["codex"]),
                             ("final_mention", ["codex", "claude"])]:
            with self.subTest(mode=mode):
                offset = len(self.api(self.base + "messages")["messages"])
                self.start(mode, allow_handoff=True)
                self.wait_done(self.pid)
                turns = self.api(self.base + "messages")["messages"][offset + 1:]
                self.assertEqual([m["agent"] for m in turns], agents)
                self.assertFalse(any(m.get("error") for m in turns))
                self.assertIn("@Claude", turns[0]["text"])
                if mode == "final_mention":
                    self.assertEqual(turns[0]["assignment"], "Please check the report.")
                else:
                    self.assertNotIn("assignment", turns[0])

    def test_shared_item_keeps_distinct_results(self):
        self.start("shared_result")
        first = self.pending("bash")
        self.decide(first, "deny")
        self.decide(self.pending("bash", exclude=first["approval_id"]), "allow_once")
        msg = self.wait_done(self.pid)
        self.assertFalse(msg.get("error"))
        self.assertEqual([(a["decision"], a.get("tool_outcome")) for a in msg["approvals"]],
                         [("deny", "declined"), ("allow_once", "completed")])

    def test_crashed_server_reaps_children_with_inherited_pipes(self):
        self.start("orphan")
        self.assertTrue(self.wait_done(self.pid, timeout=5)["error"])
        child = int((self.project / "child.pid").read_text())
        for _ in range(50):
            try:
                os.kill(child, 0)
            except ProcessLookupError:
                break
            time.sleep(.02)
        else:
            self.fail("Codex helper still alive after its parent crashed")
        self.start("chat")
        self.assertTrue(self.wait_done(self.pid)["text"])

    def test_concurrent_ids_per_request_choices_and_scopes(self):
        self.start("mixed")
        first = self.pending("bash")
        self.assertEqual(first["native"]["requestId"], 1)
        self.assertFalse((self.project / "first").exists())
        def decide():
            try:
                return self.decide(first, "allow_run")["ok"]
            except HTTPError as exc:
                self.assertEqual(exc.code, 409)
                return False
        with ThreadPoolExecutor(2) as pool:
            self.assertCountEqual([job.result() for job in [pool.submit(decide), pool.submit(decide)]], [True, False])
        net = self.pending("network")
        self.assertEqual(net["tool_input"]["networkApprovalContext"]["port"], 8080)
        self.assertNotIn("allow_run", net["supported_decisions"])
        with self.assertRaises(HTTPError) as err:
            self.decide(net, "allow_run")
        self.assertEqual(err.exception.code, 400)
        self.decide(net, "deny")
        perm = self.pending("permissions")
        self.assertEqual(perm["scope"], "turn")
        with self.assertRaises(HTTPError):
            self.decide(perm, "allow_once")
        with self.assertRaises(HTTPError):
            self.api(self.base + f'runs/{perm["run_id"]}/approvals/{perm["approval_id"]}',
                     {"decision": "allow_permissions", "permissions": {"network": {"enabled": True}}})
        self.decide(perm, "allow_permissions")
        approvals = self.wait_done(self.pid)["approvals"]
        self.assertEqual([a["status"] for a in approvals], ["allowed","cancelled","allowed","denied","allowed"])
        self.assertEqual([a["native"]["requestId"] for a in approvals], [1,"2",3,4,5])
        self.assertEqual(len({a["approval_id"] for a in approvals}), 5)
        self.assertTrue((self.project / "first").exists() and (self.project / "second").exists())
        self.assertFalse((self.project / "withdrawn").exists())

    def test_stop_and_reconnect(self):
        self.start("stop")
        a = self.pending("bash")
        with urlopen(self.url + "/api/" + self.base + "events?t=" + self.token, timeout=4) as stream:
            for line in stream:
                if line.startswith(b"data:"):
                    self.assertEqual(json.loads(line[5:])["runs"][0]["approvals"], [a])
                    break
        self.api(self.base+"stop", {"run_id":a["run_id"]})
        self.assertTrue(self.wait_done(self.pid)["stopped"])
        self.assertTrue((self.project / "interrupted").exists())
        self.assertFalse((self.project / "never").exists())
        with self.assertRaises(HTTPError):
            self.decide(a,"allow_run")
        self.start("chat")
        self.assertTrue(self.wait_done(self.pid)["text"])

    def test_protocol_failure_and_expiry(self):
        for mode in ("init_failure","wrong_turn","exit"):
            self.start(mode)
            if mode == "exit":
                a = self.pending("bash")
                (self.project / "release").touch()
            msg = self.wait_done(self.pid)
            self.assertTrue(msg["error"])
            if mode == "exit":
                self.assertEqual(msg["approvals"][0]["status"], "expired")
                with self.assertRaises(HTTPError):
                    self.decide(a, "allow_once")
            self.assertFalse((self.project / "never").exists())

    def test_early_request_item_withdrawal_and_unsupported_question(self):
        self.start("early")
        a = self.pending("bash")
        self.decide(a, "deny")
        msg = self.wait_done(self.pid)
        self.assertFalse(msg.get("error"))
        self.assertEqual([a["status"] for a in msg["approvals"]], ["denied", "cancelled"])
        self.assertTrue(any(t["detail"] == "item/tool/requestUserInput" and t["error"] for t in msg["tools"]))

    def test_concurrent_projects_have_independent_grants(self):
        other = self.project.parent / "other"
        other.mkdir()
        (other / "d2-mode").write_text("single")
        pid2 = self.api("projects", {"host":"local","path":str(other)})["project"]["id"]
        self.start("single")
        first = self.pending("bash")
        self.api(f"projects/{pid2}/send", {"agent":"codex","text":"check"})
        self.decide(first, "allow_run")
        self.assertTrue(self.wait_done(self.pid)["approvals"])
        self.assertTrue((self.project / "first").exists())
        self.base = f"projects/{pid2}/"
        second = self.pending("bash")
        self.assertNotEqual(second["run_id"], first["run_id"])
        with self.assertRaises(HTTPError):
            self.decide(first, "allow_once")
        self.decide(second, "deny")
        self.assertEqual(self.wait_done(pid2)["approvals"][0]["status"], "denied")
        self.assertFalse((other / "first").exists())

    def test_no_persistent_or_unseen_decisions(self):
        name = "item/commandExecution/requestApproval"
        p = {"cwd":"/workspace", "command":"demo"}
        for extra, expected in [
                ({"availableDecisions":["acceptForSession", "cancel"]}, ["deny"]),
                ({"kind":"humanCommand"}, ["deny","allow_once"]),
                ({"kind":"writeStdin"}, ["deny"]),
                ({"additionalPermissions":{"network":{"enabled":True}}}, ["deny","allow_once"])]:
            self.assertEqual(approval(name, dict(p, **extra), {})[2], expected)
        with self.assertRaises(ProtocolError):
            approval("item/permissions/requestApproval", {"cwd":"/work","permissions":{"futurePermission":True}}, {})
        with self.assertRaises(ProtocolError):
            approval("item/fileChange/requestApproval", {}, {})


class CodexTransport(unittest.TestCase):
    def setUp(self):
        self.box = RunApprovals("p", "r", "codex", "codex", "/work", ["allow_once", "deny", "allow_run"], lambda *_: None)
        self.channel = Channel(Mock(), self.box, Mock(), "demo", None, None, None)
        self.channel.outgoing.clear()
        self.channel.thread, self.channel.turn = "thread", "turn"

    def test_invalid_fields_do_not_fall_back_to_item(self):
        method = "item/commandExecution/requestApproval"
        item = {"type": "commandExecution", "command": "pwd", "cwd": "/workspace"}
        for key in ("command", "cwd"):
            for invalid in ([], {}, False, 0, "", "   "):
                with self.subTest(field=key, value=invalid), self.assertRaises(ProtocolError):
                    approval(method, {key: invalid}, item)
        fields = approval(method, {"command": None}, item)[1]
        self.assertEqual((fields["command"], fields["cwd"]), ("pwd", "/workspace"))
        for params in ({"approvalId": "child"}, {"availableDecisions": ["accept", False]},
                       {"availableDecisions": ["accept", {"acceptWithExecpolicyAmendment": {}}]}):
            with self.subTest(params=params), self.assertRaises(ProtocolError):
                approval(method, params, item)

    def test_parent_result_is_not_copied_to_ambiguous_callbacks(self):
        channel, box = self.channel, self.box
        for rid in (1, 2):
            params = {"threadId": "thread", "turnId": "turn", "itemId": "shared", "cwd": "/work",
                      "command": f"echo {rid}", "approvalId": str(rid)}
            channel.native_request(rid, "item/commandExecution/requestApproval", params)
            box.decide(channel.requests[rid].aid, "allow_once")
            channel.queue_decisions()
            with patch("codex_stdio.os.write", side_effect=lambda fd, data: len(data)):
                channel.write()
        channel.item({"type": "commandExecution", "id": "shared", "command": "parent", "status": "completed"}, True)
        self.assertEqual([r["status"] for r in box.snapshot()], ["allowed", "allowed"])
        self.assertTrue(all("tool_outcome" not in r for r in box.snapshot()))

    def test_revised_patch_with_queued_grant_needs_fresh_decision(self):
        channel, box = self.channel, self.box
        params = {"threadId": "thread", "turnId": "turn", "itemId": "patch"}
        change = {"path": "report", "diff": "+first", "kind": {"type": "add"}}
        channel.item({"type": "fileChange", "id": "patch", "changes": [change]}, False)
        channel.native_request(1, "item/fileChange/requestApproval", params)
        box.decide(box.snapshot()[0]["approval_id"], "allow_run")
        channel.queue_decisions()
        update = {"method": "item/fileChange/patchUpdated",
                  "params": dict(params, changes=[dict(change, diff="+second")])}
        channel.receive(update)
        channel.receive(update)
        channel.queue_decisions()
        self.assertFalse(channel.outgoing)
        self.assertFalse(box.allow_run)
        self.assertEqual([a["status"] for a in box.snapshot()], ["cancelled", "pending"])
        self.assertEqual(box.snapshot()[1]["tool_input"]["changes"][0]["diff"], "+second")

    def test_partial_reply_cannot_grant_future_operations(self):
        channel, box = self.channel, self.box
        method = "item/commandExecution/requestApproval"
        params = {"threadId":"thread","turnId":"turn","itemId":"item","command":"touch a","cwd":"/work"}
        channel.native_request(1, method, params)
        box.decide(channel.requests[1].aid, "allow_run")
        channel.queue_decisions()
        with patch("codex_stdio.os.write", return_value=1):
            channel.write()
        channel.native_request(2, method, dict(params, command="touch b"))
        self.assertFalse(box.allow_run)
        self.assertEqual([r["status"] for r in box.snapshot()], ["responding"] * 2)
        with self.assertRaises(ProtocolError):
            channel.withdraw(1)
        box.close()
        self.assertEqual([r["status"] for r in box.snapshot()], ["cancelled","expired"])
        self.assertFalse(box.allow_run)
