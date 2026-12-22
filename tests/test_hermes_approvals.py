"""Local gateway approval requests through AgentRoom HTTP and stdio."""
import shutil
import sys
import time
import unittest
from urllib.error import HTTPError
from unittest.mock import patch

from test_project_locations import ProjectService, ROOT

sys.path.insert(0, str(ROOT / "server"))
from agent_capabilities import approval_capabilities
from hermes_instances import gateway_request
from hermes_stdio import choices, ProtocolError


def setup_hermes(case):
    for name in ("native-peer", "docker-peer"):
        binary = case.root / name
        shutil.copyfile(ROOT / "tests" / "hermes_peer.py", binary)
        binary.chmod(0o700)
    case.cfg["agents"]["hermes"].update(
        docker_bin=str(case.root / "docker-peer"),
        native_gateway={"python": str(case.root / "native-peer")},
        instances=[{"id": "box", "container": "test-box", "name": "測試容器"}],
        nicknames={"instance:box": "小紫"})
    case.configure()
    pid = case.api("projects", {"host": "local", "path": str(case.project)})["project"]["id"]
    items = case.api("agents/refresh?pid=" + pid, {})["hermes_instances"]
    case.assertTrue(next(row for row in items if row["id"] == "box")["approval"]["enabled"])
    return pid


class HermesApprovals(ProjectService):
    def setUp(self):
        super().setUp()
        self.pid = setup_hermes(self)
        self.base = f"projects/{self.pid}/"

    def start(self, mode, instance="", allow_handoff=False):
        (self.project / "d3-mode").write_text(mode)
        self.api(self.base + "send", {"agent": "hermes", "instance": instance, "text": "check", "allow_handoff":allow_handoff})

    def pending(self, index=0):
        for _ in range(200):
            room = self.api(self.base + "messages")
            self.assertTrue(room["running"], room["messages"][-1])
            approvals = room["running"]["approvals"]
            if len(approvals) > index and approvals[index]["status"] == "pending":
                return approvals[index]
            time.sleep(.025)
        self.fail("No pending request")

    def decide(self, a, choice):
        self.api(self.base + f'runs/{a["run_id"]}/approvals/{a["approval_id"]}', {"decision": choice})

    def finish(self, statuses):
        msg = self.wait_done(self.pid, 10)
        self.assertFalse(msg.get("error"), msg)
        self.assertEqual([a["status"] for a in msg["approvals"]], statuses)
        self.assertNotIn("繁體檔名", str(msg))
        self.assertNotIn("Check <file>", str(msg))
        return msg

    def test_run_grant_excludes_smart_denial_and_resumed_session(self):
        self.start("scope")
        first = self.pending()
        self.assertEqual(first["agent_instance"], "hermes")
        self.assertEqual(first["instance_kind"], "原生")
        self.decide(first, "allow_run")
        last = self.pending(2)
        self.assertNotIn("allow_run", last["supported_decisions"])
        with self.assertRaises(HTTPError) as exc:
            self.decide(last, "allow_run")
        self.assertEqual(exc.exception.code, 400)
        self.decide(last, "deny")
        self.finish(["allowed", "allowed", "denied"])
        self.assertTrue((self.project / "allowed-b").exists())
        self.assertFalse((self.project / "allowed-c").exists())
        self.start("again")
        self.decide(self.pending(), "deny")
        self.assertEqual(self.finish(["denied"])["text"], "session.resume")

    def test_docker_path_identity_and_isolation(self):
        self.start("one", "box")
        a = self.pending()
        self.assertEqual((a["instance_kind"], a["instance_name"], a["agent_instance"]), ("Docker", "小紫", "hermes:box"))
        self.assertEqual(a["tool_input"]["cwd"], "/workspace")
        self.assertEqual(a["cwd"], str(self.project))
        self.assertEqual(self.pending()["approval_id"], a["approval_id"])
        self.decide(a, "allow_run")
        self.finish(["allowed"])
        self.start("one")
        b = self.pending()
        with self.assertRaises(HTTPError):
            self.decide(dict(a, run_id=b["run_id"]), "allow_once")
        self.decide(b, "deny")
        self.finish(["denied"])

    def test_identical_operations_can_be_decided_in_reverse(self):
        self.start("overlap")
        second = self.pending(1)
        first = self.pending()
        self.decide(second, "allow_once")
        # Keep the first prompt unanswered until the peer actually received
        # the second decision, even when both clicks fit in one poll interval.
        for _ in range(100):
            if (self.project / "allowed-b").exists():
                break
            time.sleep(.025)
        self.assertTrue((self.project / "allowed-b").exists())
        self.assertEqual(self.pending()["approval_id"], first["approval_id"])
        self.decide(first, "deny")
        self.finish(["denied", "allowed"])
        self.assertFalse((self.project / "allowed-a").exists())

    def test_expiry_or_zero_resolved_never_grants_next_request(self):
        for mode in ("expired", "stale"):
            with self.subTest(mode=mode):
                self.start(mode)
                if mode == "stale":
                    self.decide(self.pending(), "allow_run")
                self.decide(self.pending(1), "deny")
                self.finish(["cancelled", "denied"])

    def test_unacknowledged_or_unsupported_requests(self):
        for mode in ("noack", "invalid-ack", "premature"):
            with self.subTest(mode=mode):
                self.start(mode)
                if mode != "premature":
                    self.decide(self.pending(), "allow_once")
                msg = self.wait_done(self.pid, 10)
                self.assertTrue(msg["error"])
                self.assertEqual(msg["approvals"][0]["status"], "expired")
        for mode in ("unsupported", "secret", "malformed"):
            with self.subTest(mode=mode):
                self.start(mode)
                msg = self.wait_done(self.pid, 10)
                self.assertTrue(msg["error"])
                self.assertFalse(msg["approvals"])

    def test_reassigned_nickname_rejects_stale_recipient_even_with_same_mode(self):
        self.api("agents/hermes/nickname", {"key": "instance:box", "nickname": ""})
        self.api("agents/hermes/nickname", {"key": "native", "nickname": "小紫"})
        with self.assertRaises(HTTPError) as rejected:
            self.api(self.base + "send", {"agent": "hermes", "instance": "box", "mention": "小紫",
                                          "expected_recipient": "instance:box",
                                          "expected_approval": "interactive", "text": "check"})
        self.assertEqual(rejected.exception.code, 409)
        self.assertEqual(self.api(self.base + "messages")["messages"], [])

    def test_nickname_handoff_and_return_require_fresh_decisions(self):
        self.start("handoff", allow_handoff=True)
        runs = set()
        for hop, expected in enumerate(("hermes", "hermes:box", "hermes")):
            a = self.pending()
            self.assertNotIn(a["run_id"], runs)
            self.assertEqual(a["agent_instance"], expected)
            if hop:
                self.assertEqual(a["hops"], hop)
                self.assertEqual(a["handoff_from"], previous["instance_name"])
                self.assertEqual(a["request_id"], previous["request_id"])
                self.assertEqual(a["phase"], "nickname_work" if hop == 1 else "nickname_review")
                with self.assertRaises(HTTPError):
                    self.decide(previous, "allow_run")
            previous = a
            runs.add(a["run_id"])
            self.decide(a, "allow_run")
        self.assertEqual(self.finish(["allowed"])["phase"], "nickname_review")

    def test_ack_after_message_complete(self):
        self.start("ackrace")
        self.decide(self.pending(), "allow_once")
        self.finish(["allowed"])

    def test_native_and_named_gateway_advertise_chat_approvals(self):
        catalog = self.api("agents?pid=" + self.pid)
        native = catalog["agents"]["hermes"]["local"]["approval"]
        box = next(i for i in catalog["hermes_instances"] if i["id"] == "box")
        self.assertEqual(native["mode"], "interactive")
        self.assertEqual(native["protocol"], "Hermes TUI gateway")
        self.assertEqual(box["approval"], native)
        self.start("one")
        card = self.pending()
        self.assertEqual(self.api(self.base + "messages")["running"]["approval"], native)
        self.decide(card, "deny")
        self.finish(["denied"])

    def test_stop_with_pending_request(self):
        self.start("one")
        a = self.pending()
        self.api(self.base + "stop", {})
        self.assertTrue(self.finish(["cancelled"])["stopped"])
        with self.assertRaises(HTTPError):
            self.decide(a, "allow_once")
        self.assertFalse((self.project / "allowed-a").exists())


class ScopeTests(unittest.TestCase):
    def test_capabilities_and_input(self):
        for remote, parallel in ((True, False), (False, True), (False, False)):
            enabled = approval_capabilities("hermes", remote=remote, parallel=parallel, hermes_gateway=True)["enabled"]
            self.assertEqual(enabled, not (remote or parallel))
        self.assertFalse(approval_capabilities("hermes")["enabled"])
        self.assertEqual(choices({"command": "x"}), ("allow_once", "deny"))
        self.assertEqual(choices({"command": "x", "choices": ["deny"]}), ("deny",))
        with self.assertRaises(ProtocolError):
            choices({"command": "x", "choices": ["unknown", "deny"]})

    def test_transient_volume_preserves_cleanup_and_local_scope(self):
        item = {"volume": "test-data", "image": "hermes:test"}
        with patch("hermes_instances.shutil.which", return_value="docker"), patch(
                "hermes_instances.docker_output", side_effect=["test-data", ""]):
            req = gateway_request(item, "test", None, "/tmp/demo", {}, interactive=True)
        self.assertIn("agentroom.approval.respond", req["argv"][-1])
        self.assertTrue(req["cleanup"][-1].startswith("agentroom-turn-"))
        self.assertIn(req["cleanup"][-1], req["argv"])
