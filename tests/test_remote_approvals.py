"""The real restricted gate and installer, with a disposable home and SSH transport."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
import unittest
from unittest.mock import patch
import urllib.error

import test_project_locations as locations

sys.path.insert(0, str(locations.ROOT / "server"))
import ssh_approvals
import ssh_protocol


class ProtocolTests(unittest.TestCase):
    def setUp(self):
        reader, self.writer = os.pipe()
        self.addCleanup(os.close, reader)
        self.addCleanup(os.close, self.writer)
        self.link = ssh_protocol.Link(reader, self.writer, "run", "nonce")

    def test_split_frame_and_replayed_sequence(self):
        frame = b'[1,"run","nonce",1,"ping",{}]\n'
        os.write(self.writer, frame[:8])
        self.assertIsNone(self.link.poll())
        os.write(self.writer, frame[8:] + frame)
        self.assertEqual(self.link.poll(), ("ping", {}))
        with self.assertRaises(ssh_protocol.ProtocolError):
            self.link.poll()

    def test_bound_message_size_lease_and_version(self):
        with patch.object(ssh_protocol, "MAX_FRAME", 20), self.assertRaises(ssh_protocol.ProtocolError):
            os.write(self.writer, b"x" * 21)
            self.link.poll()
        self.link.last_in -= 100
        with self.assertRaises(TimeoutError):
            self.link.heartbeat()
        for version in (None, True, "1", 2):
            self.assertFalse(ssh_approvals.supported(dict(version=version, account="demo", binding="a" * 32)))

    def test_wrong_channel_and_duplicate_fields_fail_closed(self):
        for frame in (b'[1,"run","other",1,"ping",{}]\n', b'[1,"wrong","nonce",2,"ping",{}]\n',
                      b'[1,"run","nonce",3,"decision",{"key":"a","key":"b"}]\n'):
            os.write(self.writer, frame)
            with self.assertRaises(ssh_protocol.ProtocolError):
                self.link.poll()


class RemoteService(locations.ProjectService):
    install_test_gate = locations.Locations.install_test_gate

    def setUp(self):
        super().setUp()
        self.target = "test@mini.example"
        self.install_test_gate(self.api("host/setup/key", {})["public_key"])
        self.gate = self.mini.parent / ".agentroom-remote"
        self.peer = self.mini.parent / ".local/bin/claude"
        shutil.copyfile(Path(__file__).with_name("approval_cli.py"), self.peer)
        self.api("host/setup/connect", {"target": self.target})
        self.pid = self.api("projects", {"host": "host", "path": str(self.mini)})["project"]["id"]
        self.base = f"projects/{self.pid}/"
        self.info = self.refresh()
        self.assertEqual(self.info["mode"], "ssh_interactive", self.info)
        self.body = {"agent": "claude", "text": "test", "expected_approval": self.info["mode"],
                     "expected_recipient": "claude", "expected_remote_revision": self.info["remote_revision"]}

    def refresh(self):
        return self.api("agents/refresh?pid=" + self.pid, {})["agents"]["claude"]["approval"]

    def begin(self, mode):
        (self.mini / "scenario").write_text(mode)
        self.api(self.base + "send", self.body)

    def cards(self, count=1):
        for _ in range(200):
            room = self.api(self.base + "messages")
            cards = [a for r in room["runs"] for a in r["approvals"] if a["status"] == "pending"]
            if len(cards) == count:
                return cards
            if not room["runs"]:
                break
            time.sleep(.05)
        self.fail(str(room["messages"][-1])[:600] + (self.root / "service.log").read_text()[-600:])

    def route(self, card):
        return self.base + "runs/" + card["run_id"] + "/approvals/" + card["approval_id"]

    def decide(self, card, decision):
        return self.api(self.route(card), {"decision": decision})

    def refused(self, url, body, codes=(409,)):
        with self.assertRaises(urllib.error.HTTPError) as exc:
            self.api(url, body)
        self.assertIn(exc.exception.code, codes)
        return json.load(exc.exception)["error"]


class RemoteApprovals(RemoteService):
    def test_write_deny_and_approve_once(self):
        self.begin("sequential")
        first, = self.cards()
        self.assertEqual(first["remote_target"], self.target)
        self.assertEqual(first["remote_binding"], (self.gate / "approval-id").read_text().strip())
        self.assertEqual(first["cwd"], str(self.mini))
        self.assertTrue(first["remote_account"])
        self.assertFalse((self.mini / "file-1").exists())
        self.decide(first, "deny")
        second, = self.cards()
        self.assertNotEqual(first["approval_id"], second["approval_id"])
        self.decide(second, "allow_once")
        msg = self.wait_done(self.pid)
        self.assertFalse(msg.get("error"), msg)
        self.assertEqual([a["status"] for a in msg["approvals"]], ["denied", "allowed"])
        self.assertFalse((self.mini / "file-1").exists())
        self.assertEqual((self.mini / "file-2").read_text(), "fixture-only secret")
        self.assertNotIn("fixture-only secret", json.dumps(msg))

    def test_two_tabs_parallel_cards_and_invalid_decisions(self):
        self.begin("parallel")
        a, b = self.cards(2)
        local = self.api("projects", {"host": "local", "path": str(self.project)})["project"]["id"]
        other = self.mini.parent / "second" / "demo"
        other.mkdir(parents=True)
        remote = self.api("projects", {"host": "host", "path": str(other)})["project"]["id"]
        url = self.route(a)
        for key in (local, remote, a["run_id"], a["approval_id"]):
            bad = url.replace(self.pid, key) if key in (local, remote) else url.replace(key, "0" * len(key))
            self.refused(bad, {"decision": "allow_once"}, (404,))
        self.refused(url, {"decision": "always"}, (400,))
        self.refused(url, {"decision": "allow_once", "cwd": "/"}, (400,))
        self.decide(b, "deny")
        self.refused(self.route(b), {"decision": "allow_once"})

        def post(decision):
            try:
                self.decide(a, decision)
                return decision
            except urllib.error.HTTPError as e:
                self.assertIn(e.code, (404, 409))
                return None

        with ThreadPoolExecutor(2) as pool:
            accepted = list(filter(None, pool.map(post, ("deny", "allow_once"))))
        msg = self.wait_done(self.pid)
        self.assertFalse(msg.get("error"), msg)
        self.assertEqual(accepted, [msg["approvals"][0]["decision"]])
        self.assertEqual((self.mini / "file-1").exists(), accepted == ["allow_once"])
        for folder in (other, self.project, self.mini):
            self.assertFalse((folder / "file-2").exists())
            if folder != self.mini:
                self.assertFalse((folder / "file-1").exists())

    def test_run_grant_does_not_cover_mcp_unknown_or_next_turn(self):
        self.begin("mixed")
        first, = self.cards()
        self.decide(first, "allow_run")
        for op in ("mcp", "tool"):
            card, = self.cards()
            self.assertEqual(card["operation_type"], op)
            self.assertNotIn("allow_run", card["supported_decisions"])
            self.refused(self.route(card), {"decision": "allow_run"}, (400,))
            self.decide(card, "deny")
        completed = self.wait_done(self.pid)
        self.assertEqual([a["decision_source"] for a in completed["approvals"]], ["manual", "run", "manual", "manual"])
        self.assertTrue((self.mini / "file-2").exists())
        self.begin("one")
        another, = self.cards()
        self.assertNotEqual(first["run_id"], another["run_id"])
        self.decide(another, "deny")
        self.assertEqual(self.wait_done(self.pid)["approvals"][0]["status"], "denied")

    def test_stale_missing_or_unsupported_gate_never_falls_back(self):
        self.begin("one")
        card, = self.cards()
        self.decide(card, "deny")
        self.wait_done(self.pid)
        history = self.api(self.base + "messages")["messages"]
        self.refused(self.base + "send", {"agent": "claude", "text": "old client"})
        self.refused(self.base + "send", dict(self.body, expected_remote_revision="stale"))
        self.refused(self.base + "send", dict(self.body, expected_recipient="codex"))
        stamp = self.gate / "approval-id"
        stamp.unlink()
        stamp.write_text("1" * 32)
        self.assertIn("變更", self.refused(self.base + "send", self.body))
        self.assertNotEqual(self.refresh()["remote_revision"], self.info["remote_revision"])
        stamp.unlink()
        self.assertIn("重新配對", self.refused(self.base + "send", self.body))
        self.assertEqual(self.refresh()["mode"], "ssh_unavailable")
        self.assertEqual(self.api("host/browse")["path"], str(self.mini.parent))
        stamp.write_text("2" * 32)
        (self.gate / "interactive.py").unlink()
        self.assertEqual(self.refresh()["mode"], "ssh_unavailable")
        self.refused(self.base + "send", self.body)
        key = self.api("host/setup/key", {})["public_key"]
        subprocess.run([str(locations.ROOT / "remote/setup_host.sh"), key], check=True, capture_output=True,
                       env=dict(os.environ, HOME=str(self.mini.parent), LAPTOP_IP="100.64.0.2"))
        fresh = self.refresh()
        self.assertEqual(fresh["mode"], "ssh_interactive")
        self.assertNotEqual(fresh["remote_revision"], self.body["expected_remote_revision"])
        self.refused(self.base + "send", self.body)
        self.assertEqual(self.api(self.base + "messages")["messages"], history)
        self.assertFalse((self.mini / "file-1").exists())

    def test_withdraw_then_stop_and_reject_old_card(self):
        self.begin("withdraw")
        for _ in range(150):
            runs = self.api(self.base + "messages")["runs"]
            if runs and len(runs[0]["approvals"]) == 2:
                break
            time.sleep(.05)
        first, second = runs[0]["approvals"]
        self.assertEqual(first["status"], "cancelled")
        self.refused(self.route(first), {"decision": "allow_once"})
        self.api(self.base + "stop", {"run_id": second["run_id"]})
        msg = self.wait_done(self.pid)
        self.assertTrue(msg["stopped"])
        self.assertEqual(msg["approvals"][1]["status"], "cancelled")
        self.refused(self.route(second), {"decision": "allow_once"}, (404, 409))
        self.assertFalse(list(self.mini.glob("file-*")))

    def test_unconfirmed_partial_delivery_never_grants(self):
        self.begin("partial_reply")
        first, = self.cards()
        self.decide(first, "allow_run")
        for _ in range(240):
            run = self.api(self.base + "messages")["runs"][0]
            if len(run["approvals"]) == 2:
                break
            time.sleep(.05)
        self.assertEqual([a["status"] for a in run["approvals"]], ["responding", "responding"])
        (self.mini / "release").touch()
        msg = self.wait_done(self.pid)
        self.assertIn("結果未知", msg["error"])
        self.assertEqual([a["status"] for a in msg["approvals"]], ["unknown", "expired"])
        self.assertFalse(list(self.mini.glob("file-*")))

    def test_disconnect_after_delivery_does_not_replay(self):
        self.begin("wait_between")
        first, = self.cards()
        self.decide(first, "allow_once")
        for _ in range(100):
            if (self.mini / "file-1").exists():
                break
            time.sleep(.05)
        self.assertTrue((self.mini / "file-1").exists())
        (self.gate / "approval-id").unlink()
        (self.mini / "release").touch()
        msg = self.wait_done(self.pid)
        self.assertIn("結果未知", msg["error"])
        self.assertEqual([a["status"] for a in msg["approvals"]], ["allowed"])
        self.assertNotIn("tool_outcome", msg["approvals"][0])
        self.assertFalse((self.mini / "file-2").exists())
        self.assertEqual(len(self.api(self.base + "messages")["messages"]), 2)

    def test_changed_directory_and_protocol_error_fail_closed(self):
        self.begin("malformed")
        self.assertIn("核准通道", self.wait_done(self.pid)["error"])
        self.begin("one")
        card, = self.cards()
        old = self.mini.with_name("old")
        self.mini.rename(old)
        self.mini.mkdir()
        msg = self.wait_done(self.pid)
        self.assertEqual(msg["approvals"][0]["status"], "expired")
        self.refused(self.route(card), {"decision": "allow_once"}, (404, 409))
        self.assertFalse(list(old.glob("file-*")) or list(self.mini.glob("file-*")))

    def test_crash_recovery_cleans_up_without_persisting_inputs(self):
        cfg = self.data / "config.json"
        cfg.write_text(json.dumps(dict(json.loads(cfg.read_text()), debug_raw=True)))
        self.begin("one")
        a, = self.cards()
        home = self.data / "rooms" / self.pid
        receipt, = home.glob("approval-*.json")
        self.assertNotIn("fixture-only secret", receipt.read_text())
        self.assertFalse(list(home.glob("raw/*.log")))
        self.srv.kill()
        self.srv.wait()
        self.start_service()
        msg = self.wait_done(self.pid)
        self.assertEqual(msg["approvals"][0]["status"], "expired")
        self.assertFalse(receipt.exists())
        self.refused(self.route(a), {"decision": "allow_once"}, (404, 409))
        for _ in range(100):
            if not list((self.gate / "runs").glob("*.pid")):
                break
            time.sleep(.05)
        self.assertFalse(list((self.gate / "runs").glob("*.pid")))
        self.assertFalse((self.mini / "file-1").exists())
        self.assertNotIn("fixture-only secret", json.dumps(msg))

    def test_native_results_are_separate_from_delivery_and_text(self):
        self.begin("outcomes")
        a, = self.cards()
        self.decide(a, "allow_run")
        msg = self.wait_done(self.pid)
        self.assertFalse(msg.get("error"), msg)
        self.assertEqual([(a["status"], a["tool_outcome"]) for a in msg["approvals"]],
                         [("allowed", "completed"), ("allowed", "failed")])

    def test_first_output_timer_does_not_expire_a_pending_prompt_but_lease_does(self):
        # Shorten just the copy installed in the disposable host.
        module = self.gate / "ssh_protocol.py"
        module.chmod(0o600)
        module.write_text(module.read_text().replace("DECISION_SECONDS = 15 * 60", "DECISION_SECONDS = 3"))
        cfg = self.data / "config.json"
        cfg.write_text(json.dumps(dict(json.loads(cfg.read_text()), first_output_seconds=1)))
        self.begin("one")
        a, = self.cards()
        time.sleep(1.2)
        self.assertEqual(self.cards()[0]["approval_id"], a["approval_id"])
        msg = self.wait_done(self.pid, timeout=12)
        self.assertIn("核准等待逾時", msg["error"])
        self.assertEqual(msg["approvals"][0]["status"], "expired")
        self.assertFalse((self.mini / "file-1").exists())

    def test_policy_is_manual_and_incompatible_cli_blocks_new_message(self):
        local = self.api("projects", {"host": "local", "path": str(self.project)})["project"]["id"]
        route = f"projects/{local}/approval-policy"
        policy = self.api(route)
        self.api(route, dict(mode="auto", confirmed=True, expected_revision=policy["revision"]))
        remote = self.api(self.base + "approval-policy")
        self.assertFalse(remote["editable"])
        self.refused(self.base + "approval-policy", dict(mode="auto", expected_revision=remote["revision"],
                                                        confirmed=True), (403,))
        self.begin("one")
        a, = self.cards()
        self.decide(a, "deny")
        self.assertEqual(self.wait_done(self.pid)["approvals"][0]["decision_source"], "manual")
        self.peer.write_text('#!/bin/sh\necho \'{"loggedIn":true}\'\n')
        self.assertIn("重新配對", self.refused(self.base + "send", self.body))
        self.assertEqual(self.refresh()["mode"], "ssh_unavailable")
        self.assertEqual(len(self.api(self.base + "messages")["messages"]), 2)
        self.assertFalse((self.mini / "file-1").exists())
