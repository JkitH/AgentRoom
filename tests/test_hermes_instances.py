import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))
import hermes_instances as hermes


class DockerHermes(unittest.TestCase):
    def test_catalog_distinguishes_containers_and_omits_per_turn_workers(self):
        def row(name, state, turn=""):
            return json.dumps({"name": name, "image": hermes.IMAGE, "state": state, "mounts": "",
                               "turn": turn, "hermes": ""})
        listing = "\n".join([row("writer", "running"), row("reviewer", "exited"), row("worker", "running", "true")])
        def output(_docker, args, _env):
            return listing if args[0] == "ps" else ""
        with patch.object(hermes.shutil, "which", return_value="docker"), patch.object(hermes, "docker_output", output):
            first = hermes.discover({}, {})
            self.assertEqual(first, hermes.discover({}, {}))
        self.assertEqual({item["name"]: item["state"] for item in hermes.public(first)},
                         {"writer": "ok", "reviewer": "off"})

    def test_existing_container_uses_the_closest_writable_project_mount(self):
        with tempfile.TemporaryDirectory() as directory:
            parent = Path(directory).resolve()
            project = parent / "code" / "project"
            project.mkdir(parents=True)
            mounts = [{"Type": "bind", "Source": str(parent), "Destination": "/outer", "RW": True},
                      {"Type": "bind", "Source": str(project.parent), "Destination": "/code", "RW": True}]
            self.assertEqual(hermes.mounted_cwd(mounts, project), "/code/project")
            mounts[1]["RW"] = False
            with self.assertRaisesRegex(ValueError, "唯讀"):
                hermes.mounted_cwd(mounts, project)
            with self.assertRaisesRegex(ValueError, "看不到"):
                hermes.mounted_cwd(mounts, parent.with_name(parent.name + "-other"))
