"""Run with tests/check_mac_bundle.sh against the app copied out of the DMG."""
from pathlib import Path
import shlex
import subprocess
import sys
import unittest

from test_project_locations import ProjectService
from test_worktree_reviews import Worktrees, wt


class BundledWorktrees(ProjectService):
    def test_two_writers_and_recovery_without_system_git(self):
        git = Path(sys.executable).resolve().parents[2] / "Git/bin/git"
        self.assertEqual(Path(wt.GIT), git)
        self.assertTrue(wt.BUNDLED)
        self.assertEqual(Path(wt.value(self.project, "--exec-path")).resolve(), git.parent)
        pid = self.api("projects", {"host": "local", "path": str(self.project)})["project"]["id"]
        base = f"projects/{pid}/"
        self.api(f"agents/refresh?pid={pid}", {})
        self.assertTrue(self.api(base + "repository", {})["committed"])
        ids = self.api(base + "send", {"mode": "worktree", "agents": ["claude", "codex"],
                                      "text": "WORKTREE_TEST"})["message"]["worktrees"]
        self.allow_writers(pid, ids)
        self.wait_done(pid)
        for agent, action in (("claude", "merge"), ("codex", "discard")):
            url = base + "reviews/" + ids[agent]
            review = self.api(url)
            self.assertIn("+" + agent, self.api(url + "?path=" + agent + ".txt")["diff"])
            result = self.api(url, {"action": action, "commit": review["commit"]})
            self.assertTrue(result["cleaned"])
            if action == "discard":
                recovery = shlex.split(result["recovery_command"])
                self.assertEqual(Path(recovery[0]), git)
                subprocess.run(recovery, check=True, cwd=self.home)
                ref = "recovered-" + ids[agent]
                self.assertEqual(wt.value(self.project, "show", ref + ":codex.txt"), "codex")
        self.assertEqual((self.project / "claude.txt").read_text(), "claude")
        self.assertFalse((self.project / "codex.txt").exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
