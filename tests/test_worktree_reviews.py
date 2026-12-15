"""Git review acceptance with real attached worktrees and persistent review state."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))
import worktree_reviews as wt
from worktree_editor import edit


class Worktrees(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Path(tmp.name).resolve() / "service"
        self.repo = self.store.parent / "project"
        self.repo.mkdir()
        (self.repo / "shared.txt").write_text("original\n")
        wt.repository(self.repo, initialize=True)
        self.ids = {"claude": "a" * 16, "codex": "b" * 16}
        wt.prepare(self.store, self.repo, self.ids)

    def write(self, agent, path, text):
        with wt.writer(self.store, self.repo, self.ids[agent], agent) as (cwd, _):
            edit(Path(cwd), {"path": path, "content": text})

    def review(self, agent, action="info", **body):
        return wt.review(self.store, self.repo, self.ids[agent], action, **body)

    def decide(self, agent, action):
        return self.review(agent, action, commit=self.review(agent)["commit"])

    def git(self, *args):
        return wt.value(self.repo, *args)

    def assert_cleaned(self):
        self.assertEqual(len(self.git("worktree", "list", "--porcelain").split("worktree ")) - 1, 1)
        self.assertEqual(self.git("branch", "--list", "agentroom/*"), "")

    def test_merge_one_recover_other(self):
        for agent in self.ids:
            self.write(agent, "shared.txt", agent + "\n")
            self.assertIn("+" + agent, self.review(agent, "diff", path="shared.txt")["diff"])
        self.assertEqual(self.repo.joinpath("shared.txt").read_text(), "original\n")
        self.decide("claude", "merge")
        discarded = self.decide("codex", "discard")
        self.git("branch", "recovered", discarded["backup"])
        self.assertEqual(self.git("show", "recovered:shared.txt"), "codex")
        self.assertEqual(self.git("show", "HEAD:shared.txt"), "claude")
        self.assertEqual(self.decide("codex", "discard"), discarded)
        self.assert_cleaned()

    def test_merge_two_new_files(self):
        for agent in self.ids:
            self.write(agent, agent + ".txt", agent)
            self.assertEqual(self.review(agent)["files"], [{"status": "A", "path": agent + ".txt"}])
        for agent in self.ids:
            self.decide(agent, "merge")
        for agent in self.ids:
            self.assertEqual(self.git("show", f"HEAD:{agent}.txt"), agent)
        self.assert_cleaned()

    def test_conflict_survives_reopen_and_resolution(self):
        for agent in self.ids:
            self.write(agent, "shared.txt", agent + "\n")
        self.decide("claude", "merge")
        head = self.git("rev-parse", "HEAD")
        self.assertEqual(self.decide("codex", "merge")["conflicts"], ["shared.txt"])
        self.assertEqual(self.git("rev-parse", "HEAD"), head)
        self.assertEqual(self.git("status", "--porcelain"), "")
        self.assertEqual(self.repo.joinpath("shared.txt").read_text(), "claude\n")
        # Fresh process, like reopening the service with no in-memory runs.
        command = ["from pathlib import Path", "from worktree_reviews import review", "import sys,json",
                   'print(json.dumps(review(Path(sys.argv[1]), sys.argv[2], sys.argv[3], "info")))']
        fresh = json.loads(subprocess.check_output([sys.executable, "-c", "\n".join(command),
                           str(self.store), str(self.repo), self.ids["codex"]], cwd=sys.path[0]))
        self.assertEqual(fresh["status"], "conflict")
        self.assertEqual(fresh["conflicts"], ["shared.txt"])
        new = "c" * 16
        wt.prepare(self.store, self.repo, {"hermes": new}, {"rid": self.ids["codex"], "commit": fresh["commit"]},
                   container_hermes=True)
        with wt.writer(self.store, self.repo, new, "hermes") as (cwd, _):
            self.assertTrue(Path(cwd).is_relative_to(self.repo / ".git" / "agentroom-checkouts"))
            path = Path(cwd) / "shared.txt"
            self.assertIn("<<<<<<<", path.read_text())
            path.write_text("combined\n")
        fixed = wt.review(self.store, self.repo, new, "info")
        self.assertEqual(fixed["status"], "ready")
        wt.review(self.store, self.repo, new, "merge", commit=fixed["commit"])
        self.decide("codex", "discard")
        self.assertEqual(self.git("show", "HEAD:shared.txt"), "combined")
        self.assert_cleaned()

    def test_preserves_dirty_files_and_rejects_stale_decisions(self):
        self.write("claude", "shared.txt", "proposed")
        review = self.review("claude")
        (self.repo / "shared.txt").write_text("local change")
        with self.assertRaises(wt.ReviewError):
            self.review("claude", "merge", commit="different")
        with self.assertRaises(wt.ReviewError):
            self.review("claude", "merge", commit=review["commit"])
        self.assertEqual((self.repo / "shared.txt").read_text(), "local change")
        self.assertEqual(self.review("claude")["status"], "ready")

    def test_cancel_unstarted_keeps_partially_staged_edits_across_refresh(self):
        self.check_partial_staging(cancel_unstarted=True)

    def test_ordinary_review_keeps_partially_staged_edits_across_refresh(self):
        self.check_partial_staging(cancel_unstarted=False)

    def check_partial_staging(self, cancel_unstarted):
        with wt.writer(self.store, self.repo, self.ids["codex"], "codex") as (cwd, _):
            path = Path(cwd) / "shared.txt"
            path.write_text("staged edit\n")
            wt.git(cwd, "add", "shared.txt")
            path.write_text("original\n")
        for cancelling in (cancel_unstarted, False):
            with self.assertRaisesRegex(wt.ReviewError, "暫存"):
                self.review("codex", cancel_unstarted=cancelling)
            self.assertEqual(path.read_text(), "original\n")
            self.assertEqual(wt.value(cwd, "show", ":shared.txt"), "staged edit")
        wt.git(cwd, "restore", "--worktree", "shared.txt")
        self.assertEqual(self.review("codex")["files"], [{"path": "shared.txt", "status": "M"}])

    def test_staged_deletion_with_recreated_path_survives_cleanup(self):
        with wt.writer(self.store, self.repo, self.ids["codex"], "codex") as (cwd, _):
            wt.git(cwd, "update-index", "--force-remove", "--", "shared.txt")
        with self.assertRaisesRegex(wt.ReviewError, "暫存"):
            self.review("codex", cancel_unstarted=True)
        self.assertEqual(wt.value(cwd, "ls-files", "shared.txt"), "")
        self.assertEqual((Path(cwd) / "shared.txt").read_text(), "original\n")

    def test_retry_cleanup_after_discard_was_saved(self):
        rid = self.ids["codex"]
        folder = wt.location(self.store, rid)
        meta = wt.read(folder, self.repo)
        meta.update(status="discarded", commit=meta["base"])
        wt.save(folder, meta)
        for _ in range(2):
            self.assertTrue(self.review("codex", cancel_unstarted=True)["cleaned"])
        self.assertFalse(wt.checkout(folder, meta).exists())
        self.assertEqual(self.git("branch", "--list", meta["branch"]), "")

    def test_ignored_files_survive_merge_discard_and_cleanup_retries(self):
        with (self.repo / ".git" / "info" / "exclude").open("a") as rules:
            rules.write("\nlocal-notes/\n")
        for agent, action in (("claude", "merge"), ("codex", "discard")):
            with self.subTest(action=action):
                with wt.writer(self.store, self.repo, self.ids[agent], agent) as (cwd, _):
                    note = Path(cwd) / "local-notes" / "private.txt"
                    if action == "merge":
                        (Path(cwd) / "shared.txt").write_text("reviewed")
                if action == "merge":
                    self.review(agent)  # The ignored file can also arrive after the snapshot.
                note.parent.mkdir()
                note.write_text("manual note")
                if action == "discard":
                    self.assertFalse(self.review(agent, cancel_unstarted=True)["cleaned"])
                for _ in range(2):
                    result = self.decide(agent, action)
                    self.assertEqual(result["status"], "merged" if action == "merge" else "discarded")
                    self.assertFalse(result["cleaned"])
                    self.assertIn("忽略", result["cleanup_error"])
                    self.assertEqual(note.read_text(), "manual note")
                    ref = result.get("backup", "HEAD")
                    self.assertEqual(self.git("ls-tree", ref, "local-notes"), "")
                note.parent.rename(self.store / agent)
                retried = self.decide(agent, action)
                self.assertTrue(retried["cleaned"])
                self.assertNotIn("cleanup_error", retried)
        self.assertEqual(self.git("show", "HEAD:shared.txt"), "reviewed")
        self.assert_cleaned()

    def test_edit_scope_and_live_lease(self):
        with wt.writer(self.store, self.repo, self.ids["claude"], "claude") as (cwd, _):
            tree = Path(cwd)
            (tree / "link").symlink_to(self.repo)
            for path in ["../outside", ".git", "link/shared.txt", str(self.repo / "shared.txt")]:
                with self.assertRaises(ValueError):
                    edit(tree, {"path": path, "content": "change"})
            with self.assertRaises(wt.ReviewError):
                self.review("claude")
