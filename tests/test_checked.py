"""When a reply may say its work was tested, and when it has to stay quiet."""
import json
from pathlib import Path
import sys
import tempfile
import unittest

from test_project_locations import ROOT

sys.path.insert(0, str(ROOT / "server"))
from adapters import Acc, claude_parse, codex_parse
import checked
import danger


def tested(command):
    return any(checked.is_test(danger.strip(c.words)[0]) for c in checked.Checked.unwrap(command))


class CheckedTests(unittest.TestCase):
    def run_of(self, *steps):
        """Steps are a file name, or a command with its exit code and what it printed."""
        seen = checked.Checked()
        for step in steps:
            seen.edited(step) if isinstance(step, str) else seen.ran(*step)
        return seen

    def state(self, *steps):
        return (self.run_of(*steps).verdict() or {}).get("state")

    def test_what_counts_as_a_test(self):
        for line in ("npm test", "npm run test:unit", "pnpm test -- --run", "yarn test", "npx vitest run", "cd web && npx jest a.test.js", "pytest -q", "CI=1 pytest",
                     "python3 -m unittest test_a", "python manage.py test", "go test ./...", "cargo test", "swift test", "make test", "./gradlew test",
                     "xcodebuild -scheme A test", "bundle exec rspec", "uv run pytest", "node --test", "./run_tests.sh", "bash tests/test.sh",
                     "/bin/zsh -lc 'npm test'", "time npm test", "deno test", "npx playwright test"):
            with self.subTest(line):
                self.assertTrue(tested(line))
        for line in ("npm run build", "npm install vitest", "pytest --collect-only", "echo npm test", "grep -r test .", "cat test.py", "git commit -m 'npm test'",
                     "ls tests", "python3 server.py", "npm run", "make", "go build", "jest --version"):
            with self.subTest(line):
                self.assertFalse(tested(line))

    def test_no_tests_and_checks_are_not_passes(self):
        for cmd, output in (("python3 -m unittest discover", "Ran 0 tests in 0.000s\nOK"),
                            ("go test ./...", "? demo [no test files]"),
                            ("go test -run Missing ./...", "ok demo 0.002s [no tests to run]"),
                            ("mocha", "0 passing (1ms)"),
                            ("npm test", "No tests found, exiting with code 0"),
                            ("npm run check", "> tsc --noEmit"), ("make check", "lint ok"),
                            ("pytest && rm old.py", "2 passed in 0.2s")):
            with self.subTest(cmd):
                self.assertIsNone(self.state("a.py", (cmd, 0, output)))
        self.assertEqual(self.state("go.mod", ("go test ./...", 0, "? lib [no test files]\nok example/app 0.1s")), "passed")

    def test_the_last_change_decides(self):
        good, bad = ("npm test", 0, "Tests  12 passed (12)"), ("npm test", 1, "Tests  1 failed | 11 passed (12)")
        self.assertEqual(self.run_of("a.js", good).verdict(), {"state": "passed", "changed": True, "count": 12})
        self.assertEqual(self.run_of(good).verdict(), {"state": "passed", "changed": False, "count": 12})
        self.assertEqual(self.state("a.js", bad), "failed")
        self.assertEqual(self.state("a.js", bad, "a.js", good), "passed")
        self.assertEqual(self.state("a.js", good, "a.js"), "stale")
        self.assertEqual(self.state("a.js", bad, "a.js"), "stale")
        self.assertIsNone(self.state("a.js"))
        for quiet in ("git add . && git commit -m x", "git status", "ls", "npm run build", "cat a.js > /tmp/x", "npm run lint"):
            with self.subTest(quiet):
                self.assertEqual(self.state("a.js", good, (quiet, 0, "")), "passed")
        for murky in ("sed -i '' s/a/b/ a.js", "python3 fix.py", "echo x >> a.js", "git checkout main", "npx eslint --fix .", "mv a b", "npx prettier --write ."):
            with self.subTest(murky):
                self.assertIsNone(self.state("a.js", good, (murky, 0, "")))

    def test_a_result_that_says_nothing(self):
        # tail ends well whatever the tests did, so only their own words count.
        self.assertIsNone(self.state("a.py", ("pytest | tail -3", 0, "something")))
        self.assertEqual(self.state("a.py", ("pytest 2>&1 | tail -3", 0, "== 1 failed, 4 passed in 0.2s ==")), "failed")
        self.assertEqual(self.run_of(("npm test 2>&1 | tail -3", 0, "Tests:  8 passed, 8 total\n")).verdict()["count"], 8)
        self.assertIsNone(self.state("a.py", ("pytest || true", 0, "")))
        self.assertIsNone(self.state("a.py", ("pytest; echo done", 0, "done")))
        self.assertIsNone(self.state("a.py", ("npm run build && npm test", 2, "build broke")))
        # The first of two can fail without a word when the second decides how the command ends.
        self.assertIsNone(self.state("a.py", ("pytest a > log; pytest b", 0, "3 passed in 0.1s")))
        self.assertIsNone(self.state("a.py", ("pytest a | tail -1; pytest b", 0, "3 passed in 0.1s")))
        self.assertEqual(self.state("a.py", ("pytest a && pytest b", 0, "")), "passed")
        for loop in ("for t in a b; do pytest $t; done", "if pytest; then echo ok; fi", "! pytest", "true || pytest", "sleep 9 & pytest | tail"):
            with self.subTest(loop):
                self.assertIsNone(self.state("a.py", ("pytest", 0, ""), (loop, 0, "")))
        self.assertIsNone(self.state("a.py", ("pytest", None, "")))
        self.assertEqual(self.state("a.py", ("cd x && pytest", 1, "")), "failed")
        self.assertEqual(self.state("a.py", ("pytest && git commit -m x", 0, "")), "passed")
        self.assertIsNone(self.state("a.py", ("pytest && sed -i '' s/a/b/ a.py", 0, "")))
        self.assertEqual(self.state("a.py", ("pytest", 0, "warning: 2 errors were ignored in the log")), "passed")

    def test_stuck_on_the_same_thing(self):
        told, seen = [], checked.Checked()
        seen.on_stuck = told.append
        bad = lambda text, code=1: seen.ran("npm run build", code, text)
        bad("Error in a.js (12:01:07)")
        bad("Error in a.js (12:03:55)")
        self.assertEqual(told, [])
        seen.ran("ls", 0, "a.js")
        bad("Error in a.js (12:09:40)")
        bad("Error in a.js (12:10:02)")
        self.assertEqual(told, [3, 4])
        bad("Error in b.js")  # it moved on to another problem
        self.assertEqual(told, [3, 4, 0])
        for _ in range(2):
            bad("Error in b.js")
        bad("", 0)
        self.assertEqual(told, [3, 4, 0, 3, 0])
        for _ in range(5):
            seen.ran("grep x a.js", 1, "")  # nothing found is an answer
            seen.ran("sleep 9", None, "")
        self.assertEqual(seen.stuck, 0)

    def claude(self, *events):
        acc = Acc(lambda *_: None, lambda *_: None)
        for n, (name, given, result, error) in enumerate(events):
            claude_parse({"type": "assistant", "message": {"content": [{"type": "tool_use", "id": f"t{n}", "name": name, "input": given}]}}, acc)
            claude_parse({"type": "user", "tool_use_result": result, "message": {"content": [
                {"type": "tool_result", "tool_use_id": f"t{n}", "is_error": error, "content": result if isinstance(result, str) else ""}]}}, acc)
        return acc.checked.verdict()

    def test_claude(self):
        edit = ("Edit", {"file_path": "/p/a.py"}, {"filePath": "/p/a.py"}, False)
        ran = lambda out, **more: {"stdout": out, "stderr": "", "interrupted": False, **more}
        test = {"command": "python3 -m pytest"}
        self.assertEqual(self.claude(edit, ("Bash", test, ran("===== 5 passed in 0.1s ====="), False)), {"state": "passed", "changed": True, "count": 5})
        self.assertEqual(self.claude(edit, ("Bash", test, "Error: Exit code 1\n1 failed", True))["state"], "failed")
        self.assertEqual(self.claude(("Bash", test, ran("ok"), False), edit)["state"], "stale")
        self.assertIsNone(self.claude(edit, ("Bash", test, ran("", backgroundTaskId="b"), False)))
        self.assertIsNone(self.claude(edit, ("Bash", test, ran("", interrupted=True), False)))
        # Looking around changes nothing. A helper, or a tool nobody here knows, may have.
        good = ("Bash", test, ran("5 passed in 0.1s"), False)
        for name, state in (("Read", "passed"), ("Grep", "passed"), ("TodoWrite", "passed"), ("Agent", None), ("mcp__files__write", None)):
            with self.subTest(name):
                self.assertEqual((self.claude(edit, good, (name, {}, {}, False)) or {}).get("state"), state)
        # A change nobody agreed to never happened.
        refused = ("Edit", {"file_path": "/p/a.py"}, "User rejected", True)
        self.assertEqual(self.claude(("Bash", test, ran("ok"), False), refused), {"state": "passed", "changed": False})

    def test_codex_without_the_app_server(self):
        def of(*items):
            acc = Acc(lambda *_: None, lambda *_: None)
            for n, item in enumerate(items):
                for kind in ("item.started", "item.completed"):
                    codex_parse({"type": kind, "item": {"id": str(n), "status": "completed", **item}}, acc)
            return (acc.checked.verdict() or {}).get("state")
        edit = {"type": "file_change", "changes": [{"path": "a.py"}]}
        test = {"type": "command_execution", "command": "/bin/zsh -lc 'pytest -q'", "exit_code": 0, "aggregated_output": "5 passed in 0.1s"}
        self.assertEqual(of(edit, test), "passed")
        self.assertEqual(of(edit, test, edit), "stale")
        self.assertEqual(of(edit, {**test, "exit_code": 1, "status": "failed"}), "failed")
        self.assertIsNone(of(edit, test, {"type": "mcp_tool_call", "tool": "x"}))

    def test_nothing_is_asked_of_a_folder_without_tests(self):
        with tempfile.TemporaryDirectory() as folder:
            seen, notes = self.run_of("src/a.js"), self.run_of("a.md")
            self.assertIsNone(seen.verdict(folder))
            (Path(folder) / "package.json").write_text(json.dumps({"scripts": {"test": 'echo "Error: no test specified" && exit 1'}}))
            self.assertIsNone(seen.verdict(folder))
            (Path(folder) / "package.json").write_text(json.dumps({"scripts": {"test": "vitest"}}))
            self.assertEqual(seen.verdict(folder), {"state": "none", "changed": True})
            self.assertIsNone(notes.verdict(folder))
            self.assertIsNone(seen.verdict())  # the folder is on another computer
            self.assertEqual(self.run_of(str(Path(folder) / "a.js")).verdict(folder)["state"], "none")
            # Files elsewhere, and anything it may have checked in a way of its own.
            for quiet in (["/p/a.js"], [".design/a.js"], ["a.js", ("python3 try.py", 0, "")], ["a.js", ("./all.sh", 0, "")],
                          ["a.js", ("node --check a.js", 0, "")], ["a.js", ("npm run verify", 0, "")]):
                with self.subTest(quiet):
                    self.assertIsNone(self.run_of(*quiet).verdict(folder))
            self.assertEqual(self.run_of("a.js", ("npm run build && git diff", 0, "")).verdict(folder)["state"], "none")
            (Path(folder) / "package.json").write_text("[]")
            self.assertIsNone(seen.verdict(folder))
            (Path(folder) / "tests").mkdir()
            (Path(folder) / "tests/test_a.py").touch()
            self.assertEqual(seen.verdict(folder)["state"], "none")
            seen.elsewhere()
            self.assertIsNone(seen.verdict(folder))


if __name__ == "__main__":
    unittest.main()
