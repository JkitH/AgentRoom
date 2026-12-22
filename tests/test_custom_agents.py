"""Exercise configured CLIs through the same room and process lifecycle as the browser."""
import json
import os
import shutil
import time
import urllib.error
from unittest.mock import patch

from test_project_locations import ProjectService, ROOT


def cli(key, output, *args):
    return {"id": key, "name": "Python " + key, "command": "python3", "args": list(args), "output": output}


class CustomAgents(ProjectService):
    def install(self, *entries):
        self.stop_service()
        self.cfg["custom_agents"] = entries
        self.configure()
        self.start_service()

    def open_local(self, path):
        return self.api("projects", {"path": str(path), "host": "local"})["project"]["id"]

    def submit(self, pid, agent, text):
        return self.api(f"projects/{pid}/send", {"agent": agent, "text": text})

    def live_text(self, pid):
        for _ in range(100):
            live = self.api(f"projects/{pid}/messages")["running"]
            if live and live["text"]:
                return live["text"]
            time.sleep(.02)
        self.fail("Expected output before the process exited")

    def pipe_holder_script(self):
        # Keep inherited pipes open through the assertions, even across a service restart.
        hold = self.project / "hold-pipes"
        hold.touch()
        self.addCleanup(hold.unlink, missing_ok=True)
        return "from pathlib import Path\nimport time\nwhile Path('hold-pipes').exists(): time.sleep(.05)"

    def test_invalid_config_survives_restart_and_settings_edits(self):
        self.stop_service()
        path = self.data / "config.json"
        self.cfg["names"] = {"laptop": "My Mac"}
        self.cfg["custom_agents"] = [cli("echo", "text", "-c", "print('ok')")]
        valid = json.dumps(self.cfg, indent=2)
        broken = valid[:-2] + ",\n}"
        with self.assertRaises(json.JSONDecodeError) as syntax:
            json.loads(broken)
        path.write_text(broken)
        self.start_service()
        self.assertEqual(path.read_text(), broken)
        warnings = " ".join(self.api("agents")["custom_agent_errors"])
        self.assertIn("config.json", warnings)
        self.assertIn(f"第 {syntax.exception.lineno} 行，第 {syntax.exception.colno} 欄", warnings)
        for endpoint, update in [("settings", {"names": {"host": "Mini"}}), ("names", {"host": "Mini"})]:
            with self.subTest(endpoint=endpoint), self.assertRaises(urllib.error.HTTPError) as rejected:
                self.api(endpoint, update)
            self.assertEqual(rejected.exception.code, 409)
            self.assertIn("config.json", json.load(rejected.exception)["error"])
            self.assertEqual(path.read_text(), broken)
        self.stop_service()
        path.write_text(valid)
        self.start_service()
        pid = self.open_local(self.project)
        catalog = self.api("agents?pid=" + pid)
        self.assertEqual(catalog["custom_agent_errors"], [])
        self.assertEqual(catalog["names"]["laptop"], "My Mac")
        self.submit(pid, "echo", "go")
        self.assertEqual(self.wait_done(pid)["text"], "ok\n")

    def test_missing_config_is_initialized_at_startup(self):
        self.stop_service()
        path = self.data / "config.json"
        path.unlink()
        self.start_service()
        config = json.loads(path.read_text())
        self.assertEqual(config["custom_agents"], [])
        self.assertEqual(set(config["agents"]), {"claude", "hermes", "gemini", "codex"})
        self.assertEqual(self.api("agents")["custom_agent_errors"], [])

    def test_unicode_line_separators_survive_history_reload(self):
        prompt = "第一段\u2028第二段\u2029第三段\u0085結尾"
        examples = ROOT / "examples/custom_agents"
        self.install(cli("text", "text", "-u", str(examples / "demo_text.py"), "0"),
                     cli("jsonl", "jsonl", "-u", str(examples / "demo_events.py"), "0"))
        pid = self.open_local(self.project)
        for fmt in ("text", "jsonl"):
            self.submit(pid, fmt, prompt)
            self.wait_done(pid)
        self.stop_service()
        self.start_service()
        history = self.api(f"projects/{pid}/messages")["messages"]
        answer = f"cwd = {self.project}\n第一段\n第二段\n{prompt}"
        self.assertEqual([(m["agent"], m["role"], m["text"]) for m in history],
                         [(fmt, role, text) for fmt in ("text", "jsonl")
                          for role, text in [("user", prompt), ("agent", answer)]])

    def test_failed_wrapper_releases_room_with_inherited_output_pipes(self):
        self.cfg["first_output_seconds"] = 1
        # Model a wrapper whose helper outlives it and inherits both output pipes.
        launcher = """
import subprocess, sys
from pathlib import Path
worker = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(12)"])
Path("helper.pid").write_text(str(worker.pid))
# This helper is outside the group. The test releases it after the next turn.
subprocess.Popen([sys.executable, "-c", sys.argv[1]], start_new_session=True)
print("partial", flush=True)
print("wrapper failed", file=sys.stderr, flush=True)
sys.exit(7)
"""
        self.install(cli("wrapper", "text", "-c", launcher, self.pipe_holder_script()),
                     cli("echo", "text", "-c", "import sys; print(sys.stdin.read(), end='')"))
        pid = self.open_local(self.project)
        self.submit(pid, "wrapper", "first")
        reply = self.wait_done(pid, timeout=5)
        self.assertIn("結束碼 7", reply["error"])
        self.assertIn("wrapper failed", reply["error"])
        self.assertEqual(reply["text"], "partial\n")
        self.assertNotIn("stopped", reply)
        with self.assertRaises(ProcessLookupError):
            os.kill(int((self.project / "helper.pid").read_text()), 0)
        self.submit(pid, "echo", "again")
        self.assertEqual(self.wait_done(pid)["text"], "again")

    def test_jsonl_done_releases_room_with_inherited_output_pipes(self):
        launcher = """
import subprocess, sys
subprocess.Popen([sys.executable, "-c", sys.argv[1]], start_new_session=True)
print('{"type":"delta","text":"finished answer"}')
print('{"type":"done"}', flush=True)
"""
        self.install(cli("wrapper", "jsonl", "-c", launcher, self.pipe_holder_script()),
                     cli("echo", "text", "-c", "import sys; print(sys.stdin.read(), end='')"))
        pid = self.open_local(self.project)
        self.submit(pid, "wrapper", "first")
        reply = self.wait_done(pid, timeout=3)
        self.assertEqual(reply["text"], "finished answer")
        self.assertNotIn("error", reply)
        self.assertNotIn("stopped", reply)
        self.submit(pid, "echo", "again")
        self.assertEqual(self.wait_done(pid)["text"], "again")
        history = self.api(f"projects/{pid}/messages")["messages"]
        self.assertEqual([m["text"] for m in history], ["first", "finished answer", "again", "again"])

    def test_configured_demos_stream_in_two_projects(self):
        entries = []
        for key, output in [("text", "text"), ("events", "jsonl")]:
            script = self.root / f"demo '$ {key}.py"
            shutil.copy(ROOT / f"examples/custom_agents/demo_{key}.py", script)
            entries.append(cli(key, output, "-u", str(script), "0.8"))
        self.install(*entries)
        for key in ("text", "events"):
            with self.subTest(key=key):
                project = self.home / ("專案 " + key)
                project.mkdir()
                pid = self.open_local(project)
                catalog = self.api("agents?pid=" + pid)
                self.assertEqual(catalog["order"][-2:], ["text", "events"])
                for eligible in catalog["operations"].values():
                    self.assertFalse({"text", "events"}.intersection(eligible))
                prompt = '  中文\n"引號" $HOME 和 \'$\'  \n'
                self.submit(pid, key, prompt)
                prefix = f"cwd = {project}\n第一段"
                self.assertEqual(self.live_text(pid), prefix)
                reply = self.wait_done(pid)
                self.assertEqual(reply["text"], prefix + "\n第二段\n" + prompt)
                self.assertEqual((reply["agent"], reply["instance_name"]), (key, "Python " + key))
                self.assertNotIn("error", reply)
                self.assertEqual(len(self.api(f"projects/{pid}/messages")["messages"]), 2)

        # A third config entry, with no adapter code. Verify literal argv and split UTF-8 bytes.
        arg = '  "$HOME 文件"  '
        self.install(*entries, cli("third", "text", "-uc",
            "import os,sys,time; b=sys.argv[1].encode(); i=b.index('文'.encode())+1; "
            "os.write(1,b[:i]); time.sleep(.05); os.write(1,b[i:])", arg))
        self.submit(pid, "third", "hello")
        self.assertEqual(self.wait_done(pid)["text"], arg)
        self.assertEqual(self.api(f"projects/{pid}/messages")["messages"][1], reply)

    def test_stop_reaps_child_and_no_automatic_routing(self):
        self.cfg["agents"]["hermes"]["nicknames"] = {"native": "別人"}
        self.install(cli("pause", "text", "-uc", """
import os, signal, sys, time
from pathlib import Path

def cleanup(signum, frame):
    Path("cleanup.ok").touch()
    sys.exit(0)

signal.signal(signal.SIGTERM, cleanup)
prompt = sys.stdin.read()
Path("child.pid").write_text(str(os.getpid()))
print(prompt, end="", flush=True)
if "WAIT" in prompt:
    time.sleep(60)
"""))
        pid = self.open_local(self.project)
        self.submit(pid, "pause", "@別人 WAIT")
        self.assertEqual(self.live_text(pid), "@別人 WAIT")
        child = int((self.project / "child.pid").read_text())
        self.assertTrue(self.api(f"projects/{pid}/stop", {})["was_running"])
        self.assertTrue(self.wait_done(pid)["stopped"])
        self.assertTrue((self.project / "cleanup.ok").is_file())
        with self.assertRaises(ProcessLookupError):
            os.kill(child, 0)
        task = "@Claude\nplease check this assignment"
        self.submit(pid, "pause", task)
        self.assertEqual(self.wait_done(pid)["text"], task)
        history = self.api(f"projects/{pid}/messages")["messages"]
        self.assertEqual([m["agent"] for m in history], ["pause"] * 4)

    def test_reply_language_hint_preserves_custom_stdin(self):
        self.install(cli("probe", "text", "-c",
                         "import os, sys; print(os.getenv('AGENTROOM_REPLY_LANGUAGE', '-'), sys.stdin.read(), end='')"))
        pid = self.open_local(self.project)
        text = "  中文\n"
        for lang, hint in [("en", "en"), ("zh-TW", "-"), ("unexpected", "-")]:
            self.api(f"projects/{pid}/send", {"agent": "probe", "text": text, "ui_language": lang})
            self.assertEqual(self.wait_done(pid)["text"], hint + " " + text)

    def test_cli_inherits_hermes_approval_setting(self):
        pid = self.open_local(self.project)
        probe = cli("env", "text", "-c", "import os; print(os.getenv('HERMES_YOLO_MODE', 'unset'), end='')")
        for value in (None, "0", "1"):
            with self.subTest(value=value), patch.dict(os.environ):
                if value is None:
                    os.environ.pop("HERMES_YOLO_MODE", None)
                else:
                    os.environ["HERMES_YOLO_MODE"] = value
                self.install(probe)
                self.submit(pid, "env", "check")
                self.assertEqual(self.wait_done(pid)["text"], value or "unset")
                self.submit(pid, "hermes", "HERMES_ENV_TEST")
                self.assertEqual(self.wait_done(pid)["text"], "1")

    def test_approval_modes_follow_the_launch_path(self):
        self.cfg["agents"]["hermes"]["remote"] = "test@mini"
        self.install(cli("plain", "text", "-c", "print('plain')"), cli("events", "jsonl"))
        pid = self.open_local(self.project)
        catalog = self.api("agents?pid=" + pid)["agents"]
        rows = self.api("custom-agents")["rows"]
        for row in rows:
            info = catalog[row["agent"]["id"]]["approval"]
            self.assertEqual(row["approval"], info)
            self.assertEqual(info["mode"], "custom_cli")
            self.assertFalse(info["enabled"])
            self.assertEqual(info["decisions"], [])
        self.assertEqual(catalog["hermes"]["approval"]["mode"], "legacy_hermes")
        self.assertEqual(catalog["hermes"]["local"]["approval"], catalog["hermes"]["approval"])
        for agent in ("claude", "codex", "gemini"):
            self.assertEqual(catalog[agent]["approval"]["mode"], "interactive")
            self.assertTrue(catalog[agent]["approval"]["protocol"])
        mixed = self.api("agents")["agents"]
        self.assertEqual(mixed["hermes"]["approval"]["mode"], "ssh")
        self.assertEqual(mixed["hermes"]["local"]["approval"]["mode"], "legacy_hermes")
        self.assertEqual(mixed["claude"]["approval"]["mode"], "interactive")

    def test_stale_approval_mode_stops_before_launch(self):
        pid = self.open_local(self.project)
        route = f"projects/{pid}/"
        body = {"agent": "hermes", "text": "HERMES_ENV_TEST", "expected_approval": "interactive"}
        with self.assertRaises(urllib.error.HTTPError) as rejected:
            self.api(route + "send", body)
        self.assertEqual(rejected.exception.code, 409)
        self.assertIn("問你的方式變了", json.load(rejected.exception)["error"])
        self.assertEqual(self.api(route + "messages")["messages"], [])
        self.api(route + "send", dict(body, expected_approval="legacy_hermes"))
        self.assertEqual(self.wait_done(pid)["text"], "1")

    def test_stop_escalates_for_child_after_group_leader_exits(self):
        # The worker keeps stdout open after SIGTERM ends its parent.
        worker = ("import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); "
                  "print('ready', flush=True); time.sleep(15); print('expired')")
        launcher = ("import subprocess, sys; "
                    "subprocess.run([sys.executable, '-c', sys.argv[1]])")
        self.install(cli("tree", "text", "-c", launcher, worker),
                     cli("echo", "text", "-c", "import sys; print(sys.stdin.read(), end='')"))
        pid = self.open_local(self.project)
        self.submit(pid, "tree", "go")
        self.assertEqual(self.live_text(pid), "ready\n")
        self.assertTrue(self.api(f"projects/{pid}/stop", {})["was_running"])
        reply = self.wait_done(pid, timeout=8)
        self.assertTrue(reply["stopped"])
        self.assertEqual(reply["text"], "ready\n")
        self.submit(pid, "echo", "again")
        self.assertEqual(self.wait_done(pid)["text"], "again")

    def test_shutdown_finishes_stopped_turn_before_restart(self):
        self.install(cli("wait", "text", "-uc",
            "import os, signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); "
            "print(os.getpid(), end='', flush=True); time.sleep(15)"))
        pid = self.open_local(self.project)
        self.submit(pid, "wait", "go")
        child = int(self.live_text(pid))
        self.stop_service()
        self.start_service()
        history = self.api(f"projects/{pid}/messages")["messages"]
        self.assertEqual(len(history), 2)
        self.assertTrue(history[-1]["stopped"])
        with self.assertRaises(ProcessLookupError):
            os.kill(child, 0)

    def test_shutdown_saves_partial_reply_with_detached_pipe_holder(self):
        launcher = """
import signal, subprocess, sys, time
signal.signal(signal.SIGTERM, signal.SIG_IGN)
subprocess.Popen([sys.executable, "-c", sys.argv[1]], start_new_session=True)
print("partial reply", flush=True)
time.sleep(15)
"""
        self.install(cli("wait", "text", "-c", launcher, self.pipe_holder_script()))
        pid = self.open_local(self.project)
        self.submit(pid, "wait", "first")
        self.assertEqual(self.live_text(pid), "partial reply\n")
        self.srv.terminate()
        self.srv.wait(timeout=5)  # One three-second grace period plus time to persist.
        self.start_service()
        room = self.api(f"projects/{pid}/messages")
        self.assertEqual(room["runs"], [])
        self.assertEqual([(m["role"], m["text"]) for m in room["messages"]],
                         [("user", "first"), ("agent", "partial reply\n")])
        reply = room["messages"][1]
        self.assertEqual(reply["agent"], "wait")
        self.assertTrue(reply["stopped"])
        self.assertNotIn("error", reply)

    def test_protocol_and_process_errors_allow_next_turn(self):
        entries = [dict(cli("missing", "text"), command=str(self.root / "no-such-cli")),
                   cli("exit", "text", "-uc", "import sys; print('partial'); sys.exit('diagnostic')"),
                   cli("bad", "jsonl", "-uc", "import time; print('{'); time.sleep(60)"),
                   cli("reported", "jsonl", "-uc", """import time; print('{"type":"error","message":"範例失敗"}'); time.sleep(60)"""),
                   cli("early", "jsonl", "-uc", """print('{"type":"delta","text":"partial"}')"""),
                   cli("late-exit", "jsonl", "-uc", """import sys; print('{"type":"done"}'); sys.exit(7)"""),
                   cli("after-done", "jsonl", "-uc",
                       """print('{"type":"done"}'); print('{"type":"delta","text":"extra"}')"""),
                   cli("ok", "text", "-uc", "import sys; print('diagnostic',file=sys.stderr); print(sys.stdin.read(),end='')")]
        self.install(*entries)
        pid = self.open_local(self.project)
        for key, reason in [("missing", "no-such-cli"), ("exit", "結束碼 1"), ("bad", "JSONL 第 1 行"),
                            ("reported", "範例失敗"), ("early", "缺少 done"), ("late-exit", "結束碼 7"),
                            ("after-done", "出現在 done 之後")]:
            with self.subTest(key=key):
                self.submit(pid, key, "go")
                reply = self.wait_done(pid, timeout=5)
                self.assertIn(reason, reply["error"])
                self.assertNotIn("stopped", reply)
                if key == "exit":
                    self.assertEqual(reply["text"], "partial\n")
                    self.assertIn("diagnostic", reply["error"])
                self.submit(pid, "ok", key)
                self.assertEqual(self.wait_done(pid)["text"], key)

    def test_invalid_entries_and_scope_are_isolated(self):
        self.cfg["agents"]["hermes"]["remote"] = "test@mini"
        touch = cli("local", "text", "-c", "from pathlib import Path; Path('was-run').touch()")
        self.install(touch, cli("dup", "text"), cli("dup", "jsonl"), cli("gemini", "text"),
                     cli("format", "other"), dict(touch, id="args", args="--foo"))
        pid = self.open_local(self.project)
        catalog = self.api("agents?pid=" + pid)
        self.assertEqual(catalog["order"], ["claude", "hermes", "gemini", "codex", "local"])
        warnings = "\n".join(catalog["custom_agent_errors"])
        for index, key in enumerate(["dup", "dup", "gemini", "format", "args"], 1):
            self.assertIn(f"custom_agents[{index}]（'{key}'）", warnings)
        for builtin in ("claude", "hermes", "gemini", "codex"):
            self.submit(pid, builtin, "go")
            self.assertNotIn("error", self.wait_done(pid))
        records = self.api("projects")["projects"]
        remote = {"id": "ssh-room", "name": "SSH", "host": "host", "ssh_target": "test@mini", "path": str(self.mini)}
        (self.data / "projects.json").write_text(json.dumps([*records, remote]))
        self.assertNotIn("local", self.api("agents?pid=ssh-room")["order"])
        for room, body in [("ssh-room", {"agent": "local"}), (pid, {"agents": ["claude", "local"]}),
                           (pid, {"agents": ["local", "codex"], "mode": "worktree"}),
                           (pid, {"agents": ["local", "codex"], "mode": "direct", "writer": "local"}),
                           (pid, {"agent": "local", "mode": "worktree"})]:
            with self.subTest(body=body), self.assertRaises(urllib.error.HTTPError) as rejected:
                self.api(f"projects/{room}/send", dict(body, text="go"))
            self.assertIn(rejected.exception.code, (400, 409))
            if room == "ssh-room":
                self.assertIn("本機專案", json.load(rejected.exception)["error"])
        self.assertEqual(self.api("projects/ssh-room/messages")["messages"], [])
        self.assertEqual(len(self.api(f"projects/{pid}/messages")["messages"]), 8)
        self.assertFalse(any(self.root.rglob("was-run")))
