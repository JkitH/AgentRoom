from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))
import antigravity_cli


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
