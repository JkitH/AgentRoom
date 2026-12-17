from contextlib import nullcontext
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))
import antigravity_cli


class ReadOnlySnapshot(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "project"
        self.root.mkdir()

    def prompt(self):
        flag, prompt = antigravity_cli.prompt_args("What could we improve?", self.root, readonly=True)
        self.assertEqual(flag, "-p")
        self.assertTrue(prompt.endswith("What could we improve?"))
        return prompt

    def test_empty_is_distinct_from_filtered_or_unreadable(self):
        self.assertIn("No files in this project", self.prompt())
        with patch.object(antigravity_cli.os, "scandir", side_effect=PermissionError):
            self.assertIn("Partial list", self.prompt())
        (self.root / ".env").touch()
        self.assertIn("Partial list", self.prompt())

    def test_only_relative_regular_file_names(self):
        outside = self.root.parent / "outside"
        outside.mkdir()
        (outside / "private.txt").touch()
        (self.root / "escape").symlink_to(outside)
        (self.root / "link").symlink_to(outside / "private.txt")
        for name in [".env", ".git/HEAD", "node_modules/lib/x.js", "credentials.json", "Auth.json",
                     "client.pem", "newline\nname", 'src/名字 "test".py']:
            file = self.root / name
            file.parent.mkdir(exist_ok=True, parents=True)
            file.write_text("private content")
        prompt = self.prompt()
        self.assertNotIn("private content", prompt)
        self.assertNotIn(str(self.root), prompt)
        self.assertEqual(json.loads(prompt.splitlines()[2]), ['src/名字 "test".py'])

    def test_large_list_is_bounded_and_marked_partial(self):
        for i in range(150):
            (self.root / (str(i) + "a" * 80 + ".py")).touch()
        prompt = self.prompt()
        self.assertIn("Partial list", prompt)
        self.assertLessEqual(len(prompt.splitlines()[2].encode()), 6000)

    def test_leading_ignored_files_do_not_hide_source(self):
        entries = [SimpleNamespace(name=f"._{i}") for i in range(513)]
        entries.append(SimpleNamespace(name="app.py", is_file=lambda follow_symlinks: True))
        with patch.object(os, "scandir", return_value=nullcontext(iter(entries))):
            self.assertEqual(antigravity_cli._project_files(self.root), (["app.py"], True))

    def test_raw_scan_stops_after_one_lookahead_even_when_everything_is_filtered(self):
        entries = iter(SimpleNamespace(name=f"._{i}") for i in range(10))
        with patch.object(os, "scandir", return_value=nullcontext(entries)), \
                patch.object(antigravity_cli, "_MAX_ENTRIES", 3):
            self.assertEqual(antigravity_cli._project_files(self.root), ([], True))
            self.assertEqual(next(entries).name, "._4")

    def test_large_directory_cannot_use_all_paths_before_its_sibling(self):
        assets = self.root / "assets"
        assets.mkdir()
        (self.root / "src").mkdir()
        (self.root / "src/main.py").touch()
        for i in range(130):
            (assets / str(i)).touch()
        paths, partial = antigravity_cli._project_files(self.root)
        self.assertTrue(partial)
        self.assertEqual(len(paths), 128)
        self.assertEqual(paths[:2], ["assets/0", "src/main.py"])
        assets.rename(self.root / "sub")
        assets.mkdir()
        (self.root / "sub").rename(assets / "sub")
        paths, _ = antigravity_cli._project_files(self.root)
        self.assertEqual(paths[0], "src/main.py")

    def test_byte_limit_stops_across_directories(self):
        for path in ("a/long_name.py", "b/x"):
            (self.root / path).parent.mkdir()
            (self.root / path).touch()
        with patch.object(antigravity_cli, "_MAX_BYTES", 8):
            self.assertEqual(antigravity_cli._project_files(self.root), ([], True))

    def test_queued_directory_replaced_by_symlink_is_skipped(self):
        outside = self.root.parent / "outside"
        outside.mkdir()
        (outside / "private.txt").touch()
        (self.root / "assets").mkdir()
        (self.root / "src").mkdir()
        (self.root / "src/main.py").touch()
        original_open = os.open

        def replace_on_open(segment, *args, **kwargs):
            if segment == "assets":
                (self.root / segment).rmdir()
                (self.root / segment).symlink_to(outside)
            return original_open(segment, *args, **kwargs)

        with patch.object(os, "open", side_effect=replace_on_open):
            self.assertEqual(antigravity_cli._project_files(self.root), (["src/main.py"], True))
        self.assertTrue((self.root / "assets").is_symlink())

    def test_scan_limits_mark_incomplete_results(self):
        (self.root / "src").mkdir()
        (self.root / "src/main.py").touch()
        (self.root / "README").touch()
        for key, limit in [("_MAX_DEPTH", 0), ("_MAX_ENTRIES", 1), ("_MAX_DIRECTORIES", 1)]:
            with self.subTest(key=key), patch.object(antigravity_cli, key, limit):
                paths, partial = antigravity_cli._project_files(self.root)
                self.assertTrue(partial)
                self.assertNotIn("src/main.py", paths)

    def test_permissions_stay_restricted_and_writers_get_no_snapshot(self):
        flags = antigravity_cli.permission_flags(True, False)
        settings = json.loads(flags[flags.index("--settings") + 1])
        self.assertIs(settings["allowNonWorkspaceAccess"], False)
        permissions = settings["permissions"]
        self.assertEqual(permissions["allow"], ["read_file(*)"])
        self.assertTrue({"command(*)", "write_file(*)", "mcp(*)"}.issubset(permissions["deny"]))
        self.assertEqual(antigravity_cli.prompt_args("write", self.root, readonly=False), ["-p", "write"])

    def test_only_worktree_turns_accept_edits_and_single_agent_requires_acp(self):
        with self.assertRaises(ValueError):
            antigravity_cli.permission_flags(False, False)
        flags = antigravity_cli.permission_flags(False, True)
        self.assertEqual(flags[:3], ["--mode", "accept-edits", "--sandbox"])
        settings = json.loads(flags[flags.index("--settings") + 1])
        self.assertIs(settings["allowNonWorkspaceAccess"], False)
        self.assertEqual(settings["permissions"]["allow"], [])
        self.assertCountEqual(settings["permissions"]["deny"],
                              ["command(*)", "mcp(*)", "download_url(*)", "execute_url(*)"])


class AntigravityStatus(unittest.TestCase):
    def test_desktop_installed_without_cli(self):
        with patch.object(Path, "is_file", lambda p: p == Path("/Applications/Antigravity IDE.app/Contents/Info.plist")):
            self.assertEqual(antigravity_cli.status(None, {})["state"], "cli_missing")
        with patch.object(Path, "is_file", return_value=False):
            self.assertEqual(antigravity_cli.status(None, {})["state"], "missing")

    def test_models_authentication_and_connection_failures(self):
        for code, stdout, stderr, expected in (
            (0, "gemini-test\tTest\n", "", "ok"),
            (1, "", "Please run agy login", "login"),
            (1, "", "connection failed", "error"),
        ):
            with self.subTest(expected=expected), patch.object(subprocess, "run", return_value=subprocess.CompletedProcess(
                    ["agy", "models"], code, stdout, stderr)):
                status = antigravity_cli.status("agy", {})
                self.assertEqual(status["state"], expected)
                if expected == "ok":
                    self.assertEqual(status["model_list"], [["gemini-test", "Test"]])
