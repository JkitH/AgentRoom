import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))
import hermes_instances as hermes
import hermes_gateway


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
            self.assertEqual(hermes.mounted_cwd(mounts, project, readonly=True), "/code/project")
            with self.assertRaisesRegex(ValueError, "唯讀"):
                hermes.mounted_cwd(mounts, project)
            with self.assertRaisesRegex(ValueError, "看不到"):
                hermes.mounted_cwd(mounts, parent.with_name(parent.name + "-other"))

    def test_worktree_uses_bound_container_and_checks_tools_before_prompt(self):
        mounts = [{"Type": "bind", "Source": "/tmp", "Destination": "/projects", "RW": True}]
        item = {"id": "alpha", "container": "alpha", "profile": "writer", "scoped_writes": True}
        with patch.object(hermes.shutil, "which", return_value="docker"), patch.object(
                hermes, "docker_output", return_value=json.dumps(mounts)):
            _, data = hermes.gateway_command(item, "edit", None, "/tmp/project/tree", {}, worktree=True)
        request = json.loads(data)
        self.assertIn("alpha", request["argv"])
        self.assertIn("HERMES_WRITE_SAFE_ROOT=/projects/project/tree", request["argv"])
        self.assertEqual(request["profile"], "writer")
        for names, allowed in [(["read_file", "write_file"], True), (["read_file", "write_file", "terminal"], False)]:
            replies = [{"id": 1, "result": {"session_id": "new"}},
                       {"id": 3, "result": {"sections": [{"tools": [{"name": n} for n in names]}]}},
                       {"method": "event", "params": {"session_id": "new", "type": "message.complete", "payload": {}}}]
            proc = Mock(stdin=io.StringIO(), stdout=[json.dumps(reply) for reply in replies])
            with patch.object(hermes_gateway, "emit"):
                if allowed:
                    hermes_gateway.exchange(proc, request)
                else:
                    with self.assertRaisesRegex(ValueError, "檔案工具"):
                        hermes_gateway.exchange(proc, request)
            self.assertEqual("prompt.submit" in proc.stdin.getvalue(), allowed)

    def test_readonly_workspace_and_tool_check_for_both_docker_runtimes(self):
        mounts = [{"Type": "bind", "Source": "/tmp", "Destination": "/projects", "RW": False}]
        def output(_docker, args, _env):
            if args[0] == "inspect":
                return json.dumps(mounts)
            return "data" if args[:2] == ["volume", "inspect"] else ""
        for item in [{"container": "bound"}, {"volume": "data", "image": "fixture"}]:
            with self.subTest(item=item), patch.object(hermes.shutil, "which", return_value="docker"), patch.object(
                    hermes, "docker_output", output):
                _, data = hermes.gateway_command({**item, "readonly_tools": True}, "inspect", None, "/tmp/project", {}, readonly=True)
                request = json.loads(data)
                self.assertEqual(request["verify_file_tools"], "analysis")
                if "volume" in item:
                    self.assertIn("type=bind,source=/tmp/project,target=/tmp/project,readonly", request["argv"])
                else:
                    self.assertEqual(request["cwd"], "/projects/project")
                for extra in ([], ["write_file"], ["terminal"]):
                    tools = [{"name": n} for n in ["read_file", "search_files", *extra]]
                    events = [{"id": 1, "result": {"session_id": "new"}},
                              {"id": 3, "result": {"sections": [{"tools": tools}]}},
                              {"method": "event", "params": {"session_id": "new", "type": "message.complete"}}]
                    proc = Mock(stdin=io.StringIO(), stdout=map(json.dumps, events))
                    with patch.object(hermes_gateway, "emit"):
                        if extra:
                            with self.assertRaisesRegex(ValueError, "唯讀"):
                                hermes_gateway.exchange(proc, request)
                        else:
                            hermes_gateway.exchange(proc, request)
                    self.assertEqual("prompt.submit" in proc.stdin.getvalue(), not extra)
