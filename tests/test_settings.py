import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request

ROOT = Path(__file__).resolve().parents[1]


class SettingsAPI(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.home = self.root / "home"
        self.project = self.home / "demo"
        self.project.mkdir(parents=True)
        self.data = self.root / "data"
        self.data.mkdir()
        self.cli = self.root / "cli"
        self.cli.write_text("#!/bin/sh\necho ok\n")
        self.cli.chmod(0o700)
        (self.data / "config.json").write_text(json.dumps({
            "agents": {a: {"bin": str(self.cli)} for a in ("claude", "gemini", "hermes", "codex")},
        }))
        self.srv = None
        self.addCleanup(self.stop_service)
        self.log = (self.root / "service.log").open("w+")
        self.addCleanup(self.log.close)
        self.start_service()

    def start_service(self):
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        self.url = f"http://127.0.0.1:{port}"
        env = dict(os.environ, HOME=str(self.home), AGENTROOM_DATA=str(self.data),
                   AGENTROOM_PORT=str(port), AGENTROOM_HOST="127.0.0.1", PYTHONDONTWRITEBYTECODE="1")
        self.srv = subprocess.Popen([sys.executable, str(ROOT / "server" / "agentroom.py")],
                                    env=env, stdout=self.log, stderr=subprocess.STDOUT)
        for _ in range(100):
            if self.srv.poll() is not None:
                self.fail((self.root / "service.log").read_text())
            try:
                with urllib.request.urlopen(self.url + "/api/health", timeout=1) as r:
                    if r.status == 200:
                        break
            except OSError:
                time.sleep(0.05)
        else:
            self.fail("Service did not start")
        self.token = (self.data / "token").read_text().strip()

    def stop_service(self):
        if self.srv and self.srv.poll() is None:
            self.srv.terminate()
            self.srv.wait(timeout=8)

    def api(self, path, body=None, method=None, headers=None):
        req = urllib.request.Request(
            self.url + "/api/" + path,
            method=method,
            headers={"X-AgentRoom-Token": self.token, "Content-Type": "application/json", **(headers or {})},
            data=json.dumps(body).encode() if body is not None else None,
        )
        with urllib.request.urlopen(req, timeout=5) as r:
            return json.load(r)

    def rejected(self, body):
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self.api("settings", body)
        self.assertEqual(ctx.exception.code, 400)
        return json.load(ctx.exception)["error"]

    def test_characters_have_defaults_can_change_and_never_repeat(self):
        own = {a: a for a in ("claude", "gemini", "hermes", "codex")}
        self.assertEqual(self.api("agents")["faces"], own)

        changed = self.api("settings", {"faces": {"claude": "iris"}})["agents"]["faces"]
        self.assertEqual(changed, {**own, "claude": "iris"})
        self.assertIn("已經有夥伴在用", self.rejected({"faces": {"codex": "iris"}}))
        self.assertIn("已經有夥伴在用", self.rejected({"faces": {"codex": "echo", "hermes": "echo"}}))
        for bad in ({"codex": "nobody"}, {"nobody": "echo"}, {"codex": ["echo"]}, {}, []):
            self.rejected({"faces": bad})
        self.assertEqual(self.api("agents")["faces"], changed)

        # A freed character can be taken, and two companions can trade in one change.
        self.api("settings", {"faces": {"codex": "claude"}})
        traded = self.api("settings", {"faces": {"codex": "iris", "claude": "claude"}})["agents"]["faces"]
        self.assertEqual(traded, {**own, "codex": "iris"})
        self.stop_service()
        self.start_service()
        self.assertEqual(self.api("agents")["faces"], traded)

    def test_custom_companion_gets_a_free_character_and_gives_it_back(self):
        agent = {"id": "cli-helper", "enabled": True, "name": "Helper", "command": str(self.cli), "args": [], "output": "text"}
        self.api("settings", {"faces": {"codex": "echo"}})
        self.api("custom-agents/entries", {"agent": agent})
        faces = self.api("agents")["faces"]
        self.assertEqual(len(set(faces.values())), 5)
        mine = faces["cli-helper"]
        self.assertIn("已經有夥伴在用", self.rejected({"faces": {"claude": mine}}))
        revision = self.api("custom-agents")["rows"][0]["revision"]
        self.api("custom-agents/entries/cli-helper", {"revision": revision}, method="DELETE")
        self.assertNotIn("cli-helper", self.api("agents")["faces"])
        self.assertEqual(self.api("settings", {"faces": {"claude": mine}})["agents"]["faces"]["claude"], mine)

    def test_first_run_until_finished_or_a_project_exists(self):
        self.assertTrue(self.api("projects")["first_run"])
        self.rejected({"onboarded": "yes"})
        self.assertTrue(self.api("settings", {"onboarded": True})["settings"]["onboarded"])
        self.assertFalse(self.api("projects")["first_run"])

    def test_people_who_already_have_projects_skip_the_first_run(self):
        self.api("projects", {"path": str(self.project), "host": "local"})
        self.assertFalse(self.api("projects")["first_run"])

    def test_get_post_persist_and_validation(self):
        initial = self.api("settings")
        self.assertTrue(initial["can_edit_cli"])
        self.assertTrue(initial["agents"]["codex"]["enabled"])
        self.assertEqual(initial["general"]["first_output_seconds"], 120)
        self.assertFalse(initial["general"]["debug_raw"])

        updated = self.api("settings", {
            "names": {"laptop": "Air", "host": "Mini"},
            "agents": {"codex": {"enabled": False, "bin": ""}},
            "general": {
                "first_output_seconds": 180,
                "sync_wait_seconds": 45,
                "context_chars": 30000,
                "per_message_chars": 4500,
                "debug_raw": True,
                "path_map": [["/Users/a/proj", "/Users/b/proj"]],
                "extra_hosts": ["mini.tailnet.ts.net"],
            },
        })
        self.assertFalse(updated["agents"]["agents"]["codex"]["enabled"])
        self.assertEqual(updated["agents"]["agents"]["codex"]["state"], "off")
        self.assertEqual(updated["settings"]["names"], {"laptop": "Air", "host": "Mini"})
        self.assertEqual(updated["settings"]["agents"]["codex"]["bin"], "codex")
        self.assertEqual(updated["settings"]["general"]["first_output_seconds"], 180)
        self.assertTrue(updated["settings"]["general"]["debug_raw"])
        self.assertEqual(updated["settings"]["general"]["path_map"], [["/Users/a/proj", "/Users/b/proj"]])
        self.assertEqual(updated["settings"]["general"]["extra_hosts"], ["mini.tailnet.ts.net"])

        # Disabled agent cannot be sent a turn
        pr = self.api("projects", {"path": str(self.project), "host": "local"})["project"]
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self.api(f"projects/{pr['id']}/send", {"agent": "codex", "text": "hello"})
        self.assertEqual(ctx.exception.code, 409)

        # Validation rejects out-of-range or malformed values
        for bad in (
            {"general": {"first_output_seconds": 5}},
            {"general": {"debug_raw": "yes"}},
            {"agents": {"claude": {"bin": "bad\nbin"}}},
            {"general": {"extra_hosts": ["bad host/path"]}},
        ):
            with self.assertRaises(urllib.error.HTTPError) as err:
                self.api("settings", bad)
            self.assertEqual(err.exception.code, 400)

        # Persists across service restart
        self.stop_service()
        self.start_service()
        reloaded = self.api("settings")
        self.assertFalse(reloaded["agents"]["codex"]["enabled"])
        self.assertEqual(reloaded["names"], {"laptop": "Air", "host": "Mini"})
        self.assertEqual(reloaded["general"]["first_output_seconds"], 180)
        self.assertTrue(reloaded["general"]["debug_raw"])

    def test_cli_path_update_requires_local_authorization_for_entire_patch(self):
        self.api("settings", {"general": {"extra_hosts": ["device.local"]}})
        remote = {"Host": "device.local:" + self.url.rsplit(":", 1)[1]}
        self.assertFalse(self.api("settings", headers=remote)["can_edit_cli"])
        saved = self.api("settings", {"names": {"laptop": "Air"}}, headers=remote)["settings"]
        self.assertEqual(saved["names"]["laptop"], "Air")
        self.assertFalse(saved["can_edit_cli"])
        before = (self.data / "config.json").read_bytes()
        patch = {"names": {"laptop": "unapplied"}, "agents": {"codex": {"enabled": False, "bin": ""}}}
        for route, headers in [("settings", remote), ("settings", {"Origin": "http://other.invalid"}),
                               ("settings", {"X-Forwarded-For": "192.0.2.1"}),
                               ("settings?t=" + self.token, {"X-AgentRoom-Token": ""})]:
            with self.subTest(headers=list(headers)), self.assertRaises(urllib.error.HTTPError) as err:
                self.api(route, patch, headers=headers)
            self.assertEqual(err.exception.code, 403)
            self.assertEqual((self.data / "config.json").read_bytes(), before)
        saved = self.api("settings", patch)["settings"]
        self.assertTrue(saved["can_edit_cli"])
        self.assertEqual(saved["agents"]["codex"]["bin"], "codex")


if __name__ == "__main__":
    unittest.main()
