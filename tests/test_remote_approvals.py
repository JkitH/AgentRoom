"""The real restricted gate and installer, with a disposable home and SSH transport."""
from concurrent.futures import ThreadPoolExecutor
import base64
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
from approvals import RunApprovals


class ProtocolTests(unittest.TestCase):
    def setUp(self):
        reader, self.writer = os.pipe()
        self.addCleanup(os.close, reader)
        self.addCleanup(os.close, self.writer)
        self.link = ssh_protocol.Link(reader, self.writer, "run", "nonce")

    def test_split_frame_and_replayed_sequence(self):
        frame = (json.dumps([ssh_protocol.VERSION, "run", "nonce", 1, "ping", {}]) + "\n").encode()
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
        for version in (None, True, "2", 1, 3):
            self.assertFalse(ssh_approvals.supported(dict(version=version, account="demo", binding="a" * 32)))

    def test_wrong_channel_and_duplicate_fields_fail_closed(self):
        for frame in (b'[%d,"run","other",1,"ping",{}]\n', b'[%d,"wrong","nonce",1,"ping",{}]\n',
                      b'[%d,"run","nonce",1,"decision",{"key":"a","key":"b"}]\n'):
            os.write(self.writer, frame % ssh_protocol.VERSION)
            with self.assertRaises(ssh_protocol.ProtocolError):
                self.link.poll()

    def test_acp_rejects_changed_session_duplicate_tools_and_wider_grants(self):
        inbox = RunApprovals("project", "run", "gemini", "gemini", "/workspace",
                             ("deny", "allow_once", "allow_run"), lambda *_: None)
        ids = dict(sessionId="s", toolCallId="tool1", requestId=1)
        tool = dict(name="run_command", kind="execute", rawInput=dict(CommandLine="pwd"))
        frame = dict(key="k", tool=tool, native=ids, in_project=True, allow_once=True)
        req, seen = {"session": "s", "cwd": "/workspace"}, {}
        ssh_approvals.acp_request(inbox, frame, req, seen)
        for change in (dict(native=dict(ids, requestId=2)), dict(native=dict(ids, toolCallId="new")),
                       dict(native=dict(ids, requestId=2, toolCallId="new", sessionId="another")),
                       dict(decisions=["allow_run"]), dict(allow_once=1), dict(tool=dict(tool, status="completed"))):
            bad = dict(frame, native=dict(ids, requestId=2, toolCallId="new"))
            bad.update(change)
            with self.assertRaises(ssh_protocol.ProtocolError):
                ssh_approvals.acp_request(inbox, bad, req, seen.copy())
        self.assertEqual(len(inbox.records), 1)
        for path, inside in [("/elsewhere/file", True), ("/workspace/../other", True),
                             ("/workspace/symlink", False)]:
            write = dict(name="write_file", kind="edit", rawInput=dict(Path=path, Content="demo"))
            aid, _ = ssh_approvals.acp_request(inbox, dict(frame, tool=write, in_project=inside), req, {})
            self.assertNotIn("allow_run", inbox.records[aid]["supported_decisions"])

    def test_codex_rejects_mismatched_and_broadened_native_offers(self):
        inbox = RunApprovals("project", "run", "codex", "codex", "/workspace",
                             ("deny", "allow_once", "allow_run", "allow_permissions"), lambda *_: None)
        ids = dict(threadId="thread", turnId="turn", itemId="id", requestId=1)
        frame = dict(key="k", name="item/commandExecution/requestApproval", operation="network",
                     args={"networkApprovalContext": {"host": "localhost", "protocol": "http"}},
                     scope="destination", decisions=["deny", "allow_once"], native=ids, description="", revised=False)
        req = {"session": "thread", "cwd": "/workspace"}
        requests = {}
        ssh_approvals.codex_request(inbox, frame, req, requests, set())
        for change in (dict(native=ids), dict(native=dict(ids, threadId="other", requestId=2)),
                       dict(native=dict(ids, turnId="stale", requestId=2)), dict(scope="turn"),
                       dict(decisions=["deny", "allow_once", "allow_run"]), dict(operation="bash")):
            bad = dict(frame, native=dict(ids, requestId=2))
            bad.update(change)
            with self.assertRaises(ssh_protocol.ProtocolError):
                ssh_approvals.codex_request(inbox, bad, req, requests.copy(), set())
        self.assertEqual(len(inbox.records), 1)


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


class Reconnect(RemoteService):
    """The link breaks. Repair what is safe, and otherwise name the next step in plain words."""

    def setUp(self):
        super().setUp()
        self.tries = self.root / "tries"
        self.tries.touch()

    def break_link(self, code, stderr="", times=99, *, after_start=False, verbs=("run-interactive", "run-group", "group-probe")):
        relay = self.root / "relay"
        if not relay.exists():
            shutil.copy2(self.ssh, relay)
        self.ssh.write_text(f"""#!{sys.executable}
import os, sys, time
verb = sys.argv[-1].split(" ")[0]
if verb in {verbs!r}:
    with open({str(self.tries)!r}, "a+") as f:
        f.write(verb + "\\n")
        f.seek(0)
        count = sum(line.split()[0].startswith("run-") for line in f)
    if count <= {times}:
        if {after_start} and verb.startswith("run-"):
            import subprocess
            gate = subprocess.Popen([{str(relay)!r}, *sys.argv[1:]], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
            sys.stdout.buffer.write(gate.stdout.readline())
            sys.stdout.flush()
            sys.stdin.buffer.readline()
            gate.kill()
        sys.stderr.write({stderr!r} + "\\n")
        sys.exit({code})
os.execv({str(relay)!r}, [{str(relay)!r}, *sys.argv[1:]])
""")

    def runs(self):
        return self.tries.read_text().split().count("run-interactive")

    def reply(self):
        message = self.wait_done(self.pid, timeout=30)
        for word in ("門衛", "協議", "通道", "SSH", "重新配對"):
            self.assertNotIn(word, message.get("error", ""))
        return message

    def test_a_dropped_link_reconnects_without_asking(self):
        self.break_link(255, "Connection reset by peer", times=1)
        self.begin("one")
        self.decide(self.cards()[0], "allow_once")
        message = self.reply()
        self.assertNotIn("error", message)
        self.assertEqual(self.runs(), 2)
        self.assertTrue((self.mini / "file-1").exists())
        self.assertEqual(len(self.api(self.base + "messages")["messages"]), 2)

    def test_a_link_that_stays_down_says_why_and_what_to_press(self):
        for code, stderr, words, help_ in (
                (255, "ssh: connect to host mini port 22: Operation timed out", "開著並連上網路", "retry"),
                (255, "user@mini: Permission denied (publickey).", "重新登入", "pair"),
                (255, "Host key verification failed.", "和上次不一樣", "pair"),
                (1, "Traceback: broken install", "正在自動處理", "retry"),
                (1, "Traceback: broken install", "重新登入", "pair")):  # Repairing happens once.
            with self.subTest(stderr=stderr, help=help_):
                self.tries.write_text("")
                self.break_link(code, stderr)
                self.begin("one")
                message = self.reply()
                self.assertIn(words, message["error"])
                self.assertIn("還沒送出", message["error"])
                self.assertEqual(message["help"], help_)
                self.assertEqual(self.runs(), 3)
        self.assertFalse((self.mini / "file-1").exists())
        self.assertIn("broken install", (self.root / "service.log").read_text())

    def test_a_link_lost_after_sending_is_never_retried(self):
        self.break_link(255, "Broken pipe", after_start=True)
        self.begin("one")
        message = self.reply()
        self.assertIn("已經送出", message["error"])
        self.assertIn("結果未知", message["error"])
        self.assertEqual(message["help"], "retry")
        self.assertEqual(self.runs(), 1)

    def test_a_group_reconnects_before_anything_is_sent(self):
        self.break_link(255, "Connection reset by peer", times=2, verbs=("run-group",))
        catalog = self.api("agents/refresh?pid=" + self.pid, {})
        (self.mini / "analysis-input.txt").write_text("read me")
        (self.mini / "release").touch()
        self.api(self.base + "send", {"agents": ["gemini", "hermes"], "text": "ANALYSIS_TEST READCHECK",
                                      "expected_remote_revision": catalog["group_revision"]})
        self.wait_done(self.pid)
        replies = self.api(self.base + "messages")["messages"][-2:]
        self.assertFalse([m["error"] for m in replies if m.get("error")])
        self.assertEqual(self.tries.read_text().split().count("run-group"), 4)


class RemoteHermes(RemoteService):
    def setUp(self):
        super().setUp()
        self.home_dir = self.mini.parent / ".hermes"
        self.mode = self.mini / "d3-mode"
        self.send = self.destination()

    def destination(self, profile="", refresh=False):
        catalog = self.api("agents/refresh?pid=" + self.pid, {}) if refresh else self.api("agents?pid=" + self.pid)
        item = catalog["agents"]["hermes"]
        info = next(p["approval"] for p in item["profiles"] if p["id"] == profile) if profile else item["approval"]
        self.assertEqual(info["mode"], "ssh_interactive", info)
        self.assertEqual(info["protocol"], "Hermes TUI gateway")
        return dict(self.body, agent="hermes", expected_recipient=info["route"]["key"],
                    expected_remote_revision=info["remote_revision"])

    def start_hermes(self, mode):
        self.mode.write_text(mode)
        self.api(self.base + "send", self.send)

    def test_refused_folder_is_named_and_the_owner_can_allow_it(self):
        home = self.mini.parent
        hidden = home / ".example/project"
        hidden.mkdir(parents=True)
        allowed = self.gate / "allowed-folders"
        allowed.write_text("~/.example/project\n")
        self.mode = hidden / self.mode.name
        self.pid = self.api("projects", {"host": "host", "path": str(hidden)})["project"]["id"]
        self.base = f"projects/{self.pid}/"
        self.send = self.destination()
        self.start_hermes("one")
        self.decide(self.cards()[0], "deny")
        self.wait_done(self.pid)
        # An update keeps the owner's choice.
        subprocess.run([str(locations.ROOT / "remote/setup_host.sh"), (self.home / ".ssh/agentroom_host.pub").read_text().strip()],
                       env=dict(os.environ, HOME=str(home), LAPTOP_IP="100.64.0.2"), check=True, capture_output=True)
        self.assertEqual(allowed.read_text(), "~/.example/project\n")
        self.send = self.destination(refresh=True)
        allowed.unlink()
        self.start_hermes("one")
        message = self.wait_done(self.pid)
        self.assertIn("不開放這個資料夾", message["error"])
        self.assertNotIn("協議不相容", message["error"])
        self.assertIn(repr(str(hidden)), (self.gate / "gate.log").read_text())

    def test_hermes_that_cannot_be_limited_is_only_offered_per_item_approval(self):
        catalog = self.api("agents/refresh?pid=" + self.pid, {})
        self.assertIn("hermes", catalog["operations"]["analysis"])
        body = {"agents": ["claude", "hermes"], "text": "ANALYSIS_TEST",
                "expected_remote_revision": catalog["group_revision"]}
        # Hermes changed after the last status check. The gate itself must refuse.
        (self.mini.parent / "hermes-isolation").write_text("3")
        self.api(self.base + "send", body)
        self.wait_done(self.pid)
        reply = next(m for m in self.api(self.base + "messages")["messages"] if m.get("agent") == "hermes")
        self.assertTrue(reply.get("error"), reply)
        catalog = self.api("agents/refresh?pid=" + self.pid, {})
        for operation, agents in catalog["operations"].items():
            self.assertNotIn("hermes", agents, operation)
        error = self.refused(self.base + "send", dict(body, expected_remote_revision=catalog["group_revision"]))
        self.assertIn("請更新 Hermes", error)
        self.assertEqual(catalog["blocked"]["analysis"]["hermes"], error)
        self.send = self.destination()
        self.start_hermes("one")
        self.decide(self.cards()[0], "deny")
        self.wait_done(self.pid)

    def test_run_grant_respects_gateway_choices_and_resume(self):
        self.start_hermes("scope")
        card, = self.cards()
        self.assertEqual(card["remote_target"], self.target)
        self.assertEqual(card["remote_binding"], self.info["capability"]["binding"])
        self.assertEqual(card["instance_kind"], "SSH")
        self.assertEqual(card["profile"], "default")
        self.assertEqual(card["tool_input"]["cwd"], str(self.mini))
        self.decide(card, "allow_run")
        restricted, = self.cards()
        self.assertNotIn("allow_run", restricted["supported_decisions"])
        self.refused(self.route(restricted), {"decision": "allow_run"}, (400,))
        self.decide(restricted, "deny")
        msg = self.wait_done(self.pid)
        self.assertNotIn("error", msg)
        self.assertEqual([a["decision"] for a in msg["approvals"]], ["allow_run", "allow_run", "deny"])
        self.assertNotIn("onerror", json.dumps(msg))
        self.assertTrue((self.mini / "allowed-b").exists())
        self.assertFalse((self.mini / "allowed-c").exists())
        self.start_hermes("again")
        self.decide(self.cards()[0], "deny")
        self.assertEqual(self.wait_done(self.pid)["text"], "session.resume")
        self.start_hermes("missing")
        self.decide(self.cards()[0], "deny")
        self.assertEqual(self.wait_done(self.pid)["text"], "session.create")

    def test_reverse_order_expiry_and_stop(self):
        self.start_hermes("overlap")
        first, second = self.cards(2)
        self.decide(second, "allow_once")
        # Check actual delivery before sending a second decision in another poll cycle.
        for _ in range(100):
            if (self.mini / "allowed-b").exists():
                break
            time.sleep(.05)
        self.assertTrue((self.mini / "allowed-b").exists())
        self.assertEqual(self.cards()[0]["approval_id"], first["approval_id"])
        self.decide(first, "deny")
        self.assertEqual([a["status"] for a in self.wait_done(self.pid)["approvals"]], ["denied", "allowed"])
        self.assertFalse((self.mini / "allowed-a").exists())
        self.assertTrue((self.mini / "allowed-b").exists())
        self.start_hermes("expired")
        for _ in range(120):
            record = self.api(self.base + "messages")["runs"][0]["approvals"]
            if len(record) == 2:
                break
            time.sleep(.05)
        old, new = record
        self.assertEqual(old["status"], "cancelled")
        self.refused(self.route(old), {"decision": "allow_once"}, (404, 409))
        self.api(self.base + "stop", {"run_id": new["run_id"]})
        self.assertTrue(self.wait_done(self.pid)["stopped"])
        self.refused(self.route(new), {"decision": "allow_once"}, (404, 409))

    def test_ack_and_incompatible_gateway_fail_closed(self):
        for mode in ("secret", "unsupported", "invalid-ack", "noack"):
            with self.subTest(mode=mode):
                self.start_hermes(mode)
                if "ack" in mode:
                    self.decide(self.cards()[0], "allow_once")
                msg = self.wait_done(self.pid)
                self.assertIn("error", msg)
                self.assertNotIn("allowed", [a["status"] for a in msg["approvals"]])
                self.assertFalse((self.mini / "allowed-a").exists())
        self.refused(self.base + "send", {"agent": "hermes", "text": "legacy client"})
        (self.gate / "hermes_approval_scope.py").unlink()
        self.assertIn("連不上", self.refused(self.base + "send", self.send))
        status = self.api("agents?pid=" + self.pid)["agents"]
        self.assertEqual(status["hermes"]["approval"]["mode"], "ssh_unavailable")
        self.assertEqual(status["claude"]["approval"]["mode"], "ssh_interactive")
        for verb in ("chat", "run"):
            req = dict(agent="hermes", cwd=str(self.mini), session="", run_id="f" * 16, model="", profile="")
            arg = base64.urlsafe_b64encode(json.dumps(req).encode()).decode()
            result = subprocess.run([str(self.ssh), verb + " " + arg], input=b"test", capture_output=True, timeout=10)
            self.assertNotEqual(result.returncode, 0)

    def test_profile_and_alias_bound_to_draft_and_live_card(self):
        profile = self.home_dir / "profiles/editor"
        profile.mkdir(parents=True)
        config = profile / "config.yaml"
        config.write_text("model: example\n")
        edit = self.destination("editor", refresh=True)
        self.api("agents/hermes/nickname", {"key":edit["expected_recipient"], "nickname":"小編"})
        self.mode.write_text("one")
        mention = dict(agent="claude", text="@小編：test")
        self.refused(self.base + "send", dict(edit, **mention))
        draft = dict(self.destination("editor"), **mention)
        self.api(self.base + "send", draft)
        card, = self.cards()
        self.assertEqual((card["profile"], card["instance_name"]), ("editor", "小編"))
        self.decide(card, "deny")
        self.assertEqual(self.wait_done(self.pid)["text"], "session.create")
        self.start_hermes("one")
        self.decide(self.cards()[0], "deny")
        self.assertEqual(self.wait_done(self.pid)["text"], "session.create")
        self.api(self.base + "send", draft)
        card, = self.cards()
        config.write_text("model: another\n")
        self.assertIn("error", self.wait_done(self.pid, timeout=12))
        self.refused(self.route(card), {"decision":"allow_once"}, (404, 409))
        (self.home_dir / "active_profile").write_text("editor")
        self.refused(self.base + "send", self.send)
        self.assertFalse((self.mini / "allowed-a").exists())

    def test_legacy_mapped_and_scratch_are_distinct(self):
        self.pid = "cefa00112233"
        self.base = f"projects/{self.pid}/"
        project = dict(id=self.pid, name="legacy", path=str(self.project))
        (self.data / "projects.json").write_text(json.dumps([project]))
        synced = self.mini.parent / "Documents/GitHub/demo"
        synced.mkdir(parents=True)
        self.mode = synced / "d3-mode"
        self.api("settings", {"general":{"path_map": [[str(self.project), str(synced)]]}})
        policy = self.api(self.base + "approval-policy")
        row = next(a for a in policy["agents"] if a["id"] == "hermes")
        self.assertEqual((row["mode"], row["operations"]), ("ssh_interactive", ["hermes"]))
        policy = self.api(self.base + "approval-policy",
                          dict(mode="auto", expected_revision=policy["revision"], confirmed=True))
        (self.project / "d3-mode").write_text("one")
        self.send = dict(self.destination(), expected_policy_revision=policy["revision"])
        self.start_hermes("one")
        card, = self.cards()
        self.assertFalse(card["scratch"])
        self.assertEqual((card["local_project"], card["cwd"]), (str(self.project), str(synced)))
        self.decide(card, "deny")
        self.assertEqual(self.wait_done(self.pid)["text"], "session.create")
        self.api("settings", {"general":{"path_map":[]}})
        self.refused(self.base + "send", self.send)
        policy = self.api(self.base + "approval-policy")
        self.send = dict(self.destination(), expected_policy_revision=policy["revision"])
        scratch = self.gate / "scratch" / self.pid
        scratch.mkdir(parents=True)
        self.mode = scratch / "d3-mode"
        self.start_hermes("one")
        card, = self.cards()
        self.assertTrue(card["scratch"])
        self.assertEqual(card["cwd"], str(scratch))
        self.decide(card, "allow_once")
        self.assertEqual(self.wait_done(self.pid)["text"], "session.create")
        self.assertTrue((scratch / "allowed-a").exists())
        self.assertFalse((self.project / "allowed-a").exists())

    def test_mixed_folder_keeps_remote_hermes_policy_separate(self):
        self.pid = self.api("projects", {"path": str(self.project), "host": "local"})["project"]["id"]
        self.base = f"projects/{self.pid}/"
        self.api(self.base + "hermes-host", dict(previous="", target=self.target))
        scratch = self.gate / "scratch" / self.pid
        scratch.mkdir(parents=True)
        self.mode = scratch / "d3-mode"
        self.send = self.destination(refresh=True)
        route = self.base + "approval-policy"
        policy = self.api(route)
        self.assertEqual((policy["mode"], policy["ssh"]["mode"]), ("manual", "manual"))
        remote = self.api(route, dict(mode="allow", remote=True, confirmed=True, expected_revision=policy["revision"]))
        self.assertEqual((remote["mode"], remote["ssh"]["mode"]), ("manual", "allow"))
        local = self.api(route, dict(mode="auto", remote=False, confirmed=True, expected_revision=remote["revision"]))
        self.assertEqual((local["mode"], local["ssh"]["mode"]), ("auto", "allow"))
        self.send.update(expected_policy_revision=local["revision"])
        self.start_hermes("one")
        receipt, = self.wait_done(self.pid)["approvals"]
        self.assertEqual(receipt["policy_mode"], "allow")
        self.assertTrue((scratch / "allowed-a").exists())
        self.assertFalse((self.project / "allowed-a").exists())

    def test_local_folder_can_pin_ssh_hermes_without_moving_other_agents(self):
        switch = dict(previous="", target=self.target)
        self.refused(self.base + "hermes-host", switch, (400,))
        self.pid = self.api("projects", {"path": str(self.project), "host": "local"})["project"]["id"]
        self.base = f"projects/{self.pid}/"
        self.refused(self.base + "hermes-host", dict(switch, target="other@example"))
        native = dict(agent="hermes", text="where", expected_recipient="native")
        self.api(self.base + "send", native)
        self.assertEqual(self.wait_done(self.pid)["text"], str(self.project))
        catalog = self.api(self.base + "hermes-host", switch)
        self.assertEqual(catalog["hermes_ssh_target"], self.target)
        self.assertNotIn("hermes", catalog["operations"]["analysis"])
        self.assertIn("claude", catalog["operations"]["analysis"])
        self.assertEqual(catalog["agents"]["claude"]["approval"]["mode"], "interactive")
        self.refused(self.base + "send", native)
        self.assertFalse(self.api(self.base + "messages")["hermes_files"])
        policy = self.api(self.base + "approval-policy")
        self.assertTrue(policy["local"])
        row = next(a for a in policy["agents"] if a["id"] == "hermes")
        self.assertEqual((row["mode"], row["operations"]), ("ssh_interactive", ["hermes"]))
        scratch = self.gate / "scratch" / self.pid
        scratch.mkdir(parents=True)
        self.mode = scratch / "d3-mode"
        self.send = self.destination(refresh=True)
        self.start_hermes("one")
        local = dict(previous=self.target, target="")
        self.refused(self.base + "hermes-host", local)
        card, = self.cards()
        self.assertEqual((card["local_project"], card["cwd"]), (str(self.project), str(scratch)))
        self.decide(card, "deny")
        self.assertNotIn("error", self.wait_done(self.pid))
        self.api("host/setup/disconnect", {"target": self.target})
        self.refused(self.base + "send", native)
        self.api("host/setup/connect", {"target": "other@example"})
        self.refused(self.base + "send", self.send)
        self.refused(self.base + "send", native)
        self.refused(self.base + "hermes-host", dict(local, previous=""))
        self.api(self.base + "hermes-host", local)
        self.api(self.base + "send", native)
        self.assertEqual(self.wait_done(self.pid)["text"], str(self.project))
        self.assertEqual(len(self.api(self.base + "messages")["messages"]), 6)

    def test_slow_status_check_keeps_the_new_hermes_host(self):
        pid = self.api("projects", {"path": str(self.project), "host": "local"})["project"]["id"]
        # Hold a status probe that started while the laptop was still selected.
        self.cli.with_suffix(".hold-auth").touch()
        with ThreadPoolExecutor(max_workers=1) as pool:
            pending = pool.submit(self.api, "agents/claude/refresh?pid=" + pid, {})
            try:
                for _ in range(100):
                    if self.cli.with_suffix(".checking").exists():
                        break
                    time.sleep(.05)
                self.assertTrue(self.cli.with_suffix(".checking").exists())
                self.api(f"projects/{pid}/hermes-host", dict(previous="", target=self.target))
            finally:
                (self.root / "release").touch()
            catalog = pending.result()
        self.assertEqual(catalog["hermes_ssh_target"], self.target)
        self.assertEqual(catalog["agents"]["hermes"]["approval"]["mode"], "ssh_interactive")

    def test_local_folder_uses_synced_copy_and_selected_remote_profile(self):
        profile = self.home_dir / "profiles/editor"
        profile.mkdir(parents=True)
        (profile / "config.yaml").write_text("model: example\n")
        self.refresh()
        self.pid = self.api("projects", {"path": str(self.project), "host": "local"})["project"]["id"]
        self.base = f"projects/{self.pid}/"
        synced = self.mini.parent / "Documents/GitHub/demo"
        synced.mkdir(parents=True)
        self.api("settings", {"general": {"path_map": [[str(self.project), str(synced)]]}})
        self.api(self.base + "hermes-host", dict(previous="", target=self.target))
        default = self.destination()
        changed = self.api(self.base + "hermes-profile", {"profile": "editor"})
        self.assertEqual(changed["hermes_profile"], "editor")
        self.refused(self.base + "send", default)
        self.assertTrue(self.api(self.base + "messages")["hermes_files"])
        for folder in (synced, self.project):
            (folder / "d3-mode").write_text("one")
        self.api(self.base + "send", self.destination())
        card, = self.cards()
        self.assertEqual((card["profile"], card["cwd"]), ("editor", str(synced)))
        self.decide(card, "deny")
        self.assertNotIn("error", self.wait_done(self.pid))
        self.api(self.base + "hermes-host", dict(previous=self.target, target=""))
        self.assertEqual(self.api(self.base + "messages")["hermes_profile"], "")

    def test_a_folder_can_go_back_to_the_default_profile(self):
        profile = self.home_dir / "profiles/editor"
        profile.mkdir(parents=True)
        (profile / "config.yaml").write_text("model: example\n")
        self.refresh()
        self.api("settings", {"agents": {"hermes": {"profile": "editor"}}})
        self.assertEqual(self.api("agents?pid=" + self.pid)["hermes_profile"], "editor")
        changed = self.api(self.base + "hermes-profile", {"profile": ""})
        self.assertEqual(changed["hermes_profile"], "")
        self.send = self.destination()
        self.start_hermes("one")
        card, = self.cards()
        self.assertEqual(card["profile"], "default")
        self.decide(card, "deny")
        self.assertNotIn("error", self.wait_done(self.pid))
        # A folder where nobody chose still follows the everyday one.
        other = self.mini.parent / "other"
        other.mkdir()
        pid = self.api("projects", {"host": "host", "path": str(other)})["project"]["id"]
        self.assertEqual(self.api("agents?pid=" + pid)["hermes_profile"], "editor")

    def test_mixed_handoff_never_inherits_local_auto_approval(self):
        self.pid = "cefa22446688"
        self.base = f"projects/{self.pid}/"
        project = dict(id=self.pid, name="legacy", path=str(self.project))
        (self.data / "projects.json").write_text(json.dumps([project]))
        policy = self.api(self.base + "approval-policy")
        policy = self.api(self.base + "approval-policy",
                          dict(mode="auto", expected_revision=policy["revision"], confirmed=True))
        scratch = self.gate / "scratch" / self.pid
        scratch.mkdir(parents=True)
        (scratch / "d3-mode").write_text("one")
        self.api(self.base + "send", dict(agent="claude", allow_handoff=True, text="HANDOFF_LEGACY_TEST",
                                          expected_policy_revision=policy["revision"]))
        card, = self.cards()
        self.assertEqual((card["agent"], card["handoff_from"], card["cwd"]), ("hermes", "Claude", str(scratch)))
        self.decide(card, "deny")
        msg = self.wait_done(self.pid)
        self.assertEqual((msg["agent"], msg["phase"]), ("claude", "nickname_review"))
        self.assertFalse((scratch / "allowed-a").exists())

    def test_the_setting_reaches_hermes_on_the_other_computer_only_when_agreed(self):
        self.pid = "cefa22446699"
        self.base = f"projects/{self.pid}/"
        (self.data / "projects.json").write_text(json.dumps([dict(id=self.pid, name="legacy", path=str(self.project))]))
        scratch = self.gate / "scratch" / self.pid
        scratch.mkdir(parents=True)
        self.mode = scratch / "d3-mode"
        for remote, asks in ((False, True), (True, False)):
            policy = self.api(self.base + "approval-policy")
            policy = self.api(self.base + "approval-policy", dict(mode="auto", expected_revision=policy["revision"],
                                                                   confirmed=True, remote=remote))
            self.send = dict(self.destination(), expected_policy_revision=policy["revision"])
            self.start_hermes("one")
            if asks:
                self.decide(self.cards()[0], "deny")
            msg = self.wait_done(self.pid)
            self.assertEqual(msg["approvals"][0]["decision_source"], "manual" if asks else "project_policy")
            self.assertEqual(msg["remote_target"], self.target)  # It worked on another computer than the folder.
        self.assertTrue((scratch / "allowed-a").exists())

    def test_mixed_disconnect_during_local_step_never_redirects_to_local_hermes(self):
        self.pid = "cefa00442288"
        self.base = f"projects/{self.pid}/"
        project = dict(id=self.pid, name="legacy", path=str(self.project))
        (self.data / "projects.json").write_text(json.dumps([project]))
        self.api(self.base + "send", dict(agent="claude", allow_handoff=True, text="HANDOFF_LEGACY_TEST SSH_APPROVAL_CHAIN"))
        card, = self.cards()
        self.api("host/setup/disconnect", {"target": self.target})
        self.decide(card, "allow_once")
        self.assertIn("變更", self.wait_done(self.pid)["error"])
        self.assertEqual(len(self.api(self.base + "messages")["messages"]), 2)
        self.assertFalse((self.project / "legacy-started").exists())

    def test_claude_to_hermes_handoff(self):
        shutil.copyfile(self.cli, self.peer)
        self.mode.write_text("one")
        self.api(self.base + "send", dict(self.body, allow_handoff=True, text="HANDOFF_LEGACY_TEST"))
        card, = self.cards()
        self.assertEqual((card["agent"], card["handoff_from"]), ("hermes", "Claude"))
        self.decide(card, "deny")
        msg = self.wait_done(self.pid)
        self.assertEqual((msg["agent"], msg["phase"]), ("claude", "nickname_review"))
        self.assertNotIn("error", msg)


class RemoteAntigravity(RemoteService):
    def setUp(self):
        super().setUp()
        self.acp = self.api("agents?pid=" + self.pid)["agents"]["gemini"]["approval"]
        self.assertEqual(self.acp["mode"], "ssh_interactive", self.acp)
        self.assertEqual(self.acp["protocol"], "Antigravity ACP")
        self.send = dict(self.body, agent="gemini", expected_recipient="gemini",
                         expected_remote_revision=self.acp["remote_revision"])

    def start_acp(self, mode):
        (self.mini / "d4-mode").write_text(mode)
        self.api(self.base + "send", self.send)

    def test_grant_is_limited_to_same_project_and_turn(self):
        self.start_acp("remote-grant")
        card, = self.cards()
        self.assertEqual(card["remote_target"], self.target)
        self.assertEqual(card["remote_binding"], self.info["capability"]["binding"])
        self.assertEqual(card["tool_input"]["cwd"], str(self.mini))
        self.assertEqual(card["native"]["requestId"], 0)
        self.decide(card, "allow_run")
        other, = self.cards()
        self.assertEqual(other["operation_type"], "tool")
        self.assertEqual(other["supported_decisions"], ["deny", "allow_once"])
        self.decide(other, "deny")
        msg = self.wait_done(self.pid)
        self.assertNotIn("error", msg)
        self.assertEqual([a["decision"] for a in msg["approvals"]], ["allow_run", "allow_run", "deny"])
        self.assertNotIn("private patch", json.dumps(msg))
        self.assertEqual(msg["text"], "All done")
        self.start_acp("deny")
        card, = self.cards()
        self.assertEqual(card["tool_input"]["cwd"], str(self.mini / "sub"))
        self.assertNotIn("allow_run", card["supported_decisions"])
        self.decide(card, "deny")
        msg = self.wait_done(self.pid)
        self.assertEqual(msg["text"], "已拒絕操作。")
        self.assertEqual(msg["approvals"][0]["tool_outcome"], "declined")
        calls = [json.loads(line) for line in (self.mini / "d4-calls").read_text().splitlines()]
        self.assertEqual([p["modeId"] for m, p in calls if m == "session/set_mode"], ["default"] * 2)
        self.assertIn("session/resume", dict(calls))

    def test_multi_edit_survives_remote_preview_validation(self):
        self.start_acp("multi-edit")
        card, = self.cards()
        self.assertEqual(card["operation_type"], "edit")
        self.assertEqual(card["tool_input"]["file_path"], str(self.mini / "sample.txt"))
        self.assertEqual(card["tool_input"]["edits"], [
            dict(old_string="demo", new_string="done"), dict(old_string="<remove>", new_string="")])
        self.assertIn("allow_run", card["supported_decisions"])
        self.decide(card, "allow_once")
        self.assertEqual(self.wait_done(self.pid)["text"], "done")

    def test_concurrent_edit_and_command_then_withdraw(self):
        self.start_acp("concurrent")
        edit, cmd = self.cards(2)
        self.assertEqual(edit["tool_input"]["old_string"], "demo")
        self.assertEqual(edit["tool_input"]["new_string"], "done")
        self.assertEqual(cmd["tool_input"]["command"], "pwd")
        self.decide(cmd, "allow_once")
        # Verify out-of-order delivery before sending the other decision.
        for _ in range(120):
            if (self.mini / "d4-results").exists():
                break
            time.sleep(.025)
        else:
            self.fail("The command was blocked by the pending edit")
        self.decide(edit, "deny")
        msg = self.wait_done(self.pid)
        self.assertNotIn("error", msg)
        self.assertEqual([a["tool_outcome"] for a in msg["approvals"]], ["declined", "completed"])
        self.start_acp("revised")
        msg = self.wait_done(self.pid)
        self.assertEqual(msg["approvals"][0]["status"], "cancelled")
        self.refused(self.route(msg["approvals"][0]), {"decision": "allow_once"}, (404, 409))

    def test_no_persistent_grant_stop_and_stale_card(self):
        self.start_acp("persistent")
        card, = self.cards()
        self.assertEqual(card["supported_decisions"], ["deny"])
        self.refused(self.route(card), {"decision": "allow_once"}, (400, 409))
        self.decide(card, "deny")
        self.assertNotIn("error", self.wait_done(self.pid))
        self.start_acp("stop")
        card, = self.cards()
        self.api(self.base + "stop", {"run_id": card["run_id"]})
        self.assertTrue(self.wait_done(self.pid)["stopped"])
        self.refused(self.route(card), {"decision": "deny"}, (404, 409))
        for _ in range(60):
            if (self.mini / "cancel-received").exists():
                break
            time.sleep(.05)
        self.assertTrue((self.mini / "cancel-received").exists())

    def test_agent_or_cli_mismatch_never_runs_legacy_chat(self):
        legacy = dict(agent="gemini", cwd=str(self.mini), model="", session="", run_id="a" * 16)
        verb = "run " + base64.urlsafe_b64encode(json.dumps(legacy).encode()).decode()
        result = subprocess.run([self.ssh, verb], input="old client", text=True, capture_output=True, timeout=10)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("requires an updated CoMons client", result.stderr)
        self.assertFalse(self.peer.with_name("agy.turn-args").exists())
        self.refused(self.base + "send", {"agent": "gemini", "text": "old"})
        self.refused(self.base + "send", dict(self.send, expected_remote_revision=self.info["remote_revision"]))
        agy = self.peer.with_name("agy")
        agy.write_text('#!/bin/sh\nif [ "$1" = models ]; then echo test; else echo invalid; fi\n')
        self.assertIn("連不上", self.refused(self.base + "send", self.send))
        agents = self.api("agents/refresh?pid=" + self.pid, {})["agents"]
        self.assertEqual(agents["gemini"]["approval"]["mode"], "ssh_unavailable")
        self.assertEqual(agents["codex"]["approval"]["mode"], "ssh_interactive")
        self.assertEqual(self.api(self.base + "messages")["messages"], [])
        self.assertFalse((self.mini / "d4-calls").exists())

    def test_mode_change_fails_before_prompt(self):
        self.start_acp("setup-mode")
        self.assertIn("error", self.wait_done(self.pid))
        self.assertNotIn("session/prompt", (self.mini / "d4-calls").read_text())

    def test_handoff_requires_an_independent_acp_decision(self):
        shutil.copyfile(self.cli, self.peer)
        self.api("settings", {"general": {"handoff_limit": 1}})
        (self.mini / "d4-mode").write_text("remote-deny")
        self.api(self.base + "send", dict(self.body, allow_handoff=True, text="RELAY_TEST SSH_APPROVAL_CHAIN"))
        first, = self.cards()
        self.decide(first, "allow_run")
        second, = self.cards()
        self.assertEqual(second["agent"], "gemini")
        self.assertIn("allow_run", second["supported_decisions"])
        self.assertEqual(second["handoff_from"], "Claude")
        self.assertEqual(second["remote_binding"], first["remote_binding"])
        self.assertEqual(second["request_id"], first["request_id"])
        self.assertNotEqual(second["run_id"], first["run_id"])
        self.refused(self.route(first), {"decision": "allow_once"}, (404, 409))
        self.decide(second, "deny")
        self.assertEqual(self.wait_done(self.pid)["approvals"][0]["status"], "denied")

    def test_acp_can_relay_to_codex_on_the_same_pairing(self):
        shutil.copyfile(self.cli, self.peer)
        self.api(self.base + "send", dict(self.body, allow_handoff=True, text="RELAY_TEST"))
        last = self.wait_done(self.pid)
        turns = self.api(self.base + "messages")["messages"][1:]
        self.assertEqual([m["agent"] for m in turns], ["claude", "gemini", "codex", "claude"])
        self.assertEqual(len({m["request_id"] for m in turns}), 1)
        self.assertEqual(len({m["run_id"] for m in turns}), 4)
        self.assertFalse(any(m.get("error") for m in turns))
        self.assertTrue(last["limit_reached"])

    def test_old_gate_without_acp_preserves_other_agents(self):
        (self.gate / "antigravity_acp.py").unlink()
        self.refused(self.base + "send", self.send)
        agents = self.api("agents/refresh?pid=" + self.pid, {})["agents"]
        self.assertEqual(agents["gemini"]["approval"]["mode"], "ssh_unavailable")
        for agent in ("claude", "codex"):
            self.assertEqual(agents[agent]["approval"]["mode"], "ssh_interactive")
        self.assertFalse(self.api(self.base + "messages")["messages"])

    def test_missing_session_starts_fresh_without_replaying_history(self):
        self.start_acp("load")
        self.assertEqual(self.wait_done(self.pid)["text"], "continued")
        self.start_acp("gone")
        self.assertEqual(self.wait_done(self.pid)["text"], "continued")
        methods = [json.loads(l)[0] for l in (self.mini / "d4-calls").read_text().splitlines()]
        self.assertEqual(methods.count("session/prompt"), 2)
        self.assertEqual(methods.count("session/new"), 2)
        self.assertIn("session/load", methods)


class RemoteCodex(RemoteService):
    def setUp(self):
        super().setUp()
        self.codex = self.api("agents?pid=" + self.pid)["agents"]["codex"]["approval"]
        self.assertEqual(self.codex["mode"], "ssh_interactive")
        self.assertNotEqual(self.info["remote_revision"], self.codex["remote_revision"])
        self.send = dict(self.body, agent="codex", expected_recipient="codex",
                         expected_remote_revision=self.codex["remote_revision"])

    def start_codex(self, mode):
        (self.mini / "d2-mode").write_text(mode)
        self.api(self.base + "send", self.send)

    def test_grant_excludes_network_permissions_and_next_turn(self):
        self.start_codex("mixed")
        first, = self.cards()
        self.assertEqual(first["native"]["approvalId"], "a")
        self.assertEqual(first["remote_target"], self.target)
        self.assertEqual(first["cwd"], str(self.mini))
        self.assertFalse((self.mini / "first").exists())
        self.decide(first, "allow_run")
        net, = self.cards()
        self.assertEqual(net["operation_type"], "network")
        self.assertEqual(net["scope"], "destination")
        self.assertNotIn("allow_run", net["supported_decisions"])
        self.refused(self.route(net), {"decision": "allow_run"}, (400,))
        self.decide(net, "deny")
        profile, = self.cards()
        self.assertEqual(profile["scope"], "turn")
        self.assertEqual(profile["supported_decisions"], ["deny", "allow_permissions"])
        self.decide(profile, "allow_permissions")
        msg = self.wait_done(self.pid)
        self.assertNotIn("error", msg)
        self.assertEqual([a["status"] for a in msg["approvals"]],
                         ["allowed", "cancelled", "allowed", "denied", "allowed"])
        self.assertTrue(all((self.mini / f).exists() for f in ("first", "second")))
        self.assertFalse((self.mini / "withdrawn").exists())
        self.assertFalse(any("tool_input" in a for a in msg["approvals"]))
        (self.mini / "first").unlink()
        self.start_codex("single")
        card, = self.cards()
        self.decide(card, "deny")
        self.assertEqual(self.wait_done(self.pid)["approvals"][0]["status"], "denied")
        self.assertFalse((self.mini / "first").exists())

    def test_changed_patch_revokes_previous_card(self):
        self.start_codex("patch_update")
        old, = self.cards()
        self.assertEqual(old["tool_input"]["changes"][0]["diff"], "+before")
        (self.mini / "release").touch()
        for _ in range(100):
            new, = self.cards()
            if old["approval_id"] != new["approval_id"]:
                break
            time.sleep(.05)
        self.assertEqual(new["tool_input"]["changes"][0]["diff"], "+after")
        self.refused(self.route(old), {"decision": "allow_once"})
        self.decide(new, "allow_once")
        msg = self.wait_done(self.pid)
        self.assertEqual(msg["approvals"][0]["status"], "cancelled")
        self.assertEqual(msg["approvals"][1]["tool_outcome"], "completed")
        self.assertTrue((self.mini / "after").exists())

    def test_old_clients_stale_agent_and_incompatible_cli_do_not_execute(self):
        self.refused(self.base + "send", {"agent": "codex", "text": "old"})
        self.refused(self.base + "send", dict(self.send, expected_remote_revision=self.info["remote_revision"]))
        self.peer.with_name("codex").write_text('#!/bin/sh\nexit 0\n')
        self.assertIn("連不上", self.refused(self.base + "send", self.send))
        agent = self.api("agents/refresh?pid=" + self.pid, {})["agents"]["codex"]
        self.assertEqual(agent["approval"]["mode"], "ssh_unavailable")
        self.assertEqual(self.api(self.base + "messages")["messages"], [])
        self.assertFalse(self.peer.with_name("codex.turn-args").exists())

    def test_stop_cancels_and_wrong_turn_fails_closed(self):
        self.start_codex("stop")
        card, = self.cards()
        self.api(self.base + "stop", {"run_id": card["run_id"]})
        self.assertTrue(self.wait_done(self.pid)["stopped"])
        self.refused(self.route(card), {"decision": "allow_once"}, (404, 409))
        self.start_codex("wrong_turn")
        msg = self.wait_done(self.pid)
        self.assertIn("error", msg)
        self.assertFalse(msg["approvals"])
        self.assertFalse((self.mini / "never").exists())

    def test_handoff_has_three_separate_inboxes(self):
        shutil.copyfile(self.cli, self.peer)
        self.api(self.base + "send", dict(self.body, allow_handoff=True, text="HANDOFF_TEST SSH_APPROVAL_CHAIN"))
        steps = []
        for agent, decision in [("claude", "allow_run"), ("codex", "allow_run"), ("claude", "deny")]:
            card, = self.cards()
            self.assertEqual(card["agent"], agent)
            self.assertEqual(card["remote_target"], self.target)
            self.assertEqual(card["remote_binding"], self.info["capability"]["binding"])
            if steps:
                self.refused(self.route(steps[-1]), {"decision": "allow_once"}, (404, 409))
            steps.append(card)
            self.decide(card, decision)
        self.assertEqual(self.wait_done(self.pid)["text"], "Claude reviewed the result")
        self.assertEqual(len({s["request_id"] for s in steps}), 1)
        self.assertEqual(len({s["run_id"] for s in steps}), 3)
        self.assertEqual([s.get("handoff_from") for s in steps], [None, "Claude", "Codex"])

    def test_handoff_to_unsupported_agent_is_blocked(self):
        shutil.copyfile(self.cli, self.peer)
        self.peer.with_name("agy").unlink()
        self.refresh()
        self.api(self.base + "send", dict(self.body, allow_handoff=True, text="RELAY_TEST"))
        self.assertIn("沒辦法先問你", self.wait_done(self.pid)["error"])
        self.assertEqual(len(self.api(self.base + "messages")["messages"]), 2)

    def test_codex_disappears_during_delegation(self):
        shutil.copyfile(self.cli, self.peer)
        self.api(self.base + "send", dict(self.body, allow_handoff=True, text="HANDOFF_TEST SSH_APPROVAL_CHAIN"))
        card, = self.cards()
        self.peer.with_name("codex").write_text("#!/bin/sh\nexit 0\n")
        self.decide(card, "allow_once")
        self.assertIn("變更", self.wait_done(self.pid)["error"])
        self.assertFalse(self.peer.with_name("codex.turn-args").exists())
        self.assertNotIn("review", [m.get("phase") for m in self.api(self.base + "messages")["messages"]])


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
        self.assertIn("連不上", self.refused(self.base + "send", self.body))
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
        message = self.wait_done(self.pid)
        self.assertIn("停了下來", message["error"])
        self.assertGreater(len(message["error"].splitlines()), 1)  # The other computer's own reason.
        self.assertEqual(message["help"], "retry")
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
        self.assertIn("逾時", msg["error"])
        self.assertEqual(msg["approvals"][0]["status"], "expired")
        self.assertFalse((self.mini / "file-1").exists())

    def ask(self, mode, **fields):
        now = self.api(self.base + "approval-policy")
        body = dict(mode=mode, expected_revision=now["revision"], confirmed=mode != "manual", **fields)
        policy = self.api(self.base + "approval-policy", body)
        self.body["expected_policy_revision"] = policy["revision"]
        return policy

    def test_the_setting_switches_between_messages_of_one_conversation(self):
        self.begin("one")
        self.decide(self.cards()[0], "deny")
        self.assertEqual(self.wait_done(self.pid)["approvals"][0]["decision_source"], "manual")
        now = self.api(self.base + "approval-policy")
        self.refused(self.base + "approval-policy", dict(mode="auto", expected_revision=now["revision"],
                                                       confirmed=True, remote="other@example"), (400,))
        policy = self.ask("auto", remote=True)
        self.assertEqual((policy["mode"], policy["ssh"]["target"], policy["editable"]), ("auto", self.target, True))
        self.assertTrue(next(a for a in policy["agents"] if a["id"] == "claude")["operations"])
        self.begin("one")
        msg = self.wait_done(self.pid)
        self.assertEqual([(a["status"], a["decision_source"]) for a in msg["approvals"]], [("allowed", "project_policy")])
        self.assertTrue((self.mini / "file-1").exists())
        self.ask("manual")
        self.begin("one")
        self.decide(self.cards()[0], "deny")
        self.assertEqual(self.wait_done(self.pid)["approvals"][0]["decision_source"], "manual")
        # Agreeing to one computer never covers the next one.
        self.ask("allow", remote=True)
        stored = json.loads((self.data / "projects.json").read_text())
        next(p for p in stored if p["id"] == self.pid)["ssh_target"] = "other@example"
        (self.data / "projects.json").write_text(json.dumps(stored))
        self.assertEqual(self.api(self.base + "messages")["policy"]["mode"], "manual")

    def test_remote_allow_is_scoped_to_pairing_and_each_request(self):
        route = self.base + "approval-policy"
        policy = self.api(route)
        self.refused(route, dict(mode="allow", remote=False, confirmed=True, expected_revision=policy["revision"]), (403,))
        change = dict(mode="allow", remote=True, confirmed=True, expected_revision=policy["revision"])
        allowed = self.api(route, change)
        self.assertEqual(allowed["mode"], "allow")
        self.refused(route, change)
        self.refused(self.base + "send", self.body)
        self.stop_service()
        self.start_service()
        self.body.update(expected_remote_revision=self.refresh()["remote_revision"])
        self.assertEqual(self.api(route)["mode"], "allow")
        self.body.update(expected_policy_revision=allowed["revision"])
        self.begin("mixed")
        approvals = self.wait_done(self.pid)["approvals"]
        self.assertEqual(len(approvals), 4)
        for record in approvals:
            self.assertEqual((record["decision_source"], record["decision"], record["policy_mode"]),
                             ("project_policy", "allow_once", "allow"))
        stamp = self.gate / "approval-id"
        stamp.unlink()
        stamp.write_text("b" * 32)
        self.refresh()
        now = self.api(route)
        self.assertEqual(now["mode"], "manual")
        self.assertNotEqual(now["revision"], allowed["revision"])
        self.refused(route, dict(change, expected_revision=allowed["revision"]))

    def test_remote_auto_still_asks_for_external_and_unknown_tools(self):
        route = self.base + "approval-policy"
        policy = self.api(route, dict(mode="auto", confirmed=True, expected_revision=self.api(route)["revision"]))
        self.body.update(expected_policy_revision=policy["revision"])
        self.begin("mixed")
        for op in ("mcp", "tool"):
            card, = self.cards()
            self.assertEqual(card["operation_type"], op)
            self.decide(card, "deny")
        records = self.wait_done(self.pid)["approvals"]
        self.assertEqual([a["decision_source"] for a in records], ["project_policy"] * 2 + ["manual"] * 2)

    def test_remote_automatic_stops_mid_run(self):
        route = self.base + "approval-policy"
        original = self.api(route)
        policy = self.api(route, dict(mode="auto", confirmed=True, expected_revision=original["revision"]))
        self.body.update(expected_policy_revision=policy["revision"])
        self.begin("wait_between")
        for _ in range(200):
            if (self.mini / "file-1").exists():
                break
            time.sleep(.05)
        self.assertTrue((self.mini / "file-1").exists())
        self.api(route, dict(mode="manual", expected_revision=policy["revision"]))
        (self.mini / "release").touch()
        self.decide(self.cards()[0], "deny")
        first, second = self.wait_done(self.pid)["approvals"]
        self.assertEqual((first["policy_mode"], second["decision_source"]), ("auto", "manual"))
        self.assertFalse((self.mini / "file-2").exists())

    def test_policy_is_manual_and_incompatible_cli_blocks_new_message(self):
        local = self.api("projects", {"host": "local", "path": str(self.project)})["project"]["id"]
        route = f"projects/{local}/approval-policy"
        policy = self.api(route)
        self.api(route, dict(mode="auto", confirmed=True, expected_revision=policy["revision"]))
        remote = self.api(self.base + "approval-policy")
        self.assertTrue(remote["editable"])
        self.assertEqual(remote["mode"], "manual")
        self.refused(self.base + "approval-policy", dict(mode="auto", expected_revision=remote["revision"]), (400,))
        self.begin("one")
        a, = self.cards()
        self.decide(a, "deny")
        self.assertEqual(self.wait_done(self.pid)["approvals"][0]["decision_source"], "manual")
        self.peer.write_text('#!/bin/sh\necho \'{"loggedIn":true}\'\n')
        self.assertIn("連不上", self.refused(self.base + "send", self.body))
        self.assertEqual(self.refresh()["mode"], "ssh_unavailable")
        self.assertEqual(len(self.api(self.base + "messages")["messages"]), 2)
        self.assertFalse((self.mini / "file-1").exists())
