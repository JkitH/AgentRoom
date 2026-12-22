"""Run-scoped permissions across group workers and automatic handoffs."""
from contextlib import ExitStack
import fcntl
from pathlib import Path
import subprocess
import time
from urllib.error import HTTPError

from test_project_locations import ProjectService


class ParallelApprovals(ProjectService):
    def setUp(self):
        super().setUp()
        self.pid = self.api("projects", {"host": "local", "path": str(self.project)})["project"]["id"]
        self.base = f"projects/{self.pid}/"
        self.api("agents/refresh?pid=" + self.pid, {})

    def decide(self, card, decision):
        self.api(self.base + f'runs/{card["run_id"]}/approvals/{card["approval_id"]}', {"decision": decision})

    def wait_for(self, match):
        for _ in range(300):
            room = self.api(self.base + "messages")
            found = match(room)
            if found:
                return found
            self.assertTrue(room["runs"], room["messages"][-1])
            time.sleep(.05)
        self.fail(f"Unexpected pending runs: {room['runs']}")

    def group(self, agents):
        msg = self.api(self.base + "send", {"mode": "worktree", "agents": agents,
                                            "text": "WORKTREE_TEST private task"})["message"]
        return msg, self.pending_writers(self.pid, agents)

    def test_independent_grants_stop_deny_and_new_request(self):
        self.api(self.base + "repository", {})
        msg, cards = self.group(["claude", "gemini", "codex"])
        self.assertEqual(len({c["cwd"] for c in cards.values()}), 3)
        for agent, card in cards.items():
            self.assertEqual(card["request_id"], msg["id"])
            self.assertEqual(card["run_id"], msg["worktrees"][agent])
            self.assertEqual(card["supported_decisions"], ["deny", "allow_run"])
            self.assertEqual(card["tool_input"]["task"], msg["text"])
            self.assertTrue(card["tool_input"]["target"])
            self.assertTrue(card["tool_input"]["base"])
            self.assertTrue(Path(card["cwd"]).is_dir())
            self.assertFalse((Path(card["cwd"]) / (agent + ".txt")).exists())
            receipt = self.data / "rooms" / self.pid / f'approval-{card["run_id"]}.json'
            self.assertNotIn("private task", receipt.read_text())

        with self.assertRaises(HTTPError) as wrong:
            self.decide(dict(cards["claude"], run_id=cards["codex"]["run_id"]), "allow_run")
        self.assertEqual(wrong.exception.code, 404)
        with self.assertRaises(HTTPError) as unsupported:
            self.decide(cards["claude"], "allow_once")
        self.assertEqual(unsupported.exception.code, 400)
        self.decide(cards["codex"], "allow_run")
        finished = self.wait_for(lambda r: next((m for m in r["messages"]
                                                 if m.get("run_id") == cards["codex"]["run_id"]), None))
        review = finished["review"]
        self.assertEqual(review["base"], cards["codex"]["tool_input"]["base"])
        self.assertEqual(review["files"], [{"path": "codex.txt", "status": "A"}])
        self.assertFalse((self.project / "codex.txt").exists())
        self.assertEqual(self.pending_writers(self.pid, ["gemini", "claude"])["claude"], cards["claude"])
        self.api(self.base + "stop", {"run_id": cards["gemini"]["run_id"]})
        self.decide(cards["claude"], "deny")
        self.wait_done(self.pid)
        replies = {m["agent"]: m for m in self.api(self.base + "messages")["messages"]
                   if m.get("request_id") == msg["id"]}
        for agent, status in (("claude", "denied"), ("gemini", "cancelled"), ("codex", "allowed")):
            receipt, = replies[agent]["approvals"]
            self.assertEqual(receipt["status"], status)
            self.assertNotIn("tool_input", receipt)
            if agent != "codex":
                self.assertTrue(replies[agent]["cancelled_checkout"])
                self.assertFalse(Path(cards[agent]["cwd"]).exists())
        self.api(self.base + "reviews/" + review["id"], {"action": "merge", "commit": review["commit"]})
        self.assertEqual((self.project / "codex.txt").read_text(), "codex")

        second, fresh = self.group(["codex", "claude"])
        self.assertNotEqual(second["id"], msg["id"])
        for agent, new in fresh.items():
            self.assertNotEqual(new["approval_id"], cards[agent]["approval_id"])
            with self.assertRaises(HTTPError):
                self.decide(cards[agent], "allow_run")
        self.api(self.base + "stop", {"request_id": second["id"]})
        self.wait_done(self.pid)
        self.assertFalse(any(Path(c["cwd"]).exists() for c in fresh.values()))

    def test_direct_writer_waits_while_reader_finishes(self):
        (self.project / "release").touch()
        self.api(self.base + "send", {"mode": "direct", "writer": "claude", "agents": ["claude", "codex"],
                                      "text": "WORKTREE_TEST ANALYSIS_TEST"})
        writer = self.pending_writers(self.pid, ["claude"])["claude"]
        self.assertEqual(writer["operation_type"], "direct")
        self.assertEqual(writer["cwd"], str(self.project))
        reader = self.wait_for(lambda r: next((m for m in r["messages"] if m.get("agent") == "codex"
                                               and m["role"] == "agent"), None))
        self.assertEqual(reader["text"], "Codex started and finished")
        self.assertFalse(reader.get("approvals"))
        self.decide(writer, "deny")
        self.assertEqual(self.wait_done(self.pid)["approvals"][0]["status"], "denied")
        self.assertFalse((self.project / "claude.txt").exists())

    def test_changed_checkout_and_external_edits_are_preserved(self):
        (self.project / ".gitignore").write_text("ignored.txt\n")
        self.api(self.base + "repository", {})
        msg, cards = self.group(["codex", "claude", "gemini"])
        cwd = Path(cards["codex"]["cwd"])
        subprocess.run(["git", "-C", str(cwd), "-c", "core.hooksPath=/dev/null", "-c", "commit.gpgSign=false",
                        "-c", "user.name=Test", "-c", "user.email=test@localhost",
                        "commit", "--quiet", "--allow-empty", "-m", "Changed during approval"], check=True)
        note = Path(cards["claude"]["cwd"]) / "note.txt"
        note.write_text("manual change")
        ignored = Path(cards["gemini"]["cwd"]) / "ignored.txt"
        ignored.write_text("untracked manual change")
        self.decide(cards["codex"], "allow_run")
        self.decide(cards["claude"], "deny")
        self.decide(cards["gemini"], "deny")
        self.wait_done(self.pid)
        replies = {m["agent"]: m for m in self.api(self.base + "messages")["messages"]
                   if m.get("request_id") == msg["id"]}
        self.assertIn("起始版本已變更", replies["codex"]["error"])
        self.assertEqual(replies["codex"]["approvals"][0]["status"], "expired")
        self.assertFalse((cwd / "codex.txt").exists())
        self.assertEqual(note.read_text(), "manual change")
        self.assertEqual(ignored.read_text(), "untracked manual change")
        self.assertEqual(replies["claude"]["review"]["files"], [{"path": "note.txt", "status": "A"}])

    def test_direct_grant_expires_when_project_becomes_a_repository(self):
        (self.project / "release").touch()
        self.api(self.base + "send", {"mode": "direct", "writer": "claude", "agents": ["claude", "codex"],
                                      "text": "WORKTREE_TEST ANALYSIS_TEST"})
        writer = self.pending_writers(self.pid, ["claude"])["claude"]
        self.api(self.base + "repository", {})
        self.decide(writer, "allow_run")
        self.wait_done(self.pid)
        reply = next(m for m in self.api(self.base + "messages")["messages"] if m.get("run_id") == writer["run_id"])
        self.assertEqual(reply["approvals"][0]["status"], "expired")
        self.assertIn("獨立 worktree", reply["error"])
        self.assertFalse((self.project / "claude.txt").exists())

    def test_legacy_hermes_requires_its_own_handoff_decision(self):
        marker = self.project / "legacy-started"
        for decision in ("deny", "allow_run"):
            msg = self.api(self.base + "send", {"agent": "claude", "allow_handoff": True, "text": "HANDOFF_LEGACY_TEST"})["message"]
            card = self.wait_for(lambda r: next((a for run in r["runs"] for a in run["approvals"]
                                                 if a["status"] == "pending"), None))
            self.assertEqual(card["operation_type"], "legacy_handoff")
            self.assertEqual(card["request_id"], msg["id"])
            self.assertEqual((card["phase"], card["hops"], card["handoff_from"]), ("nickname_work", 1, "Claude"))
            self.assertEqual(card["tool_input"]["task"], "Please inspect the checkout.")
            self.assertFalse(marker.exists())
            self.decide(card, decision)
            last = self.wait_done(self.pid)
            if decision == "deny":
                self.assertEqual(last["approvals"][0]["status"], "denied")
                self.assertEqual(last["agent"], "hermes")
                self.assertFalse(marker.exists())
            else:
                self.assertTrue(marker.exists())
                self.assertEqual(last["phase"], "nickname_review")
                self.assertEqual(last["agent"], "claude")

    def test_interrupted_parallel_receipts_expire_independently(self):
        self.api(self.base + "repository", {})
        msg, cards = self.group(["codex", "claude"])
        self.srv.kill()
        self.srv.wait()
        self.start_service()
        room = self.api(self.base + "messages")
        self.assertFalse(room["runs"])
        replies = [m for m in room["messages"] if m.get("request_id") == msg["id"]]
        self.assertCountEqual([m["run_id"] for m in replies], list(msg["worktrees"].values()))
        for reply in replies:
            receipt, = reply["approvals"]
            self.assertEqual(receipt["status"], "expired")
            self.assertNotIn("tool_input", receipt)
            self.assertTrue(reply["cancelled_checkout"])
            self.assertTrue(reply["review"]["cleaned"])
            self.assertEqual(reply["review"]["status"], "discarded")
            self.assertFalse(Path(cards[reply["agent"]]["cwd"]).exists())
            with self.assertRaises(HTTPError):
                self.decide(cards[reply["agent"]], "allow_run")
        git = ["git", "-C", str(self.project)]
        listing = subprocess.check_output(git + ["worktree", "list", "--porcelain"], text=True)
        self.assertEqual(listing.count("worktree "), 1)
        self.assertEqual(subprocess.check_output(git + ["branch", "--list", "agentroom/*"], text=True), "")

    def test_restart_after_refusal_or_stop_before_cleanup(self):
        (self.project / "tracked.txt").write_text("original")
        self.api(self.base + "repository", {})
        expected = {"codex": "denied", "claude": "cancelled", "gemini": "denied"}
        msg, cards = self.group(list(expected))
        tree = Path(cards["gemini"]["cwd"])
        tracked = tree / "tracked.txt"
        tracked.write_text("only in the index")
        subprocess.run(["git", "-C", str(tree), "add", "tracked.txt"], check=True)
        tracked.write_text("original")

        # Let the decisions reach disk, but interrupt before review can freeze any checkout.
        with ExitStack() as stack:
            for card in cards.values():
                path = self.data / "reviews" / card["run_id"] / "review.lock"
                lock = stack.enter_context(path.open("a+b"))
                fcntl.flock(lock, fcntl.LOCK_EX)
            self.decide(cards["codex"], "deny")
            self.decide(cards["gemini"], "deny")
            self.api(self.base + "stop", {"run_id": cards["claude"]["run_id"]})
            self.wait_for(lambda room: {r["agent"]: a["status"] for r in room["runs"]
                                        for a in r["approvals"]} == expected)
            self.srv.kill()
            self.srv.wait()
        self.start_service()
        replies = {m["agent"]: m for m in self.api(self.base + "messages")["messages"]
                   if m.get("request_id") == msg["id"]}
        self.assertEqual({a: m["approvals"][0]["status"] for a, m in replies.items()}, expected)
        for agent in ("codex", "claude"):
            self.assertTrue(replies[agent]["cancelled_checkout"])
            self.assertFalse(Path(cards[agent]["cwd"]).exists())
        self.assertIn("暫存", replies["gemini"]["review_error"])
        with self.assertRaises(HTTPError) as blocked:
            self.api(self.base + "reviews/" + cards["gemini"]["run_id"])
        self.assertEqual(blocked.exception.code, 409)
        self.assertEqual(tracked.read_text(), "original")
        self.assertEqual(subprocess.check_output(["git", "-C", str(tree), "show", ":tracked.txt"],
                                                 text=True), "only in the index")

    def test_interrupted_launch_preserves_manual_and_ignored_files(self):
        (self.project / ".gitignore").write_text("ignored.txt\n")
        self.api(self.base + "repository", {})
        msg, cards = self.group(["codex", "claude", "gemini"])
        note = Path(cards["claude"]["cwd"]) / "note.txt"
        ignored = Path(cards["gemini"]["cwd"]) / "ignored.txt"
        note.write_text("manual change")
        ignored.write_text("ignored change")
        self.srv.kill()
        self.srv.wait()
        self.start_service()
        replies = {m["agent"]: m for m in self.api(self.base + "messages")["messages"]
                   if m.get("request_id") == msg["id"]}
        self.assertTrue(replies["codex"]["cancelled_checkout"])
        self.assertFalse(Path(cards["codex"]["cwd"]).exists())
        for agent in ("claude", "gemini"):
            self.assertFalse(replies[agent]["cancelled_checkout"])
            self.assertEqual(replies[agent]["approvals"][0]["status"], "expired")
        self.assertEqual(note.read_text(), "manual change")
        self.assertEqual(ignored.read_text(), "ignored change")
        self.assertEqual(replies["claude"]["review"]["files"], [{"path": "note.txt", "status": "A"}])
