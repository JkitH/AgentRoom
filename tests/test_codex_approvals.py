"""Codex approvals through the same API, SSE and stdio paths used by the room."""
from concurrent.futures import ThreadPoolExecutor
import json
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

    def start(self, mode):
        (self.project / "d2-mode").write_text(mode)
        self.api(self.base + "send", {"agent":"codex", "text":"check"})

    def pending(self, kind):
        for _ in range(120):
            room = self.api(self.base + "messages")
            for run in room["runs"]:
                for a in run["approvals"]:
                    if a["status"] == "pending" and a["operation_type"] == kind:
                        return a
            self.assertTrue(room["runs"], room["messages"][-1])
            time.sleep(.025)
        self.fail("missing " + kind)

    def decide(self, a, decision):
        return self.api(self.base + f'runs/{a["run_id"]}/approvals/{a["approval_id"]}', {"decision":decision})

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
    def test_partial_reply_cannot_grant_future_operations(self):
        box = RunApprovals("p", "r", "codex", "codex", "/work", ["allow_once","deny","allow_run"], lambda *_: None)
        channel = Channel(Mock(), box, Mock(), "demo", None, None, None)
        channel.outgoing.clear()
        channel.thread, channel.turn = "thread", "turn"
        method = "item/commandExecution/requestApproval"
        params = {"threadId":"thread","turnId":"turn","itemId":"item","command":"touch a","cwd":"/work"}
        channel.native_request(1, method, params)
        aid, _, _, _ = channel.requests[1]
        box.decide(aid, "allow_run")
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
