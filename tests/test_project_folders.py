"""Which hidden folders the machine's owner can open as projects."""
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))
import project_folders as folders


class AllowedFolders(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        patch = mock.patch.object(folders, "HOME", str(self.home))
        patch.start()
        self.addCleanup(patch.stop)
        for name in (".example/project/src", ".example/other", ".ssh/project", ".hermes/secrets/a", ".hermes/skills",
                     ".agentroom-remote/scratch", "Library/x", "work"):
            (self.home / name).mkdir(parents=True)

    def allow(self, *lines):
        (self.home / folders.ALLOWED).write_text("\n".join(lines) + "\n")

    def usable(self, name):
        return folders.project_dir(str(self.home / name)) is not None

    def test_only_the_listed_folder_opens(self):
        self.assertFalse(self.usable(".example/project"))
        self.allow("# mine", "", "  ~/.example/project  ")
        self.assertTrue(self.usable(".example/project"))
        self.assertTrue(self.usable(".example/project/src"))
        for closed in (".example", ".example/other", ".ssh/project"):
            self.assertFalse(self.usable(closed), closed)
        self.assertTrue(self.usable(".hermes/skills"))
        self.assertTrue(self.usable("work"))
        listing = folders.browse(str(self.home / ".example"))
        self.assertEqual([d["name"] for d in listing["dirs"]], ["project"])

    def test_keys_whole_hidden_folders_and_the_gate_stay_closed(self):
        self.allow("~/.ssh/project", ".ssh", ".example", "~/.example/", "~/.example/../.ssh/project", ".hermes/secrets/a",
                   ".agentroom-remote/scratch", "Library/x", "~", "/", "")
        for closed in (".ssh/project", ".ssh", ".example", ".example/project", ".hermes/secrets/a", ".hermes",
                       ".agentroom-remote/scratch", ".agentroom-remote", "Library/x", ""):
            self.assertFalse(self.usable(closed), closed)

    def test_a_link_cannot_borrow_an_allowed_name(self):
        self.allow(".example/link")
        os.symlink(self.home / ".ssh/project", self.home / ".example/link")
        self.assertFalse(self.usable(".example/link"))

    def test_an_unreadable_list_opens_nothing(self):
        (self.home / folders.ALLOWED).write_bytes(b"\xff.example/project\n")
        self.assertFalse(self.usable(".example/project"))


if __name__ == "__main__":
    unittest.main()
