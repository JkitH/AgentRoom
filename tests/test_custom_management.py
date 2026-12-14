"""Settings edits, draft runs and normal chat share a CLI implementation, not history."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import time
import urllib.error
import urllib.request
import uuid

from test_custom_agents import cli
from test_project_locations import ProjectService, ROOT


class CustomManagement(ProjectService):
    base = "custom-agents"
    script = str(ROOT / "examples/custom_agents/demo_text.py")

    def catalog(self):
        return self.api(self.base)

    def add(self, agent):
        rows = self.api(self.base + "/entries", {"agent": agent})["rows"]
        return next(row for row in rows if row["agent"]["id"] == agent["id"])

    def edit(self, row, **changes):
        key = row["agent"]["id"]
        result = self.api(f"{self.base}/entries/{key}", {"agent": dict(row["agent"], **changes),
                                                        "revision": row["revision"]})
        return next(r for r in result["rows"] if r["agent"]["id"] == key)

    def rejected(self, code, fn, *args, **kwargs):
        with self.assertRaises(urllib.error.HTTPError) as err:
            fn(*args, **kwargs)
        self.assertEqual(err.exception.code, code)
        return json.load(err.exception)["error"]

    def test_live_edits_preserve_identity_and_history(self):
        self.cfg["custom_agents"] = [dict(cli("old", "text", "-u", self.script, "1"), extension={"v": 1})]
        self.cfg["future_setting"] = [42]
        self.configure()
        row, = self.catalog()["rows"]
        self.assertTrue(row["agent"]["enabled"])
        pid = self.api("projects", {"host": "local", "path": str(self.project)})["project"]["id"]
        route = f"projects/{pid}/send"
        body = {"agent": "old", "text": "first"}
        self.api(route, body)
        for _ in range(100):
            if self.api(f"projects/{pid}/messages")["running"]["text"]:
                break
            time.sleep(.01)
        row = self.edit(row, name="改名", args=["-c", "print('new')"], enabled=False)
        self.assertNotIn("old", self.api("agents?pid=" + pid)["order"])
        reply = self.wait_done(pid)
        self.assertIn("first", reply["text"])
        self.assertEqual(reply["instance_name"], "Python old")
        self.assertIn("停用", self.rejected(409, self.api, route, body))
        row = self.edit(row, enabled=True)
        self.assertEqual(self.api("agents?pid=" + pid)["agents"]["old"]["name"], "改名")
        self.rejected(400, self.api, route, dict(body, command="other", args=[]))
        self.api(route, body)
        self.assertEqual(self.wait_done(pid)["text"], "new\n")
        self.stop_service()
        self.start_service()
        self.assertEqual(self.catalog()["rows"][0], row)
        cfg = json.loads((self.data / "config.json").read_text())
        self.assertEqual(cfg["future_setting"], [42])
        self.assertEqual(cfg["custom_agents"][0]["extension"], {"v": 1})
        self.api(self.base + "/entries/old", {"revision": row["revision"]}, "DELETE")
        self.assertEqual(self.catalog()["rows"], [])
        self.rejected(400, self.api, route, body)
        history = self.api(f"projects/{pid}/messages")["messages"]
        self.assertEqual([m["instance_name"] for m in history], ["Python old"] * 2 + ["改名"] * 2)

    def test_validation_atomicity_and_concurrent_updates(self):
        entry = cli("one", "text", "-V")
        self.cfg["unknown"] = 13
        self.configure()
        with ThreadPoolExecutor(3) as pool:
            first = pool.submit(self.add, entry)
            second = pool.submit(self.add, dict(entry, id="two"))
            settings = pool.submit(self.api, "names", {"laptop": "B3"})
            row = first.result()
            second.result()
            settings.result()
        self.assertEqual({r["agent"]["id"] for r in self.catalog()["rows"]}, {"one", "two"})
        self.rejected(409, self.add, dict(entry, id="ONE"))
        for field, value in [("id", "Codex"), ("id", "x/y"), ("args", "--one"),
                             ("args", [None]), ("args", ["bad\0"]), ("name", ""), ("command", []),
                             ("output", "JSON"), ("enabled", 1)]:
            with self.subTest(field=field, value=value):
                self.rejected(400, self.add, dict(entry, **{field: value}))
        self.rejected(400, self.edit, row, id="three")
        updated = self.edit(row, name="New")
        self.rejected(409, self.edit, row, name="stale")
        self.rejected(409, self.api, self.base + "/entries/one", {"revision": row["revision"]}, "DELETE")
        path = self.data / "config.json"
        before = path.read_bytes()
        self.assertEqual(json.loads(before)["names"]["laptop"], "B3")
        self.assertEqual(json.loads(before)["unknown"], 13)
        path.with_suffix(".json.tmp").mkdir()
        self.rejected(409, self.edit, updated, enabled=False)
        self.assertEqual(before, path.read_bytes())
        self.assertTrue(next(r for r in self.catalog()["rows"] if r["agent"]["id"] == "one")["agent"]["enabled"])
        path.write_bytes(b'{"custom_agents": [}')
        self.assertIn("config.json", self.catalog()["errors"][0])
        self.rejected(409, self.add, entry)
        self.assertEqual(path.read_bytes(), b'{"custom_agents": [}')

    def test_check_only_and_local_authorization(self):
        marker = self.root / "ran"
        command = self.root / "有 空格 $cli"
        command.write_text(f'#!/bin/sh\ntouch "{marker}"\n')
        check = self.base + "/check"
        result = self.api(check, {"command": str(command)})
        self.assertFalse(result["available"])
        self.assertIn("權限", result["hint"])
        command.chmod(0o700)
        self.assertEqual(self.api(check, {"command": str(command)})["path"], str(command))
        self.assertFalse(marker.exists())
        self.assertTrue(os.access(self.api(check, {"command": "python3"})["path"], os.X_OK))
        self.assertFalse(self.api(check, {"command": "/missing/cli"})["available"])
        req = urllib.request.Request(self.url + "/api/" + check, data=b'{"command":"python3"}')
        self.rejected(401, urllib.request.urlopen, req)
        req.add_header("X-AgentRoom-Token", self.token)
        req.add_header("Origin", "http://other.invalid")
        self.rejected(403, urllib.request.urlopen, req)
        req = urllib.request.Request(self.url + "/api/custom-agents?t=" + self.token)
        self.rejected(403, urllib.request.urlopen, req)
        self.cfg["extra_hosts"] = ["device.local"]
        self.configure()
        port = self.url.rsplit(":", 1)[1]
        req = urllib.request.Request(self.url + "/api/custom-agents", headers={
            "Host": "device.local:" + port, "X-AgentRoom-Token": self.token})
        self.rejected(403, urllib.request.urlopen, req)

    def start_test(self, agent, project=None, **options):
        key = uuid.uuid4().hex
        cwd = project["path"] if project else self.catalog()["temp_prefix"] + key
        body = {"test_id": key, "text": "草稿測試", "agent": agent, "cwd": cwd,
                "project_id": project["id"] if project else None, **options}
        self.api(self.base + "/tests", body)
        return self.base + "/tests/" + key, cwd

    def wait_test(self, url, partial=False):
        for _ in range(300):
            state = self.api(url)
            if state["status"] not in ("running", "stopping") or (partial and state["output"]):
                return state
            time.sleep(.02)
        self.fail("Test process did not respond")

    def test_draft_protocols_stop_and_isolation(self):
        self.cfg["debug_raw"] = True
        self.configure()
        project = self.api("projects", {"host": "local", "path": str(self.project)})["project"]
        room = self.data / "rooms" / project["id"]
        entry = cli("draft", "text", "-u", self.script, "15")
        url, cwd = self.start_test(entry)
        partial = self.wait_test(url, partial=True)
        self.assertEqual(partial["status"], "running")
        self.assertIn(cwd, partial["output"])
        self.api(url, {}, "DELETE")
        self.assertEqual(self.wait_test(url)["status"], "stopped")
        self.assertFalse(Path(cwd).exists())
        events = str(ROOT / "examples/custom_agents/demo_events.py")
        url, _ = self.start_test(cli("draft", "jsonl", "-u", events, "0"), project)
        result = self.wait_test(url)
        self.assertEqual(result["status"], "success")
        self.assertEqual(result["output"], f"cwd = {self.project}\n第一段\n第二段\n草稿測試")
        self.assertEqual(self.api(url + "?offset=" + str(result["offset"]))["output"], "")
        url, _ = self.start_test(cli("draft", "jsonl", "-c", "print('{\"type\":\"error\",\"message\":\"demo error\"}')"))
        self.assertEqual(self.wait_test(url)["error"], "demo error")
        self.assertEqual(self.api(f"projects/{project['id']}/messages")["messages"], [])
        self.assertFalse((room / "raw").exists())
        self.assertEqual(self.catalog()["rows"], [])
        self.rejected(400, self.api, self.base + "/tests", {"test_id": uuid.uuid4().hex, "agent": entry,
                      "text": "check", "cwd": str(self.project), "project_id": "unknown"})

    def test_shutdown_reaps_draft_without_creating_room(self):
        entry = cli("draft", "text", "-uc", "import os,time; print(os.getpid()); time.sleep(60)")
        url, cwd = self.start_test(entry)
        child = int(self.wait_test(url, partial=True)["output"])
        self.stop_service()
        with self.assertRaises(ProcessLookupError):
            os.kill(child, 0)
        self.assertFalse(Path(cwd).exists())
        self.assertFalse((self.data / "rooms").exists())

    def test_test_from_saved_editor_requires_its_current_revision(self):
        agent = cli("saved", "text", "-c", "print('saved')")
        row = self.add(agent)
        draft = dict(agent, args=["-c", "print('unsaved')"])
        url, _ = self.start_test(draft, revision=row["revision"])
        self.assertEqual(self.wait_test(url)["output"], "unsaved\n")
        edited = self.edit(row, name="New name")
        self.rejected(409, self.start_test, draft, revision=row["revision"])
        self.api(self.base + "/entries/saved", {"revision": edited["revision"]}, "DELETE")
        self.rejected(409, self.start_test, draft, revision=edited["revision"])
        self.assertEqual(self.catalog()["running"], [])
        url, _ = self.start_test(dict(draft, id="brand-new"))
        self.assertEqual(self.wait_test(url)["output"], "unsaved\n")
        self.assertEqual(self.catalog()["rows"], [])

    def test_draft_tests_observe_saved_disable_until_reenabled(self):
        agent = cli("Example", "text", "-c", "print('saved')")
        self.cfg["custom_agents"] = [agent]  # Legacy, enabled by default.
        self.configure()
        row, = self.catalog()["rows"]
        project = self.api("projects", {"host": "local", "path": str(self.project)})["project"]
        # Finish this already-admitted test only after the disable has been saved.
        wait = ("from pathlib import Path\nimport time\nprint('ready', flush=True)\n"
                "while not Path('finish').exists(): time.sleep(.02)\nprint('finished')")
        url, _ = self.start_test(dict(agent, args=["-c", wait]), project)
        try:
            self.assertIn("ready", self.wait_test(url, partial=True)["output"])
            row = self.edit(row, enabled=False)
            for draft in (row["agent"], agent, dict(agent, id="example", enabled=True)):
                self.assertIn("停用", self.rejected(409, self.start_test, draft))
        finally:
            (self.project / "finish").touch()
        self.assertEqual(self.wait_test(url)["status"], "success")
        self.edit(row, enabled=True)
        self.rejected(409, self.start_test, dict(agent, enabled=False))
        url, _ = self.start_test(dict(agent, args=["-c", "print('draft')"]))
        self.assertEqual(self.wait_test(url)["output"], "draft\n")
        self.assertEqual(self.catalog()["rows"][0]["agent"]["args"], agent["args"])
