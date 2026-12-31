"""Exercise D1 from HTTP to a bidirectional CLI, including multi-client races."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import select
import shutil
import sys
import tempfile
import time
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError
from urllib.request import urlopen

from test_project_locations import ProjectService, ROOT

sys.path.insert(0, str(ROOT / "server"))
from agent_capabilities import approval_capabilities
from approvals import DecisionError, RunApprovals
import claude_stdio


class InboxTests(unittest.TestCase):
    def test_final_protocol_error_between_poll_timeout_and_exit(self):
        # The peer flushes an initialization error and exits just as poll times
        # out. stdout and the hangup on stdin are then both ready.
        proc, poller = Mock(), Mock()
        proc.stdin.closed = False
        proc.stdout.fileno.return_value = 10
        proc.stderr.fileno.return_value = 11
        proc.stdin.fileno.return_value = 12
        proc.poll.return_value = 0
        channel = claude_stdio.Channel(proc, Mock(), "task")
        event = {"type": "control_response",
                 "response": {"subtype": "error", "request_id": channel.init_id}}
        poller.poll.side_effect = [[], [(12, select.POLLHUP), (10, select.POLLIN)]]
        with patch.object(select, "poll", return_value=poller), patch.object(os, "set_blocking"), \
                patch.object(os, "read", return_value=bytes(claude_stdio.frame(event))):
            with self.assertRaisesRegex(claude_stdio.ProtocolError, "核准協議初始化失敗"):
                claude_stdio.exchange(channel, Mock(), Mock(), 1, lambda: False, [], None)
        proc.stdin.write.assert_not_called()

    def test_second_adapter_and_limited_decisions(self):
        events = []
        box = RunApprovals("p", "r", "other", "instance", "/work", ["deny"], lambda *e: events.append(e))
        aid, result = box.request("sample", "tool", {"content": "private"}, "Demo")
        with self.assertRaises(DecisionError):
            box.decide(aid, "allow_run")
        box.decide(aid, "deny")
        self.assertEqual(result.result(timeout=.1), "deny")
        box.delivered(aid)
        self.assertEqual([e[0] for e in events], ["approval_requested", "approval_resolved"])
        record, = box.snapshot()
        self.assertEqual((record["status"], record["agent_instance"]), ("denied", "instance"))
        self.assertNotIn("private", str(record))

    def test_mode_matrix(self):
        for agent in ("codex", "hermes", "gemini", "custom", "claude"):
            for remote in (False, True):
                for parallel in (False, True):
                    capability = approval_capabilities(agent, remote=remote, parallel=parallel)
                    self.assertEqual(capability["enabled"], agent in ("claude", "codex", "gemini") and not (remote or parallel))
                    self.assertEqual(bool(capability["decisions"]), capability["enabled"])
                    self.assertEqual(capability["interactive"], capability["mode"] == "interactive")
                    if remote or parallel:
                        self.assertEqual(capability["mode"], "parallel" if parallel else "ssh")
                    self.assertFalse(capability["remote"])

    def test_launch_approval_keeps_restricted_adapters(self):
        for agent, args, mode in (
            ("claude", {"parallel": True, "writer": "worktree"}, "worktree"),
            ("codex", {"parallel": True, "writer": "direct"}, "direct"),
            ("hermes", {"handoff": True}, "legacy_handoff"),
        ):
            capability = approval_capabilities(agent, **args)
            self.assertEqual(capability["mode"], mode)
            self.assertFalse(capability["interactive"])
            self.assertIsNone(capability["protocol"])
            self.assertEqual(capability["decisions"], ("deny", "allow_run"))
            self.assertFalse(approval_capabilities(agent, remote=True, **args)["enabled"])
            self.assertFalse(approval_capabilities(agent, enabled=False, **args)["decisions"])
        native = approval_capabilities("hermes", hermes_gateway=True, handoff=True)
        self.assertTrue(native["interactive"])
        self.assertIn("allow_once", native["decisions"])

    def test_ssh_group_limits(self):
        opts = dict(remote=True, parallel=True, ssh_group=True)
        for agent in ("claude", "codex", "hermes", "gemini"):
            reader = approval_capabilities(agent, **opts)
            self.assertEqual(reader["group"], "analysis")
            self.assertFalse(reader["decisions"])
            writer = approval_capabilities(agent, writer="worktree", **opts)
            self.assertTrue(writer["remote"])
            self.assertFalse(writer["interactive"])
            self.assertEqual(writer["decisions"], ("deny", "allow_run"))
            direct = approval_capabilities(agent, writer="direct", **opts)
            self.assertEqual(direct["enabled"], agent in ("claude", "codex"))
        self.assertFalse(approval_capabilities("custom", writer="worktree", **opts)["enabled"])

    def test_withdrawn_grants_preserve_independent_requests(self):
        events = []
        box = RunApprovals("p", "r", "other", "instance", "/work", ["deny", "allow_run"],
                           lambda kind, record: events.append((kind, record["approval_id"])))
        first, second, independent = [box.request("demo", "tool", {}, "")[0] for _ in range(3)]
        box.decide(first, "allow_run")
        box.decide(second, "allow_run")
        withdrawn, _ = box.request("demo", "tool", {}, "")
        later, future = box.request("demo", "tool", {}, "")
        box.cancel(withdrawn)
        box.cancel(first)
        with self.assertRaises(DecisionError):
            box.decide(later, "allow_run")
        box.cancel(second)
        self.assertEqual(events[-1], ("approval_requested", later))
        self.assertFalse(future.done())
        self.assertEqual([a["approval_id"] for a in box.snapshot() if a["status"] == "pending"], [independent, later])
        box.decide(later, "allow_run")
        box.delivered(later)
        self.assertEqual([a["approval_id"] for a in box.snapshot() if a["status"] == "pending"], [independent])

    def test_later_grant_does_not_cover_earlier_deferred_request(self):
        box = RunApprovals("p", "r", "other", "instance", "/work", ["deny", "allow_run"], lambda *_: None)
        first, _ = box.request("one", "tool", {}, "")
        second, _ = box.request("two", "tool", {}, "")
        box.decide(first, "allow_run")
        between, waiting = box.request("between", "tool", {}, "")
        box.decide(second, "allow_run")
        _, eligible = box.request("after", "tool", {}, "")
        box.delivered(second)
        self.assertEqual(eligible.result(timeout=.1), "allow_run")
        box.cancel(first)
        self.assertFalse(waiting.done())
        self.assertEqual([a["approval_id"] for a in box.snapshot() if a["status"] == "pending"], [between])
        box.decide(between, "deny")
        box.delivered(between)
        self.assertEqual(waiting.result(), "deny")

    def test_sse_overflow_reconnects_only_the_slow_subscriber(self):
        # Import with disposable storage because the service loads its token at import.
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, AGENTROOM_DATA=folder):
            import agentroom
            pid = "slow-stream-test"
            run = {"approvals": []}
            handler = Mock()
            def send_backlog(data):
                if not data.startswith(b"data:"):
                    return
                self.assertEqual(json.loads(data[5:])["runs"][0]["approvals"], [])
                slow, = agentroom.SUBS[pid]
                for _ in range(slow.maxsize):
                    agentroom.publish(pid, {"type": "delta"})
                healthy = agentroom.subscribe(pid)
                self.addCleanup(agentroom.unsubscribe, pid, healthy)
                run["approvals"].append({"approval_id": "a", "status": "pending"})
                event = {"type": "approval_requested", "approval": run["approvals"][0]}
                agentroom.publish(pid, event)
                self.assertEqual(healthy.get_nowait(), event)
                self.assertFalse(healthy.overflowed.is_set())
            handler.wfile.write.side_effect = send_backlog
            with patch.object(agentroom, "live_state", return_value={"runs": [run]}):
                agentroom.Handler.sse(handler, pid)
                self.assertTrue(handler.close_connection)
                reconnected = Mock()
                def read_snapshot(data):
                    if data.startswith(b"data:"):
                        sync = json.loads(data[5:])
                        self.assertEqual(sync["type"], "sync")
                        self.assertEqual(sync["runs"][0]["approvals"], [{"approval_id": "a", "status": "pending"}])
                        raise BrokenPipeError
                reconnected.wfile.write.side_effect = read_snapshot
                agentroom.Handler.sse(reconnected, pid)
                self.assertEqual(reconnected.wfile.write.call_count, 2)


class ApprovalService(ProjectService):
    def setUp(self):
        super().setUp()
        binary = self.root / "approval-cli"
        shutil.copyfile(Path(__file__).with_name("approval_cli.py"), binary)
        binary.chmod(0o700)
        self.cfg["agents"]["claude"]["bin"] = str(binary)
        self.cfg["first_output_seconds"] = 2
        self.configure()
        self.pid = self.open(self.project)

    def open(self, folder):
        return self.api("projects", {"host": "local", "path": str(folder)})["project"]["id"]

    def start(self, scenario, folder=None, pid=None):
        ((folder or self.project) / "scenario").write_text(scenario)
        self.api(f"projects/{pid or self.pid}/send", {"agent": "claude", "text": "test"})

    def pending(self, count=1, pid=None, exclude=None):
        for _ in range(200):
            room = self.api(f"projects/{pid or self.pid}/messages")
            candidates = [a for r in room["runs"] for a in r["approvals"]
                          if a["status"] == "pending" and a["approval_id"] != exclude]
            if len(candidates) == count:
                return candidates
            self.assertTrue(room["runs"], room["messages"][-1])
            time.sleep(.025)
        self.fail("Missing permission request")

    def endpoint(self, a):
        return "projects/{project_id}/runs/{run_id}/approvals/{approval_id}".format(**a)

    def decide(self, a, choice):
        return self.api(self.endpoint(a), {"decision": choice})

    def test_simultaneous_race_then_deny(self):
        self.start("parallel")
        a, b = self.pending(2)
        self.assertNotEqual(a["approval_id"], b["approval_id"])
        for first in (a, b):
            self.assertFalse(Path(first["tool_input"]["file_path"]).exists())

        def click():
            try:
                return self.decide(a, "allow_once")["ok"]
            except HTTPError as e:
                self.assertEqual(e.code, 409)
                return False
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertCountEqual(pool.map(lambda _: click(), range(2)), [True, False])
        self.decide(b, "deny")
        records = self.wait_done(self.pid)["approvals"]
        self.assertEqual([r["status"] for r in records], ["allowed", "denied"])
        self.assertEqual((self.project / "file-1").read_text(), "fixture-only secret")
        self.assertFalse((self.project / "file-2").exists())
        self.assertNotIn("fixture-only secret", str(records))
        self.assertNotIn("fixture-only secret", (self.root / "service.log").read_text())

    def test_run_grant_isolated_across_projects_processes_and_restart(self):
        other = self.project.parent / "second"
        other.mkdir()
        pid2 = self.open(other)
        self.start("sequential")
        a, = self.pending()
        self.start("one", other, pid2)
        b, = self.pending(pid=pid2)
        self.decide(a, "allow_run")
        msg = self.wait_done(self.pid)
        self.assertEqual([r["decision"] for r in msg["approvals"]], ["allow_run"] * 2)
        self.assertEqual((self.project / "file-2").read_text(), "fixture-only secret")
        self.assertEqual(self.pending(pid=pid2), [b])
        self.decide(b, "deny")
        self.wait_done(pid2)
        for restart in (False, True):
            if restart:
                self.stop_service()
                self.start_service()
            self.start("one")
            c, = self.pending()
            self.assertNotEqual(c["run_id"], a["run_id"])
            self.decide(c, "deny")
            self.wait_done(self.pid)

    def test_auth_identity_payload_and_stop_after_reconnect(self):
        self.start("one")
        a, = self.pending()
        for change, status in (({"run_id":"incorrect"},404), ({"approval_id":"incorrect"},404),
                                ({"project_id":"missing"},404)):
            with self.assertRaises(HTTPError) as err:
                self.decide(dict(a, **change), "allow_once")
            self.assertEqual(err.exception.code, status)
        other = self.project.parent / "other"
        other.mkdir()
        with self.assertRaises(HTTPError) as err:
            self.decide(dict(a, project_id=self.open(other)), "allow_once")
        self.assertEqual(err.exception.code, 404)
        url = self.url + "/api/" + self.endpoint(a)
        with self.assertRaises(HTTPError) as err:
            urlopen(url, data=b'{"decision":"allow_once"}')
        self.assertEqual(err.exception.code, 401)
        for body in ({"decision":"always"}, {"decision":[]}, {"decision":"allow_once","tool_input":{}}, {}):
            with self.assertRaises(HTTPError) as err:
                self.api(self.endpoint(a), body)
            self.assertEqual(err.exception.code, 400)
        time.sleep(2.2)  # the active run has outlived the startup guard
        with urlopen(self.url + f"/api/projects/{self.pid}/events?t={self.token}", timeout=4) as events:
            events.readline()
            events.readline()
            sync = json.loads(events.readline()[5:])
            self.assertEqual(sync["type"], "sync")
            self.assertEqual(sync["runs"][0]["approvals"], [a])
            self.api(f"projects/{self.pid}/stop", {"run_id":a["run_id"]})
            while True:
                line = events.readline()
                if line.startswith(b"data:"):
                    event = json.loads(line[5:])
                    self.assertEqual(event["type"], "approval_cancelled")
                    break
        msg = self.wait_done(self.pid)
        self.assertTrue(msg["stopped"])
        self.assertEqual(msg["approvals"][0]["status"], "cancelled")
        with self.assertRaises(HTTPError):
            self.decide(a, "allow_once")
        self.assertFalse((self.project / "file-1").exists())

    def test_allow_once_then_new_request_and_native_withdrawal(self):
        self.start("sequential")
        a, = self.pending()
        self.decide(a, "allow_once")
        b, = self.pending(exclude=a["approval_id"])
        self.assertTrue((self.project / "file-1").exists())
        self.assertFalse((self.project / "file-2").exists())
        self.decide(b, "deny")
        self.wait_done(self.pid)
        self.start("withdraw")
        for _ in range(100):
            item, = self.pending()
            if item["tool_input"]["file_path"].endswith("file-2"):
                break
        self.decide(item, "deny")
        self.assertEqual([a["status"] for a in self.wait_done(self.pid)["approvals"]], ["cancelled", "denied"])

    def test_abrupt_exit_and_broken_channel_expire_requests(self):
        for scenario in ("exit", "channel"):
            with self.subTest(scenario=scenario):
                self.start(scenario)
                a, = self.pending()
                release = self.project / "release"
                release.touch()
                msg = self.wait_done(self.pid, timeout=5)
                self.assertIn("核准", msg["error"])
                self.assertEqual(msg["approvals"][0]["status"], "expired")
                with self.assertRaises(HTTPError):
                    self.decide(a, "allow_run")
                release.unlink()
                self.assertFalse((self.project / "file-1").exists())

    def request_during_partial_reply(self, scenario):
        self.start(scenario)
        a, = self.pending()
        self.decide(a, "allow_run")
        for _ in range(100):
            records = self.api(f"projects/{self.pid}/messages")["running"]["approvals"]
            if len(records) == 2:
                break
            time.sleep(.02)
        self.assertEqual([a["status"] for a in records], ["responding"] * 2)
        self.assertTrue(all("tool_input" not in a for a in records))
        self.assertFalse((self.project / "file-2").exists())
        (self.project / "release").touch()
        return self.wait_done(self.pid, timeout=5)

    def test_partial_decision_write_never_becomes_a_delivered_approval(self):
        msg = self.request_during_partial_reply("partial_reply")
        self.assertIn("核准", msg["error"])
        self.assertEqual([a["status"] for a in msg["approvals"]], ["expired"] * 2)
        self.assertFalse((self.project / "file-1").exists())
        self.assertFalse((self.project / "file-2").exists())

    def test_grant_covers_request_received_during_partial_reply(self):
        msg = self.request_during_partial_reply("slow_grant")
        self.assertEqual([a["decision"] for a in msg["approvals"]], ["allow_run"] * 2)
        self.assertEqual((self.project / "file-1").stat().st_size, 2 * 1024 * 1024)
        self.assertEqual((self.project / "file-2").read_text(), "fixture-only secret")

    def test_crash_receipt_expires_without_restoring_grant_or_inputs(self):
        self.start("one")
        a, = self.pending()
        receipts = list((self.data / "rooms" / self.pid).glob("approval-*.json"))
        self.assertEqual(len(receipts), 1)
        self.assertNotIn("fixture-only secret", receipts[0].read_text())
        owner, owner_url = self.srv, self.url
        try:
            self.start_service()  # same DATA, different port, first instance still live
            self.assertTrue(receipts[0].exists())
            self.assertFalse(any(m.get("run_id") == a["run_id"] for m in self.api(f"projects/{self.pid}/messages")["messages"]))
        finally:
            if self.srv is not owner:
                self.stop_service()
            self.srv, self.url = owner, owner_url
        self.srv.kill()
        self.srv.wait()
        self.start_service()
        msg = self.wait_done(self.pid)
        self.assertEqual(msg["run_id"], a["run_id"])
        self.assertEqual(msg["approvals"][0]["status"], "expired")
        self.assertTrue(msg["closed"])
        self.assertFalse(receipts[0].exists())
        with self.assertRaises(HTTPError):
            self.decide(a, "allow_run")
        # The task is offered again. It does not go on by itself, and the person can let it go.
        paused = self.api(f"projects/{self.pid}/messages")["paused"]
        self.assertEqual((paused["run_id"], paused["live"]["blocked"]), (a["run_id"], "closed"))
        self.api(f"projects/{self.pid}/live", dict(run_id=paused["run_id"], request_id=paused["request_id"], action="dismiss"))
        self.start("one")
        fresh, = self.pending()
        self.decide(fresh, "deny")
        self.wait_done(self.pid)
        self.assertFalse((self.project / "file-1").exists())

    def test_legacy_reused_pid_and_malformed_receipt_do_not_block_recovery(self):
        self.stop_service()
        room = self.data / "rooms" / self.pid
        room.mkdir(exist_ok=True, parents=True)
        (room / "approval-broken.json").write_text("[]")
        receipt = room / "approval-old.json"
        receipt.write_text(json.dumps({"owner": os.getpid(), "run_id": "old", "agent": "claude",
                                       "request_id": "m1", "approvals": [{"status": "pending"}]}))
        self.start_service()
        msg = self.wait_done(self.pid)
        self.assertEqual(msg["run_id"], "old")
        self.assertEqual(msg["approvals"], [{"status": "expired"}])
        self.assertNotIn("owner", msg)
        self.assertFalse(receipt.exists())

    def test_initialization_and_malformed_request_fail_closed(self):
        for scenario in ("init_failure", "malformed"):
            self.start(scenario)
            msg = self.wait_done(self.pid, timeout=5)
            self.assertIn("協議", msg["error"])
            self.assertEqual(msg["approvals"], [])
            self.assertFalse((self.project / "file-1").exists())
