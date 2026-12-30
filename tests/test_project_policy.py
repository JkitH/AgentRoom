"""Project-level policy, from the authenticated HTTP API to real adapter protocols."""
import json
import shutil
import sys
import time
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from test_project_locations import ProjectService, ROOT
from test_hermes_approvals import setup_hermes

sys.path.insert(0, str(ROOT / "server"))
from approvals import RunApprovals, DecisionError
from hermes_stdio import choices


class PolicyDecisions(unittest.TestCase):
    def test_restricted_inputs_and_delivery(self):
        both = ("deny", "allow_once", "allow_run")
        for agent, op, decisions, revised in (
            ("claude", "mcp", both, False), ("claude", "tool", both, False),
            ("codex", "file_change", both, True), ("codex", "network", both[:2], False),
            ("codex", "permissions", ("deny", "allow_permissions"), False),
            ("codex", "file_change", ("deny",), False), ("codex", "bash", both[:2], False),
            ("gemini", "tool", both[:2], False), ("gemini", "write", ("deny",), False),
            ("hermes", "hermes", both[:2], False),
            ("claude", "worktree", ("deny", "allow_run"), True),
        ):
            with self.subTest(agent=agent, op=op):
                box = RunApprovals("p", "r", agent, agent, "/tmp", decisions, lambda *_: None,
                                   policy=lambda: {"mode": "auto", "revision": "rev"})
                _, answer = box.request("test", op, {}, "", require_confirmation=revised)
                self.assertFalse(answer.done())
                box.close()
                self.assertTrue(answer.cancelled())
        for extra in ({"smart_denied": True}, {"pattern_key": "mcp_elicitation"}):
            self.assertNotIn("allow_run", choices(dict(command="pwd", choices=["once", "deny", "session"], **extra)))

        events = []
        box = RunApprovals("p", "r", "codex", "codex", "/tmp", both, lambda *e: events.append(e),
                           policy=lambda: {"mode": "auto", "revision": "rev"})
        aid, answer = box.request("cmd", "bash", {"command": "private"}, "private")
        self.assertEqual(answer.result(timeout=1), "allow_once")
        self.assertEqual(events[0][0], "approval_responding")
        self.assertEqual(box.snapshot()[0]["status"], "responding")
        self.assertNotIn("private", str(events))
        with self.assertRaises(DecisionError):
            box.decide(aid, "allow_run")
        box.cancel(aid)
        self.assertEqual(box.snapshot()[0]["status"], "cancelled")
        self.assertFalse(box.allow_run)


    def test_always_allow_answers_each_request_but_never_starts_a_writer(self):
        both = ("deny", "allow_once", "allow_run")
        allow = lambda: {"mode": "allow", "revision": "rev"}
        for agent, op, decisions, revised, expected in (
            ("claude", "mcp", both, False, "allow_once"), ("claude", "tool", both, False, "allow_once"),
            ("codex", "file_change", both, True, "allow_once"), ("codex", "network", both[:2], False, "allow_once"),
            ("codex", "permissions", ("deny", "allow_permissions"), False, "allow_permissions"),
            ("gemini", "tool", both[:2], False, "allow_once"), ("hermes", "hermes", both[:2], False, "allow_once"),
        ):
            with self.subTest(agent=agent, op=op):
                box = RunApprovals("p", "r", agent, agent, "/tmp", decisions, lambda *_: None, policy=allow)
                _, answer = box.request("test", op, {}, "", require_confirmation=revised)
                self.assertEqual(answer.result(timeout=1), expected)
                receipt, = box.snapshot()
                self.assertEqual((receipt["decision_source"], receipt["policy_mode"]), ("project_policy", "allow"))
                self.assertFalse(box.allow_run)  # one request at a time, never the rest of the run
        # Starting a writer, nothing to agree with, or a setting that no longer applies: the person decides.
        for op, decisions, policy in (("worktree", ("deny", "allow_run"), allow), ("direct", ("deny", "allow_run"), allow),
                                      ("legacy_handoff", ("deny", "allow_run"), allow), ("bash", ("deny",), allow),
                                      ("mcp", both, lambda: None)):
            with self.subTest(op=op):
                box = RunApprovals("p", "r", "claude", "claude", "/tmp", both, lambda *_: None, policy=policy)
                _, answer = box.request("test", op, {}, "", decisions=decisions, require_confirmation=op in ("worktree", "direct", "legacy_handoff"))
                self.assertFalse(answer.done())
                box.close()


class ProjectPolicies(ProjectService):
    def setUp(self):
        super().setUp()
        self.pid = self.add(self.project)
        self.base = f"projects/{self.pid}/"
        self.route = self.base + "approval-policy"

    def add(self, path):
        return self.api("projects", {"host": "local", "path": str(path), "name": "demo"})["project"]["id"]

    def policy(self, mode="auto"):
        old = self.api(self.route)
        return self.api(self.route, dict(mode=mode, expected_revision=old["revision"], confirmed=True))["revision"]

    def post_error(self, code, body, path=None):
        with self.assertRaises(HTTPError) as ctx:
            self.api(path or self.route, body)
        self.assertEqual(ctx.exception.code, code)

    def pending(self, pid=None):
        for _ in range(250):
            state = self.api(f"projects/{pid or self.pid}/messages")
            for run in state["runs"]:
                for a in run["approvals"]:
                    if a["status"] == "pending":
                        return a
            self.assertTrue(state["runs"], state["messages"][-1])
            time.sleep(.025)
        self.fail("No pending request")

    def decide(self, card, value):
        path = f'projects/{card["project_id"]}/runs/{card["run_id"]}/approvals/{card["approval_id"]}'
        self.api(path, {"decision": value})

    def claude(self, mode):
        cli = self.root / "claude-test"
        shutil.copyfile(ROOT / "tests" / "approval_cli.py", cli)
        cli.chmod(0o700)
        self.cfg["agents"]["claude"]["bin"] = str(cli)
        self.configure()
        (self.project / "scenario").write_text(mode)

    def test_policy_stream_only_reports_its_own_policy(self):
        url = self.url + "/api/" + self.route + "/events?t=" + self.token
        with urlopen(url, timeout=10) as response:
            events = (json.loads(line[5:]) for line in response if line.startswith(b"data:"))
            snapshot = next(events)
            self.assertEqual(set(snapshot), {"type", "policy"})
            self.assertEqual((snapshot["type"], snapshot["policy"]["mode"]), ("sync", "manual"))
            self.api(self.base + "reset", {})  # A chat event must not appear on this stream.
            rev = self.policy()
            self.assertEqual(next(events), {"type": "policy_changed", "policy": {"mode": "auto", "revision": rev, "remote": ""}})

    def test_confirmation_conflicts_and_readded_path(self):
        p = self.api(self.route)
        self.assertEqual(p["mode"], "manual")
        self.assertTrue(p["editable"])
        b = dict(mode="auto", expected_revision=p["revision"])
        for override in ({}, {"confirmed": 1}, {"confirmed": True, "mode": "always"},
                         {"confirmed": True, "project_id": "other"}):
            self.post_error(400, {**b, **override})
        b["confirmed"] = True
        req = Request(self.url + "/api/" + self.route, data=json.dumps(b).encode(),
                      headers={"X-AgentRoom-Token": self.token, "Origin": "http://other.test"})
        with self.assertRaises(HTTPError) as ctx:
            urlopen(req)
        self.assertEqual(ctx.exception.code, 403)
        self.assertEqual(self.api(self.route)["mode"], "manual")
        rev = self.policy()
        self.post_error(409, b)
        self.api(self.base + "reset", {})
        self.stop_service()
        # A display name change must not change the project's identity or grant.
        file = self.data / "projects.json"
        rows = json.loads(file.read_text())
        rows[0]["name"] = "renamed"
        file.write_text(json.dumps(rows))
        self.start_service()
        restored = self.api(self.route)
        self.assertEqual((restored["mode"], restored["revision"]), ("auto", rev))
        self.api("projects/" + self.pid, method="DELETE")
        self.post_error(404, b)
        self.assertEqual(self.add(self.project), self.pid)
        self.assertEqual(self.api(self.route)["mode"], "manual")
        self.post_error(409, {**b, "expected_revision": rev})

    def test_no_policy_override_and_unsupported_channels(self):
        self.cfg["custom_agents"] = [
            dict(id="demo-cli", name="Example", command=sys.executable, args=[], output="text"),
            dict(id="unused", name="Disabled", command="none", args=[], output="jsonl", enabled=False),
        ]
        self.configure()
        before = self.api(self.route)
        agents = {row["id"]: row for row in before["agents"]}
        self.assertEqual(agents["demo-cli"]["mode"], "custom_cli")
        self.assertEqual(agents["unused"]["state"], "off")
        self.assertEqual(agents["hermes"]["mode"], "legacy_hermes")
        for name in ("demo-cli", "unused", "hermes"):
            self.assertFalse(agents[name]["operations"])
        rev = self.policy()
        self.api(self.base + "send", dict(agent="claude", allow_handoff=True, text="HANDOFF_LEGACY_TEST",
                                           expected_policy_revision=rev))
        card = self.pending()
        self.assertEqual(card["operation_type"], "legacy_handoff")
        self.decide(card, "deny")
        self.wait_done(self.pid, 15)
        self.assertFalse((self.project / "legacy-started").exists())

    def test_policy_revision_is_checked_on_handoff_after_manual_decision(self):
        setup_hermes(self)
        (self.project / "d3-mode").write_text("handoff")
        self.api(self.base + "send", dict(agent="hermes", allow_handoff=True, text="check"))
        first = self.pending()
        self.policy()
        self.decide(first, "allow_run")
        second = self.pending()
        self.assertEqual(second["agent_instance"], "hermes:box")
        self.assertNotEqual(second["run_id"], first["run_id"])
        self.decide(second, "allow_once")
        third = self.pending()
        self.assertEqual(third["phase"], "nickname_review")
        self.decide(third, "deny")
        self.assertEqual(self.wait_done(self.pid)["approvals"][0]["status"], "denied")

    def test_legacy_invalid_readonly_and_save_failure(self):
        file = self.data / "projects.json"
        rows = json.loads(file.read_text())
        rows[0].pop("approval_policy", None)
        rows.append(dict(id="ssh", path="/srv/demo", host="host", name="demo"))
        file.write_text(json.dumps(rows))
        self.assertEqual(self.api(self.route)["mode"], "manual")
        remote = self.api("projects/ssh/approval-policy")
        self.assertFalse(remote["editable"])
        self.post_error(403, dict(mode="auto", expected_revision=remote["revision"], confirmed=True),
                        "projects/ssh/approval-policy")
        rows[0]["approval_policy"] = dict(mode="auto", revision=None)
        file.write_text(json.dumps(rows))
        old = self.api(self.route)
        self.assertEqual(old["mode"], "manual")
        file.with_suffix(".json.tmp").mkdir()
        self.post_error(500, dict(mode="auto", expected_revision=old["revision"], confirmed=True))
        self.assertEqual(json.loads(file.read_text()), rows)
        file.write_text("{")
        self.post_error(409, dict(mode="auto", expected_revision=old["revision"], confirmed=True))
        self.assertEqual(file.read_text(), "{")
        file.write_text(json.dumps(rows))

    def test_isolation_stale_clients_and_receipt(self):
        other = self.home / "second" / "demo"
        other.mkdir(parents=True)
        second = self.add(other)
        for folder in (self.project, other):
            (folder / "d2-mode").write_text("single")
        old = self.api(self.route)
        new = self.policy()
        body = dict(agent="codex", text="check")
        self.post_error(409, body, self.base + "send")
        self.post_error(409, dict(body, expected_policy_revision=old["revision"]), self.base + "send")
        self.post_error(400, dict(body, approval_policy="auto"), self.base + "send")
        self.post_error(409, dict(agents=["claude", "codex"], text="test", expected_policy_revision=new),
                        f"projects/{second}/send")
        self.assertFalse(self.api(self.base + "messages")["messages"])
        self.api(f"projects/{second}/send", body)
        c = self.pending(second)
        self.api(self.base + "send", dict(body, expected_policy_revision=new))
        result = self.wait_done(self.pid, 10)
        self.assertTrue((self.project / "first").exists(), result)
        a, = result["approvals"]
        self.assertEqual((a["decision_source"], a["policy_revision"], a["decision"]),
                         ("project_policy", new, "allow_once"))
        self.assertNotIn("tool_input", a)
        self.assertNotIn("touch first", str(a))
        self.assertFalse((other / "first").exists())
        self.decide(c, "deny")
        self.assertEqual(self.wait_done(second)["approvals"][0]["status"], "denied")
        self.assertFalse((other / "first").exists())

    def test_enabling_auto_does_not_grant_pending_or_rest_of_run(self):
        self.claude("sequential")
        self.api(self.base + "send", dict(agent="claude", text="check"))
        a = self.pending()
        self.policy()
        self.assertEqual(a, self.pending())
        self.decide(a, "allow_once")
        b = self.pending()
        self.assertNotEqual(a["approval_id"], b["approval_id"])
        self.decide(b, "deny")
        self.assertEqual([a["decision_source"] for a in self.wait_done(self.pid)["approvals"]], ["manual"] * 2)
        self.assertFalse((self.project / "file-2").exists())

    def test_claude_keeps_what_it_said_on_the_way_above_its_answer(self):
        # Its reply stays whole, even when it starts with the same word as the note before it.
        for scenario, text, thought in (("thought", "答案是 42。", "先看一下資料夾。"),
                                        ("status", "Status: AR37 written.", "Status")):
            with self.subTest(scenario):
                (self.project / "file-1").unlink(missing_ok=True)  # the stand-in CLI creates it on every run
                self.claude(scenario)
                self.api(self.base + "send", dict(agent="claude", text="check"))
                self.decide(self.pending(), "allow_once")
                reply = self.wait_done(self.pid)
                self.assertEqual((reply["text"], reply["thought"]), (text, thought))
                self.assertNotIn("thought_end", reply)

    def test_revocation_even_after_auto_enabled_again(self):
        self.claude("wait_between")
        rev = self.policy()
        self.api(self.base + "send", dict(agent="claude", text="check", expected_policy_revision=rev))
        for _ in range(200):
            if (self.project / "file-1").exists():
                break
            time.sleep(.02)
        self.assertTrue((self.project / "file-1").exists())
        with urlopen(self.url + "/api/" + self.base + "events?t=" + self.token, timeout=5) as response:
            sync = next(json.loads(line[5:]) for line in response if line.startswith(b"data:"))
            self.assertEqual(sync["policy"]["revision"], rev)
            receipt, = sync["runs"][0]["approvals"]
            self.assertEqual(receipt["decision_source"], "project_policy")
            self.assertNotIn("tool_input", receipt)
            self.assertNotIn("fixture-only secret", str(receipt))
        self.policy("manual")
        self.assertNotEqual(self.policy(), rev)
        (self.project / "release").touch()
        b = self.pending()
        self.assertTrue(b["tool_input"]["file_path"].endswith("file-2"))
        self.api(self.base + "stop", {})
        self.assertTrue(self.wait_done(self.pid)["stopped"])
        self.assertFalse((self.project / "file-2").exists())

    def test_codex_and_acp_exceptions(self):
        rev = self.policy()
        (self.project / "d2-mode").write_text("mixed")
        self.api(self.base + "send", dict(agent="codex", text="check", expected_policy_revision=rev))
        network = self.pending()
        self.assertEqual(network["operation_type"], "network")
        self.decide(network, "deny")
        extra = self.pending()
        self.assertEqual(extra["operation_type"], "permissions")
        self.decide(extra, "allow_permissions")
        msg = self.wait_done(self.pid, 10)
        self.assertFalse(msg.get("error"), msg)
        self.assertTrue((self.project / "second").exists())
        (self.project / "d4-mode").write_text("grant")
        self.api(self.base + "send", dict(agent="gemini", text="check", expected_policy_revision=rev))
        other = self.pending()
        self.assertEqual(other["operation_type"], "tool")
        self.decide(other, "deny")
        msg = self.wait_done(self.pid, 10)
        self.assertFalse(msg.get("error"), msg)
        self.assertEqual([a["decision_source"] for a in msg["approvals"]], ["project_policy"] * 2 + ["manual"])
        self.assertEqual(msg["approvals"][1]["tool_outcome"], "failed")

    def test_always_allow_needs_a_yes_and_folds_what_it_said_on_the_way(self):
        p = self.api(self.route)
        self.post_error(400, dict(mode="allow", expected_revision=p["revision"]))
        self.assertEqual(self.api(self.route)["mode"], "manual")
        rev = self.policy("allow")
        self.assertEqual(self.api(self.route)["mode"], "allow")
        (self.project / "d4-mode").write_text("thought")
        self.api(self.base + "send", dict(agent="gemini", text="check", expected_policy_revision=rev))
        msg = self.wait_done(self.pid, 15)
        self.assertFalse(msg.get("error"), msg)
        receipt, = msg["approvals"]
        self.assertEqual((receipt["operation_type"], receipt["decision"], receipt["policy_mode"]), ("tool", "allow_once", "allow"))
        self.assertEqual(msg["text"], "先看一下資料夾。\n\n再確認一次。\n\n找到了，**答案是 42**。")
        self.assertEqual(msg["text"][:msg["thought_end"]], "先看一下資料夾。\n\n再確認一次。")
        # "Auto" leaves this action to you. Back on "always ask", everything waits for you.
        for mode in ("auto", "manual"):
            with self.subTest(mode=mode):
                rev = self.policy(mode)
                self.api(self.base + "send", dict(agent="gemini", text="check", expected_policy_revision=rev))
                card = self.pending()
                self.assertEqual(card["operation_type"], "tool")
                self.api(self.base + "stop", {})
                self.wait_done(self.pid, 15)

    def test_dangerous_requests_wait_whatever_the_setting(self):
        (self.project / "d2-mode").write_text("asks")
        (self.project / "d2-asks").write_text("npm test\nrm -rf ~\nls\ngit reset --hard")
        for mode in ("auto", "allow"):
            with self.subTest(mode=mode):
                self.api(self.base + "send", dict(agent="codex", text="check", expected_policy_revision=self.policy(mode)))
                card = self.pending()
                self.assertEqual((card["danger"], card["supported_decisions"]), (["wipe"], ["deny", "allow_once"]))
                with self.assertRaises(HTTPError) as refused:
                    self.decide(card, "allow_run")
                refused.exception.close()
                self.decide(card, "deny")
                card = self.pending()
                self.assertEqual(card["danger"], ["discard"])
                self.decide(card, "allow_once")
                msg = self.wait_done(self.pid, 10)
                self.assertFalse(msg.get("error"), msg)
                self.assertEqual((self.project / "d2-answers").read_text().split(), ["accept", "decline", "accept", "accept"])
                self.assertEqual([(a["decision_source"], a.get("danger")) for a in msg["approvals"]],
                                 [("project_policy", None), ("manual", ["wipe"]), ("project_policy", None), ("manual", ["discard"])])

    def test_hermes_instance_handoff_and_restricted_request(self):
        self.assertEqual(setup_hermes(self), self.pid)
        rev = self.policy()
        self.assertIn("hermes:box", [a["id"] for a in self.api(self.route)["agents"]])
        (self.project / "d3-mode").write_text("handoff")
        self.api(self.base + "send", dict(agent="hermes", allow_handoff=True, text="check", expected_policy_revision=rev))
        self.wait_done(self.pid, 20)
        turns = [m for m in self.api(self.base + "messages")["messages"] if m["role"] == "agent"]
        self.assertEqual([m["approvals"][0]["agent_instance"] for m in turns], ["hermes", "hermes:box", "hermes"])
        self.assertEqual(len({m["run_id"] for m in turns}), 3)
        for m in turns:
            self.assertEqual(m["approvals"][0]["decision_source"], "project_policy")
        (self.project / "d3-mode").write_text("restricted")
        self.api(self.base + "send", dict(agent="hermes", text="check", expected_policy_revision=rev))
        self.decide(self.pending(), "deny")
        self.assertEqual(self.wait_done(self.pid)["approvals"][0]["status"], "denied")

    def test_writers_still_need_separate_grants(self):
        (self.project / "release").touch()
        self.api("agents/refresh?pid=" + self.pid, {})
        rev = self.policy()
        payload = dict(agents=["claude", "codex"], text="WORKTREE_TEST ANALYSIS_TEST", expected_policy_revision=rev)
        self.api(self.base + "send", dict(payload, mode="direct", writer="claude"))
        only = self.pending_writers(self.pid, ["claude"])["claude"]
        self.assertEqual(only["operation_type"], "direct")
        self.decide(only, "deny")
        self.wait_done(self.pid, 15)
        self.api(self.base + "repository", {})
        self.api(self.base + "send", dict(payload, mode="worktree"))
        cards = self.pending_writers(self.pid, ["claude", "codex"])
        self.decide(cards["claude"], "deny")
        self.assertEqual(self.pending_writers(self.pid, ["codex"])["codex"]["approval_id"], cards["codex"]["approval_id"])
        self.decide(cards["codex"], "deny")
        self.wait_done(self.pid, 15)
