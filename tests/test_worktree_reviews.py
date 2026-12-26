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


class TestEvidence(unittest.TestCase):
    def test_requires_a_real_test_command_and_completed_exit_status(self):
        from adapters import Acc, codex_parse

        acc = Acc(lambda _: None, lambda _: None)

        def event(command, status="completed", code=0, kind="item.completed"):
            codex_parse({"type": kind, "item": {"type": "command_execution", "command": command,
                                                "exit_code": code, "status": status}}, acc)

        for cmd in ("echo pytest", "pytest --help", "npm test -v", "pytest --collect-only", "npm test || true",
                    "go test; true", "cargo test --no-run", "pytest -q && true", "python3 -m unittest --help"):
            event(cmd)
        event("pytest", kind="item.started")
        event("pytest", code=None)
        event("pytest", status="declined")
        event("pytest", status="failed")
        codex_parse({"type": "agent_message.delta", "text": "12 tests passed"}, acc)
        self.assertEqual(acc.test_runs, [])
        event("/bin/zsh -lc 'python3 -m pytest -q tests'")
        event("npm test", status="failed", code=1)
        self.assertEqual(acc.test_runs, [{"runner": "python3 -m pytest", "exit_code": 0},
                                         {"runner": "npm test", "exit_code": 1}])

    def test_edits_invalidate_prior_and_overlapping_tests_but_keep_the_log(self):
        from adapters import Acc, codex_parse, hermes_parse
        acc = Acc(lambda _: None, lambda _: None)
        event = {"type":"item.completed", "item":{"type":"command_execution", "status":"completed",
                 "id":"check", "command":"pytest -q", "exit_code":0, "aggregated_output":"3 passed in 1s"}}
        codex_parse(event, acc)
        codex_parse(dict(event, type="item.started"), acc)
        codex_parse({"type":"item.completed", "item":{"type":"file_change", "changes":[{"path":"a.py"}]}}, acc)
        codex_parse(event, acc)
        self.assertEqual([r.get("stale") for r in acc.test_runs], [True, True])
        codex_parse(event, acc)
        self.assertNotIn("stale", acc.test_runs[-1])
        hermes_parse({"type":"tool_use", "id":"read", "name":"read_file", "input":{}}, acc)
        self.assertNotIn("stale", acc.test_runs[-1])
        hermes_parse({"type":"tool_use", "id":"write", "name":"write_file", "input":{}}, acc)
        self.assertTrue(acc.test_runs[-1]["stale"])
        self.assertEqual(acc.test_runs[-1]["passed"], 3)

    def test_counts_come_from_paired_completed_commands_only(self):
        from adapters import Acc, claude_parse, codex_parse, gemini_parse, hermes_parse
        from review_evidence import passed_count
        acc = Acc(lambda _: None, lambda _: None)
        stats = "8 passed, 2 skipped in 0.23s"
        codex_parse({"type": "item.completed", "item": {"type": "command_execution", "status": "completed",
                     "command": "pytest -q", "exit_code": 0, "aggregated_output": stats}}, acc)
        self.assertEqual(acc.test_runs[-1], {"runner": "pytest", "exit_code": 0, "passed": 8})
        for parse in (hermes_parse, gemini_parse):
            start = {"type": "tool_use", "id": "a", "name": "terminal", "input": {"command": "pytest -q"}}
            finish = {"type": "tool_result", "tool_use_id": "a", "exit_code": 0, "output": stats}
            n = len(acc.test_runs)
            parse(start, acc)
            parse(dict(finish, tool_use_id="other"), acc)
            parse(dict(finish, status="denied"), acc)
            parse(finish, acc)
            self.assertEqual(len(acc.test_runs), n)
            parse(start, acc)
            parse(finish, acc)
            parse(finish, acc)
            self.assertEqual(len(acc.test_runs), n + 1)
            self.assertEqual(acc.test_runs[-1]["passed"], 8)
            parse(start, acc)
            parse(dict(finish, exit_code=1), acc)
            self.assertEqual(acc.test_runs[-1], {"runner": "pytest", "exit_code": 1})
        claude_parse({"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Bash",
                      "id": "call", "input": {"command": "python3 -m unittest"}}]}}, acc)
        claude_parse({"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "call"}]},
                      "tool_use_result": {"exit_code": 0, "stderr": "Ran 4 tests in 1.332s\n\nOK"}}, acc)
        self.assertEqual(acc.test_runs[-1]["passed"], 4)
        for text in ("I ran 7 tests", "5 passed in .1s\n6 passed in 1s", "3 failed, 8 passed in 1s"):
            self.assertIsNone(passed_count("pytest", text))
        self.assertIsNone(passed_count("python -m unittest", "Ran 8 tests in 1s\nOK (skipped=3)"))
        self.assertEqual(passed_count("cargo test", "test result: ok. 5 passed; 0 failed;"), 5)
        self.assertEqual(passed_count("npm test", "Tests:  3 passed, 3 total"), 3)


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

    def test_preview_uses_regular_changed_blobs_at_reviewed_commit(self):
        with wt.writer(self.store, self.repo, self.ids["claude"], "claude") as (cwd, _):
            d = Path(cwd)
            (d / "page.html").write_text('<link rel="stylesheet" href="theme.css"><b>snapshot</b>')
            (d / "theme.css").write_text("b{color:red}")
            (d / "guide.md").write_text("# Title")
            (d / "icon.png").write_bytes(b"\x89PNG\r\n\x1a\n")
            (d / "binary.bin").write_bytes(b"binary\x00")
            (d / "large.txt").write_text("a" * 270000)
            (d / "alias.html").symlink_to(self.repo / "shared.txt")
        self.repo.joinpath("page.html").write_text("live")
        self.decide("claude", "discard")
        def preview(path):
            return self.review("claude", "diff", path=path)["snapshot"]
        self.assertEqual(preview("icon.png"), {"kind": "image", "data": "data:image/png;base64,iVBORw0KGgo="})
        page = preview("page.html")
        self.assertIn("snapshot", page["data"])
        self.assertEqual(page["assets"], {"theme.css": "b{color:red}"})
        self.assertEqual(preview("guide.md"), {"kind": "markdown", "data": "# Title"})
        for path in ("alias.html", "large.txt", "binary.bin"):
            self.assertIsNone(preview(path))
        for path in ("shared.txt", "../shared.txt"):
            with self.assertRaises(wt.ReviewError):
                preview(path)

    def test_unreported_edits_and_unchanged_preview_assets_use_the_frozen_version(self):
        with wt.writer(self.store, self.repo, self.ids["claude"], "claude") as (cwd, _):
            d = Path(cwd)
            (d / "styles").mkdir()
            (d / "styles/a b.css").write_text("b{color:red}")
            (d / "logo.png").write_bytes(b"\x89PNG\r\n\x1a\n")
        self.decide("claude", "merge")
        ids = {"codex": "c" * 16, "claude": "d" * 16}
        wt.prepare(self.store, self.repo, ids)
        with wt.writer(self.store, self.repo, ids["codex"], "codex") as (cwd, _):
            d = Path(cwd)
            before = wt.test_tree(cwd)
            (d / "pages").mkdir()
            (d / "pages/one.html").write_text(
                '<link rel="stylesheet" href="../styles/a%20b.css?v=1">'
                '<img src="../logo.png#top"><img src="https://example.com/a.png">'
                '<img src="../../logo.png"><img src="/logo.png"><img src="alias.png">')
            (d / "pages/alias.png").symlink_to("../logo.png")
            after = wt.test_tree(cwd)
        (self.repo / "styles/a b.css").write_text("b{color:green}")
        diff = wt.review(self.store, self.repo, ids["codex"], "diff", path="pages/one.html")
        assets = diff["snapshot"]["assets"]
        self.assertEqual(assets, {"../styles/a%20b.css":"b{color:red}",
                                  "../logo.png":"data:image/png;base64,iVBORw0KGgo="})
        runs = [{"tree":before}, {"tree":after}, {"tree":None}]
        review = wt.review(self.store, self.repo, ids["codex"], "info")
        self.assertEqual(review["tree"], self.git("rev-parse", diff["commit"] + "^{tree}"))
        wt.match_test_runs(review["tree"], runs)
        self.assertEqual(runs, [{"stale":True}, {}, {"stale":True}])
        parser = wt.PreviewAssets("app/pages/a.html", "app")
        parser.feed('<img src="../../secret.png"><img src="%2Foutside.png"><img src="bad%00.png">' +
                    "".join(f'<img src="{i}.png">' for i in range(15)))
        self.assertEqual(list(parser.paths), [f"{i}.png" for i in range(8)])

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
        self.assertEqual(self.review("claude")["status"], "ready")
        # The same line changed twice. That is a clash someone can sort out, not an error message from Git.
        self.assertEqual(self.review("claude", "merge", commit=review["commit"])["conflicts"], ["shared.txt"])
        self.assertEqual((self.repo / "shared.txt").read_text(), "local change")

    def start_again(self, **ids):
        """A second round in the same folder, after the person kept working in it."""
        for agent in self.ids:
            self.decide(agent, "discard")
        self.ids = ids
        wt.prepare(self.store, self.repo, ids)

    def person_state(self):
        return self.git("rev-parse", "HEAD"), self.git("symbolic-ref", "HEAD"), self.git("diff", "--cached")

    def test_versions_start_from_what_the_person_sees(self):
        page, new = self.repo / "shared.txt", self.repo / "新的一頁.txt"
        page.write_text("top\nmiddle\nbottom\n")
        wt.git(self.repo, "add", "shared.txt")
        page.write_text("top\nmiddle\nbottom\nlatest\n")
        new.write_text("not in any version yet\n")
        (self.repo / "tool.sh").write_text("run\n")
        (self.repo / "tool.sh").chmod(0o755)
        before = self.person_state(), self.git("status", "--porcelain")
        self.start_again(claude="c" * 16, codex="d" * 16)
        self.assertEqual((self.person_state(), self.git("status", "--porcelain")), before)
        for agent in self.ids:
            with wt.writer(self.store, self.repo, self.ids[agent], agent) as (cwd, _):
                self.assertEqual((Path(cwd) / "shared.txt").read_text(), "top\nmiddle\nbottom\nlatest\n")
                self.assertEqual((Path(cwd) / new.name).read_text(), "not in any version yet\n")
                self.assertTrue((Path(cwd) / "tool.sh").stat().st_mode & 0o100)
        self.write("claude", "shared.txt", "TOP\nmiddle\nbottom\nlatest\n")
        with wt.writer(self.store, self.repo, self.ids["codex"], "codex") as (cwd, _):
            (Path(cwd) / "shared.txt").write_text("top\nmiddle\nbottom\nLATEST\n")
            (Path(cwd) / new.name).unlink()
            (Path(cwd) / "photo.bin").write_bytes(bytes(range(256)) * 9)
        # Only the version's own changes are shown, not what the person had already done.
        self.assertEqual(self.review("claude")["files"], [{"status": "M", "path": "shared.txt"}])
        self.assertEqual(self.decide("claude", "merge")["status"], "merged")
        self.assertEqual(page.read_text(), "TOP\nmiddle\nbottom\nlatest\n")
        # Choosing a second one combines them, on top of anything typed in between.
        (self.repo / "note.txt").write_text("typed later")
        self.assertEqual(self.decide("codex", "merge")["status"], "merged")
        self.assertEqual(page.read_text(), "TOP\nmiddle\nbottom\nLATEST\n")
        self.assertFalse(new.exists())
        self.assertEqual((self.repo / "photo.bin").read_bytes(), bytes(range(256)) * 9)
        self.assertEqual((self.repo / "note.txt").read_text(), "typed later")
        # Nothing was committed or staged for the person, and no copy of their folder joined the history.
        self.assertEqual(self.person_state(), before[0])
        self.assertEqual(self.git("log", "--format=%s"), "Initial project snapshot")
        self.assert_cleaned()

    def test_one_edit_before_everyone_makes_a_version(self):
        # The everyday order that used to stop at "Your local changes would be overwritten by merge".
        (self.repo / "shared.txt").write_text("original\nadded by one agent\n")
        self.start_again(claude="c" * 16, codex="d" * 16)
        self.write("claude", "shared.txt", "better\nadded by one agent\n")
        self.assertEqual(self.decide("claude", "merge")["status"], "merged")
        self.assertEqual((self.repo / "shared.txt").read_text(), "better\nadded by one agent\n")
        self.assertEqual(self.decide("claude", "merge")["status"], "merged")  # a second click changes nothing
        self.assertEqual((self.repo / "shared.txt").read_text(), "better\nadded by one agent\n")

    def test_unstaged_edits_after_a_clean_start_keep_the_branch_unchanged(self):
        note = self.repo / "notes.txt"
        note.write_text("first draft\n")
        self.git("add", "notes.txt")
        self.git("commit", "-m", "add notes")
        self.start_again(claude="c" * 16, codex="d" * 16)
        self.write("claude", "shared.txt", "chosen\n")
        note.write_text("edited while waiting\n")
        before = self.person_state()
        self.assertEqual(self.decide("claude", "merge")["status"], "merged")
        self.assertEqual(self.person_state(), before)
        self.assertEqual(note.read_text(), "edited while waiting\n")
        self.assertEqual((self.repo / "shared.txt").read_text(), "chosen\n")

    def test_new_file_after_a_clean_start_keeps_the_branch_unchanged(self):
        self.write("claude", "shared.txt", "chosen\n")
        note = self.repo / "notes.txt"
        note.write_text("new while waiting\n")
        before = self.person_state()
        self.assertEqual(self.decide("claude", "merge")["status"], "merged")
        self.assertEqual(self.person_state(), before)
        self.assertEqual(note.read_text(), "new while waiting\n")
        self.assertEqual((self.repo / "shared.txt").read_text(), "chosen\n")

    def test_edits_made_while_choosing_survive(self):
        (self.repo / "shared.txt").write_text("one\n2\n3\n4\n5\n6\nseven\n")
        self.start_again(claude="c" * 16, codex="d" * 16)
        self.write("claude", "shared.txt", "ONE\n2\n3\n4\n5\n6\nseven\n")
        (self.repo / "shared.txt").write_text("one\n2\n3\n4\n5\n6\nSEVEN\n")
        self.assertEqual(self.decide("claude", "merge")["status"], "merged")
        self.assertEqual((self.repo / "shared.txt").read_text(), "ONE\n2\n3\n4\n5\n6\nSEVEN\n")
        # And a version chosen after the person committed everything themselves.
        self.write("codex", "shared.txt", "one\n2\n3\nFOUR\n5\n6\nseven\n")
        wt.git(self.repo, "commit", "-am", "saved by hand")
        self.assertEqual(self.decide("codex", "merge")["status"], "merged")
        self.assertEqual((self.repo / "shared.txt").read_text(), "ONE\n2\n3\nFOUR\n5\n6\nSEVEN\n")
        self.assertEqual(self.git("log", "--format=%s"), "saved by hand\nInitial project snapshot")

    def test_a_clash_with_unsaved_work_can_be_sorted_out(self):
        page = self.repo / "shared.txt"
        page.write_text("started\n")
        self.start_again(claude="c" * 16, codex="d" * 16)
        self.write("claude", "shared.txt", "theirs\n")
        page.write_text("mine\n")
        clash = self.decide("claude", "merge")
        self.assertEqual((clash["status"], clash["conflicts"]), ("conflict", ["shared.txt"]))
        self.assertEqual(page.read_text(), "mine\n")
        before, rid = self.person_state(), "e" * 16
        wt.prepare(self.store, self.repo, {"codex": rid}, {"rid": self.ids["claude"], "commit": clash["commit"]})
        with wt.writer(self.store, self.repo, rid, "codex") as (cwd, _):
            text = (Path(cwd) / "shared.txt").read_text()
            self.assertTrue(all(part in text for part in ("<<<<<<<", "mine", "theirs")), text)
            (Path(cwd) / "shared.txt").write_text("mine and theirs\n")
        fixed = wt.review(self.store, self.repo, rid, "info")
        self.assertEqual(wt.review(self.store, self.repo, rid, "merge", commit=fixed["commit"])["status"], "merged")
        self.assertEqual(page.read_text(), "mine and theirs\n")
        self.assertEqual(self.person_state(), before)

    def test_never_replaces_an_ignored_file_or_reads_an_unreadable_one(self):
        with (self.repo / ".git" / "info" / "exclude").open("a") as rules:
            rules.write("\nsecret.txt\n")
        (self.repo / "secret.txt").write_text("keep me")
        locked = self.repo / "locked.txt"
        locked.write_text("not readable")
        locked.chmod(0)
        self.addCleanup(locked.chmod, 0o600)
        (self.repo / "shared.txt").write_text("edited\n")
        self.start_again(claude="c" * 16, codex="d" * 16)
        with wt.writer(self.store, self.repo, self.ids["claude"], "claude") as (cwd, _):
            self.assertFalse((Path(cwd) / "secret.txt").exists())
            (Path(cwd) / "shared.txt").write_text("proposed\n")
            (Path(cwd) / "secret.txt").write_text("from a version")
            wt.git(cwd, "add", "-f", "secret.txt")
        with self.assertRaisesRegex(wt.ReviewError, "同名的檔案：secret.txt"):
            self.decide("claude", "merge")
        self.assertEqual((self.repo / "secret.txt").read_text(), "keep me")
        self.assertEqual((self.repo / "shared.txt").read_text(), "edited\n")
        (self.repo / "secret.txt").rename(self.store / "moved.txt")
        self.assertEqual(self.decide("claude", "merge")["status"], "merged")
        self.assertEqual((self.repo / "shared.txt").read_text(), "proposed\n")

    def test_an_unfinished_merge_stops_before_any_copy_is_made(self):
        for name, text in (("side", "side\n"), (None, "main\n")):
            wt.git(self.repo, "switch", *(["-c", name] if name else ["-"]))
            (self.repo / "shared.txt").write_text(text)
            wt.git(self.repo, "commit", "-am", text)
        wt.git(self.repo, "merge", "side", check=False)
        for agent in self.ids:
            self.decide(agent, "discard")
        with self.assertRaisesRegex(wt.ReviewError, "還沒處理完的衝突"):
            wt.prepare(self.store, self.repo, {"claude": "c" * 16, "codex": "d" * 16})
        self.assertFalse((self.store / "reviews" / ("c" * 16)).exists())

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
            with self.assertRaisesRegex(wt.ReviewError, "被動過"):
                self.review("codex", cancel_unstarted=cancelling)
            self.assertEqual(path.read_text(), "original\n")
            self.assertEqual(wt.value(cwd, "show", ":shared.txt"), "staged edit")
        wt.git(cwd, "restore", "--worktree", "shared.txt")
        self.assertEqual(self.review("codex")["files"], [{"path": "shared.txt", "status": "M"}])

    def test_staged_deletion_with_recreated_path_survives_cleanup(self):
        with wt.writer(self.store, self.repo, self.ids["codex"], "codex") as (cwd, _):
            wt.git(cwd, "update-index", "--force-remove", "--", "shared.txt")
        with self.assertRaisesRegex(wt.ReviewError, "被動過"):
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
                    self.assertIn("還有別的檔案", result["cleanup_error"])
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
