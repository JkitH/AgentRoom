"""Parallel SSH turns with the installed gate, a real Git repository and controlled CLIs."""
from pathlib import Path
import shutil
import subprocess
import time

from test_remote_approvals import RemoteService


class RemoteGroup(RemoteService):
    def setUp(self):
        super().setUp()
        shutil.copyfile(self.cli, self.peer)
        self.revision = self.api("agents?pid=" + self.pid)["group_revision"]
        self.work = dict(agents=["claude", "codex"], mode="worktree", text="WORKTREE_TEST private task",
                         expected_remote_revision=self.revision)
        self.direct = dict(self.work, mode="direct", writer="claude", text="WORKTREE_TEST ANALYSIS_TEST")

    def replies(self, msg):
        self.wait_done(self.pid)
        return {m["agent"]: m for m in self.api(self.base + "messages")["messages"]
                if m.get("request_id") == msg["id"]}

    def group(self, **override):
        body = dict(self.work, **override)
        msg = self.api(self.base + "send", body)["message"]
        return msg, self.pending_writers(self.pid, body["agents"])

    def git(self, *args):
        subprocess.run(["git", "-C", str(self.mini), "-c", "core.hooksPath=/dev/null",
                        "-c", "commit.gpgSign=false", "-c", "user.name=Test", "-c", "user.email=test@localhost",
                        *args], check=True)

    def review(self, review, action, **body):
        return self.api(self.base + "reviews/" + review["id"],
                        dict(action=action, commit=review["commit"], **body))

    def test_remote_test_evidence_matches_the_saved_copy(self):
        self.api(self.base + "repository", {})
        for suffix, stale in [("", False), (" LATE_SILENT_EDIT", True)]:
            with self.subTest(stale=stale):
                msg, cards = self.group(text="WORKTREE_TEST REVIEW_EVIDENCE" + suffix)
                self.decide(cards["claude"], "deny")
                self.decide(cards["codex"], "allow_run")
                result = self.replies(msg)["codex"]
                run, = result["test_runs"]
                self.assertEqual(run["exit_code"], 0)
                self.assertEqual(run.get("stale", False), stale)
                self.assertNotIn("tree", run)

    def test_independent_remote_leases_and_manual_merge(self):
        self.api(self.base + "repository", {})
        msg, cards = self.group(agents=["claude", "codex", "gemini"])
        self.assertEqual(len({c["cwd"] for c in cards.values()}), 3)
        for agent, c in cards.items():
            self.assertEqual(c["request_id"], msg["id"])
            self.assertEqual(c["run_id"], msg["worktrees"][agent])
            self.assertEqual(c["remote_target"], self.target)
            self.assertEqual(c["project_root"], str(self.mini))
            self.assertEqual(c["tool_input"]["cwd"], c["cwd"])
            self.assertEqual(c["tool_input"]["task"], msg["text"])
            self.assertEqual(c["supported_decisions"], ["deny", "allow_run"])
            self.assertFalse((Path(c["cwd"]) / (agent + ".txt")).exists())
        bad = dict(cards["claude"], run_id=cards["codex"]["run_id"])
        self.refused(self.route(bad), {"decision": "allow_run"}, (404,))
        self.refused(self.route(cards["codex"]), {"decision": "allow_once"}, (400,))
        self.decide(cards["codex"], "allow_run")
        self.api(self.base + "stop", {"run_id": cards["gemini"]["run_id"]})
        self.decide(cards["claude"], "deny")
        replies = self.replies(msg)
        for agent, status in (("claude", "denied"), ("gemini", "cancelled"), ("codex", "allowed")):
            record, = replies[agent]["approvals"]
            self.assertEqual(record["status"], status)
            self.assertNotIn("tool_input", record)
            if agent != "codex":
                self.assertTrue(replies[agent].get("cancelled_checkout"), replies[agent])
                self.assertFalse(Path(cards[agent]["cwd"]).exists())
        review = replies["codex"]["review"]
        self.assertEqual(review["base"], cards["codex"]["tool_input"]["base"])
        self.assertEqual(review["files"], [{"path": "codex.txt", "status": "A"}])
        self.assertFalse((self.mini / "codex.txt").exists())
        self.review(review, "merge")
        self.assertEqual((self.mini / "codex.txt").read_text(), "codex")
        second, fresh = self.group()
        self.assertNotEqual(fresh["codex"]["approval_id"], cards["codex"]["approval_id"])
        self.refused(self.route(cards["codex"]), {"decision": "allow_run"}, (404, 409))
        self.api(self.base + "stop", {"request_id": second["id"]})
        self.replies(second)
        self.assertFalse(any(Path(c["cwd"]).exists() for c in fresh.values()))

    def test_direct_reader_can_finish_before_writer_approval(self):
        # A folder's automatic approvals must never start a parallel writer.
        route = self.base + "approval-policy"
        policy = self.api(route, dict(mode="allow", confirmed=True, expected_revision=self.api(route)["revision"]))
        self.direct["expected_policy_revision"] = policy["revision"]
        (self.mini / "release").touch()
        msg = self.api(self.base + "send", self.direct)["message"]
        card = self.pending_writers(self.pid, ["claude"])["claude"]
        self.assertEqual(card["cwd"], str(self.mini))
        for _ in range(200):
            replies = [m for m in self.api(self.base + "messages")["messages"] if m.get("run_id")]
            if replies:
                break
            time.sleep(.05)
        reader, = replies
        self.assertEqual(reader["text"], "Codex started and finished")
        self.assertFalse(reader.get("approvals"))
        path = self.mini / "claude.txt"
        self.assertFalse(path.exists())
        self.decide(card, "allow_run")
        self.assertEqual(self.replies(msg)["claude"]["approvals"][0]["status"], "allowed")
        self.assertEqual(path.read_text(), "claude")

    def test_direct_stops_when_the_project_becomes_a_repository(self):
        (self.mini / "release").touch()
        msg = self.api(self.base + "send", self.direct)["message"]
        card = self.pending_writers(self.pid, ["claude"])["claude"]
        self.api(self.base + "repository", {})
        self.decide(card, "allow_run")
        reply = self.replies(msg)["claude"]
        self.assertEqual(reply["approvals"][0]["status"], "cancelled")
        self.assertIn("已變更", reply["error"])
        self.assertFalse((self.mini / "claude.txt").exists())

    def test_target_moves_and_manual_edits_survive(self):
        (self.mini / ".gitignore").write_text("ignored.txt\n")
        self.api(self.base + "repository", {})
        msg, cards = self.group()
        note = Path(cards["claude"]["cwd"]) / "ignored.txt"
        note.write_text("typed by hand")
        self.git("commit", "--quiet", "--allow-empty", "-m", "target moved")
        self.decide(cards["codex"], "allow_run")
        self.decide(cards["claude"], "deny")
        replies = self.replies(msg)
        self.assertEqual(replies["codex"]["approvals"][0]["status"], "cancelled")
        self.assertFalse((Path(cards["codex"]["cwd"]) / "codex.txt").exists())
        self.assertEqual(note.read_text(), "typed by hand")

    def test_paired_identity_changes_while_waiting(self):
        self.api(self.base + "repository", {})
        msg, cards = self.group()
        stamp = self.gate / "approval-id"
        stamp.unlink()
        stamp.write_text("a" * 32)
        replies = self.replies(msg)
        for agent, card in cards.items():
            self.assertIn("已變更", replies[agent]["error"])
            self.assertEqual(replies[agent]["approvals"][0]["status"], "cancelled")
            self.assertFalse(Path(card["cwd"]).exists())
            self.refused(self.route(card), {"decision": "allow_run"}, (404, 409))
        self.refused(self.base + "send", self.work)

    def test_writer_lease_expires_without_running(self):
        module = self.gate / "ssh_protocol.py"
        module.chmod(0o600)
        module.write_text(module.read_text().replace("DECISION_SECONDS = 15 * 60", "DECISION_SECONDS = 3"))
        (self.mini / "release").touch()
        msg = self.api(self.base + "send", self.direct)["message"]
        card = self.pending_writers(self.pid, ["claude"])["claude"]
        reply = self.replies(msg)["claude"]
        self.assertIn("逾時", reply["error"])
        self.assertEqual(reply["approvals"][0]["status"], "expired")
        self.assertFalse((self.mini / "claude.txt").exists())
        self.refused(self.route(card), {"decision": "allow_run"}, (404, 409))

    def test_stopping_an_active_writer_keeps_partial_work_for_review(self):
        self.api(self.base + "repository", {})
        self.peer.write_text(self.cli.read_text().replace('emit({"type":"result","result":"saved"})',
                             'time.sleep(45)'))
        msg, cards = self.group()
        self.decide(cards["claude"], "allow_run")
        path = Path(cards["claude"]["cwd"]) / "claude.txt"
        for _ in range(200):
            if path.exists():
                break
            time.sleep(.05)
        self.assertTrue(path.exists())
        self.api(self.base + "stop", {"run_id": cards["claude"]["run_id"]})
        self.decide(cards["codex"], "allow_run")
        replies = self.replies(msg)
        self.assertTrue(replies["claude"]["stopped"])
        for agent, reply in replies.items():
            self.assertEqual(reply["review"]["files"], [{"path": agent + ".txt", "status": "A"}])
            self.assertFalse((self.mini / (agent + ".txt")).exists())

    def test_unavailable_claude_editor_never_receives_the_task(self):
        self.api(self.base + "repository", {})
        self.peer.write_text(self.cli.read_text().replace('("mcp_status", "connected")', '("mcp_status", "failed")'))
        msg, cards = self.group()
        self.decide(cards["claude"], "allow_run")
        self.decide(cards["codex"], "deny")
        result = self.replies(msg)["claude"]
        self.assertIn("改檔工具未就緒", result["error"])
        self.assertTrue(result["cancelled_checkout"])
        self.assertFalse(Path(cards["claude"]["cwd"]).exists())

    def test_old_clients_and_missing_group_support_fail_before_send(self):
        self.api(self.base + "repository", {})
        for revision in (None, "different"):
            self.refused(self.base + "send", dict(self.work, expected_remote_revision=revision), (400, 409))
        (self.gate / "ssh_group.py").unlink()
        self.refused(self.base + "send", self.work, (400, 409))
        self.assertEqual(self.refresh()["mode"], "ssh_interactive")
        catalog = self.api("agents?pid=" + self.pid)
        for key in ("worktree", "analysis", "direct"):
            self.assertFalse(catalog["operations"][key])
        self.assertFalse(self.api(self.base + "messages")["messages"])

    def test_conflict_requires_fresh_approval_then_separate_review(self):
        self.api(self.base + "repository", {})
        msg, cards = self.group()
        self.decide(cards["claude"], "allow_run")
        self.decide(cards["codex"], "deny")
        original = self.replies(msg)["claude"]["review"]
        target = self.mini / "claude.txt"
        target.write_text("manual")
        self.git("add", "claude.txt")
        self.git("commit", "--quiet", "-m", "competing change")
        conflict = self.review(original, "merge")
        self.assertEqual(conflict["status"], "conflict")
        self.peer.write_text(self.cli.read_text().replace('if "WORKTREE_TEST" in prompt:',
                             'if "衝突檔案" in prompt or "WORKTREE_TEST" in prompt:').replace(
                             '"content":"claude"', '"content":"resolved"'))
        self.refused(self.base + "reviews/" + original["id"],
                     dict(action="resolve", commit=original["commit"], agent="claude"))
        for decision in ("deny", "allow_run"):
            msg = self.review(conflict, "resolve", agent="claude", expected_remote_revision=self.revision)["message"]
            card = self.pending_writers(self.pid, ["claude"])["claude"]
            self.assertEqual(card["tool_input"]["source_commit"], original["commit"])
            tree = Path(card["cwd"])
            self.assertIn("<<<<<<<", (tree / "claude.txt").read_text())
            self.decide(card, decision)
            result = self.replies(msg)["claude"]
            self.assertEqual(target.read_text(), "manual")
            if decision == "deny":
                self.assertFalse(tree.exists())
                self.assertTrue(result["cancelled_checkout"])
            else:
                self.assertEqual(result["review"]["status"], "ready")
                self.review(result["review"], "merge")
                self.assertEqual(target.read_text(), "resolved")
