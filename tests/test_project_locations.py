"""End-to-end project routing tests with disposable rooms, CLI and SSH transport."""
import hashlib
from itertools import combinations
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "server"))
import pairing
from agent_capabilities import GATE_VERSION

# Never consult the developer's installed CLIs, credentials or gate.
for name in [name for name in os.environ if name.startswith("HERMES_")]:
    del os.environ[name]  # A shell started by Hermes names the user's real home.

CLI = '''#!/usr/bin/env python3
import json, os, subprocess, sys, time
from pathlib import Path
def emit(event):
    print(json.dumps(event), flush=True)

def await_release(folder=None):
    for _ in range(200):
        if ((folder or Path.cwd()) / "release").exists():
            return
        time.sleep(.05)
    sys.exit("timed out waiting for release")

if sys.argv[1:] == ["app-server"]:
    thread = "fixture-analysis"
    for line in sys.stdin:
        req = json.loads(line)
        method, params = req["method"], req.get("params", {})
        if method == "initialized":
            continue
        if method == "initialize":
            if req.get("id") == "approval-probe":
                assert params["capabilities"]["requiredHumanApproval"]
                print(json.dumps({"id": req["id"], "result": {}}), flush=True)
                sys.exit(0)
            if params.get("capabilities", {}).get("experimentalApi"):
                from codex_peer import run
                run(req)
                sys.exit(0)
            result = {}
        elif method == "config/read":
            result = {"config":{"mcp_servers":{"demo":{"command":"test"}}}}
        elif method == "thread/start":
            assert params["approvalPolicy"] == "never" and params["ephemeral"]
            writing = params["sandbox"] == "workspace-write"
            assert writing or params["sandbox"] == "read-only"
            assert not params["config"]["mcp_servers"]["demo"]["enabled"]
            result = {"thread":{"id":thread}, "sandbox":{"type":"workspaceWrite" if writing else "readOnly"}, "approvalPolicy":"never"}
        elif method == "turn/start":
            if writing:
                assert "WORKTREE_TEST" in params["input"][0]["text"]
                policy = params["sandboxPolicy"]
                assert policy["writableRoots"] == [str(Path.cwd())]
                assert policy["excludeSlashTmp"] and policy["excludeTmpdirEnvVar"] and not policy["networkAccess"]
                if "HOLD_WRITER" in params["input"][0]["text"]:
                    await_release(Path(__file__).parent)
                Path("codex.txt").write_text("codex")
                if "REVIEW_PAGE" in params["input"][0]["text"]:
                    Path("page.html").write_text('<link rel="stylesheet" href="theme.css"><h1>Review only</h1>' +
                        '<script>document.body.innerHTML="EXECUTED"</script><img src="https://example.invalid/leak">' +
                        '<a href="https://example.invalid/go">Link</a><meta http-equiv="refresh" content="0;url=/redirect">')
                    Path("theme.css").write_text("h1{color:rgb(10, 20, 30)}")
                    Path("note.md").write_text("# Summary")
                    assert "條列實際完成的改動" in params["input"][0]["text"]
                    answer = chr(10).join(["## 完成項目", "- **修正**結帳時的重複扣款。", "- 新增付款確認提示。",
                                           "- 新增付款確認提示。", "- [ ] 改用新金流", "- ✅ 99 項測試通過",
                                           "## 後續建議", "1. 新增退款頁面"])
                    emit({"method":"item/completed","params":{"threadId":thread,"item":{
                        "id":"answer","type":"agentMessage","phase":"final_answer","text":answer}}})
                if "REVIEW_EVIDENCE" in params["input"][0]["text"]:
                    item = {"id":"test","type":"commandExecution","command":"/bin/zsh -lc 'python3 -m pytest -q'"}
                    emit({"method":"item/started","params":{"threadId":thread,"item":item}})
                    item.update(status="completed", exitCode=0)
                    if "REVIEW_PAGE" in params["input"][0]["text"]:
                        item.update(aggregatedOutput="9 passed in 0.21s")
                    emit({"method":"item/completed","params":{"threadId":thread,"item":item}})
                    if "EDIT_AFTER_TEST" in params["input"][0]["text"]:
                        Path("codex.txt").write_text("newer content")
                        emit({"method":"item/completed","params":{"threadId":thread,"item":{
                            "type":"fileChange","status":"completed","changes":[{"path":"codex.txt"}]}}})
                if "LATE_SILENT_EDIT" in params["input"][0]["text"]:
                    # Let the gate receive the completed test before a later edit without a tool event.
                    time.sleep(1)
                    Path("codex.txt").write_text("newer content")
                emit({"method":"turn/completed","params":{"threadId":thread,"turn":{"status":"completed"}}})
                break
            assert "ANALYSIS_TEST" in params["input"][0]["text"]
            delta = {"threadId":thread, "itemId":"item"}
            emit({"method":"item/agentMessage/delta", "params":dict(delta, delta="Codex started")})
            await_release()
            emit({"method":"item/agentMessage/delta", "params":dict(delta, delta=" and finished")})
            emit({"method":"item/completed","params":{"threadId":thread,"item":{
                "id":"item","type":"agentMessage","phase":"final_answer","text":"Codex started and finished"}}})
            emit({"method":"turn/completed","params":{"threadId":thread,"turn":{"status":"completed"}}})
            break
        else:
            raise AssertionError(method)
        emit({"id":req["id"], "result":result})
elif "--tools" in sys.argv:
    if "--input-format" in sys.argv:
        for op, state in [("initialize", None), ("mcp_status", "pending"), ("mcp_status", "connected")]:
            req = json.loads(sys.stdin.readline())
            assert req["request"]["subtype"] == op
            server = {"name":"worktree", "status":state, "tools":[{"name":"edit_file"}]}
            emit({"type":"control_response", "response":{"subtype":"success","request_id":req["request_id"],
                  "response":{"mcpServers":[server]} if state else {}}})
        prompt = json.loads(sys.stdin.readline())["message"]["content"]
    else:
        prompt = sys.stdin.read()
    if "WORKTREE_TEST" in prompt:
        tool = json.loads(sys.argv[sys.argv.index("--mcp-config")+1])["mcpServers"]["worktree"]
        rpc = {"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"edit_file","arguments":{"path":"claude.txt","content":"claude"}}}
        result = subprocess.run([tool["command"], *tool["args"]], input=json.dumps(rpc), text=True, capture_output=True, check=True)
        assert not json.loads(result.stdout)["result"].get("isError")
        emit({"type":"result","result":"saved"})
        sys.exit(0)
    assert "ANALYSIS_TEST" in prompt and "--resume" not in sys.argv
    assert sys.argv[sys.argv.index("--tools")+1] == "Read,Glob,Grep"
    assert "--strict-mcp-config" in sys.argv and "bypassPermissions" not in sys.argv
    def delta(text):
        emit({"type":"stream_event","event":{"type":"content_block_delta","delta":{"type":"text_delta","text":text}}})
    delta("Claude started")
    await_release()
    delta(" and finished")
    emit({"type":"result","result":"Claude started and finished"})
elif sys.argv[1:] in (["auth", "status", "--json"], ["auth", "status"]):
    fixture = Path(__file__).with_suffix(".auth-status")
    if fixture.with_suffix(".hold-auth").exists():
        fixture.with_suffix(".checking").touch()
        await_release(fixture.parent)
    print(fixture.read_text() if fixture.exists() else '{"loggedIn":true}')
    sys.exit(1 if fixture.exists() else 0)
elif sys.argv[1:] == ["auth", "login"]:
    Path(__file__).with_suffix(".login-called").touch()
elif sys.argv[1:] == ["login", "status"]:
    if Path(__file__).with_suffix(".logged-out").exists():
        print("Not logged in", file=sys.stderr)
        sys.exit(1)
    print("Logged in using ChatGPT")
elif sys.argv[1:] == ["debug", "models"]:
    name = "mini-test" if Path(__file__).name == "codex" else "laptop-test"
    print(json.dumps({"models":[{"slug":name,"display_name":name,"visibility":"list",
        "supported_reasoning_levels":[{"effort":"low"},{"effort":"xhigh"},{"effort":"ultra"}]},
        {"slug":"internal","visibility":"hide"}]}))
elif "--input-format" in sys.argv and "--permission-prompt-tool" not in sys.argv:
    request = json.loads(sys.stdin.readline())
    assert request["request"]["subtype"] == "initialize"
    data = {"claude_code_version":"2.1.337","models":[{"value":"default","displayName":"Default",
        "supportedEffortLevels":["low","high"]},{"value":"opus","displayName":"Opus","description":"Opus 5.5 · test",
        "supportedEffortLevels":["low","high","xhigh","max"]},{"value":"haiku","displayName":"Haiku"}]}
    print(json.dumps({"type":"control_response","response":{"request_id":request["request_id"],"response":data}}))
elif sys.argv[1:2] == ["exec"]:
    prompt = sys.stdin.read()
    Path(__file__).with_suffix(".turn-args").write_text(json.dumps(sys.argv[1:]))
    session = "01234567-1234-4321-abc0-123456789abc"
    if "resume" in sys.argv:
        assert sys.argv[-3:] == ["--", session, "-"]
    assert "--json" in sys.argv and "workspace-write" in sys.argv and sys.argv[-1] == "-"
    print(json.dumps({"type":"thread.started","thread_id":session}), flush=True)
    print(json.dumps({"type":"item.started","item":{"type":"command_execution","command":"pwd"}}), flush=True)
    text = "continued" if "resume" in sys.argv else str(Path.cwd())
    if "RELAY_TEST" in prompt:
        text = "@Claude" + chr(10) + "RELAY_TEST keep reviewing"
    if "【Claude 委派給 Codex 的工作】" in prompt:
        assert "check the fixture" in prompt and "HANDOFF_TEST" in prompt
        text = "Codex verified the fixture in " + str(Path.cwd())
        if "FAIL_CODEX" in prompt:
            print(json.dumps({"type":"item.completed","item":{"type":"agent_message","text":text}}), flush=True)
            sys.exit(3)
    print(json.dumps({"type":"item.completed","item":{"type":"agent_message","text":text}}), flush=True)
    if "WAIT_FOR_STOP" in prompt:
        time.sleep(15)
    print(json.dumps({"type":"turn.completed","usage":{}}))
elif sys.argv[1:] == ["acp", "--stdio"]:
    from acp_peer import run
    run()
elif sys.argv[1:] == ["models"]:
    print("gemini-test")
elif sys.argv[1:] == ["--version"]:
    print("Hermes test")
else:
    if "--permission-prompt-tool" in sys.argv:
        assert sys.argv[sys.argv.index("--permission-mode")+1] == "default"
        init = json.loads(sys.stdin.readline())
        assert init["request"]["subtype"] == "initialize"
        emit({"type":"control_response","response":{"subtype":"success","request_id":init["request_id"],"response":{}}})
        if init["request_id"] == "catalog":
            sys.exit(0)
        prompt = json.loads(sys.stdin.readline())["message"]["content"]
        if "SSH_APPROVAL_CHAIN" in prompt:
            emit({"type":"control_request", "request_id":"step",
                  "request":{"subtype":"can_use_tool", "tool_name":"Bash","input":{"command":"pwd"}}})
            reply = json.loads(sys.stdin.readline())["response"]["response"]
            assert reply["behavior"] == ("deny" if "--resume" in sys.argv else "allow")
    else:
        prompt = sys.stdin.read()
    if "-p" in sys.argv:
        Path(__file__).with_suffix(".turn-args").write_text(json.dumps(sys.argv[1:]))
    print(json.dumps({"type":"text","text":"working"}), flush=True)
    reply = str(Path.cwd())
    if "--mode" in sys.argv and sys.argv[sys.argv.index("--mode")+1] == "plan":
        assert "ANALYSIS_TEST" in sys.argv[-1] and "--dangerously-skip-permissions" not in sys.argv
        assert "[AgentRoom read-only project snapshot]" in sys.argv[-1]
        if "READCHECK" in sys.argv[-1]:
            assert "analysis-input.txt" in sys.argv[-1]
        policy = json.loads(sys.argv[sys.argv.index("--settings")+1])
        assert policy["allowNonWorkspaceAccess"] is False
        perms = policy["permissions"]
        assert "write_file(*)" in perms["deny"] and "command(*)" in perms["deny"]
        await_release()
        reply = "Antigravity finished"
    elif "--mode" in sys.argv and "WORKTREE_TEST" in sys.argv[-1]:
        assert "--sandbox" in sys.argv and "--dangerously-skip-permissions" not in sys.argv
        assert sys.argv[sys.argv.index("--mode")+1] == "accept-edits"
        policy = json.loads(sys.argv[sys.argv.index("--settings")+1])
        assert not policy["allowNonWorkspaceAccess"] and "command(*)" in policy["permissions"]["deny"]
        Path("gemini.txt").write_text("gemini")
    elif "chat" in sys.argv and os.environ.get("HERMES_WRITE_SAFE_ROOT") == os.devnull:
        assert "--resume" not in sys.argv and not os.environ.get("HERMES_YOLO_MODE")
        assert Path(sys.argv[sys.argv.index("--in")+1]) == Path.cwd()
        if "READCHECK" in prompt:
            assert Path("analysis-input.txt").read_text() == "read me"
        try:
            Path("analysis-write.txt").write_text("unexpected write")
        except PermissionError:
            pass
        else:
            raise AssertionError("Hermes wrote to the project during read-only analysis")
        await_release()
        reply = "Hermes read the project"
    elif "chat" in sys.argv and "WORKTREE_TEST" in prompt:
        assert Path(sys.argv[sys.argv.index("--in")+1]) == Path.cwd()
        assert Path(os.environ["HERMES_WRITE_SAFE_ROOT"]) == Path.cwd()
        assert not os.environ.get("HERMES_YOLO_MODE")
        try:
            (Path.cwd().parent / "outside.txt").write_text("wrong directory")
        except PermissionError:
            pass
        else:
            raise AssertionError("Hermes wrote outside its worktree")
        Path("hermes.txt").write_text("hermes")
    elif "HANDOFF_LEGACY_TEST" in prompt and "--permission-prompt-tool" in sys.argv and "【你交辦的工作】" not in prompt:
        reply = "@Hermes" + chr(10) + "Please inspect the checkout."
    elif "HANDOFF_LEGACY_TEST" in prompt and "chat" in sys.argv:
        Path("legacy-started").touch()
        reply = "legacy finished"
    elif "--mode" in sys.argv and "RELAY_TEST" in sys.argv[-1]:
        if "STOP_CHAIN" in sys.argv[-1]:
            time.sleep(15)
        reply = "@Codex" + chr(10) + "RELAY_TEST check this"
    elif "RELAY_TEST" in prompt:
        reply = "@Antigravity 請繼續 RELAY_TEST" + (" STOP_CHAIN" if "STOP_CHAIN" in prompt else "")
    elif "【Codex 執行結果】" in prompt:
        assert "--mcp-config" not in sys.argv and "--resume" in sys.argv
        assert "Codex verified the fixture in " + str(Path.cwd()) in prompt
        reply = "Claude reviewed the result"
    elif "HANDOFF_TEST" in prompt and "-p" in sys.argv:
        settings = json.loads(sys.argv[sys.argv.index("--mcp-config")+1])
        tool = settings["mcpServers"]["agentroom_handoff"]
        rpc = {"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"delegate_to_codex","arguments":{"task":"check the fixture"}}}
        res = subprocess.run([tool["command"], *tool["args"]], input=json.dumps(rpc), text=True, capture_output=True, check=True)
        block = {"type":"tool_use","id":"delegate-1","name":"mcp__agentroom_handoff__delegate_to_codex","input":{"task":"check the fixture"}}
        print(json.dumps({"type":"assistant","message":{"content":[block]}}))
        block = {"type":"tool_result","tool_use_id":"delegate-1","is_error":bool(json.loads(res.stdout)["result"]["isError"])}
        print(json.dumps({"type":"user","message":{"content":[block]}}))
        reply = "Claude delegated to Codex"
    elif "SINGLE_EDIT_TEST" in prompt:
        Path("single.txt").write_text(str(Path.cwd()))
    elif "chat" in sys.argv and "HERMES_ENV_TEST" in prompt:
        reply = os.environ.get("HERMES_YOLO_MODE", "unset")
    elif "WAIT_FOR_STOP" in prompt:
        time.sleep(15)
    print(json.dumps({"type":"result","result":reply,"text":reply,"session_id":"test-session"}), flush=True)
'''

class ProjectService(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.home = self.root / "laptop"
        self.project = self.home / "demo"
        self.project.mkdir(parents=True)
        self.mini = self.root / "Mac mini" / "demo"
        self.mini.mkdir(parents=True)
        self.data = self.root / "Application Support" / "AgentRoom"
        self.data.mkdir(parents=True)
        self.cli = self.root / "cli"
        self.cli.write_text(CLI)
        shutil.copy2(ROOT / "tests" / "codex_peer.py", self.root / "codex_peer.py")
        shutil.copy2(ROOT / "tests" / "acp_peer.py", self.root / "acp_peer.py")
        self.cli.chmod(0o700)
        # Its Hermes runs its own tools, and has no TUI gateway.
        (self.root / "python").write_text('#!/bin/sh\ncase "$*" in *hermes_cli.gateway_chat*) exit 4;; esac\nexit 1\n')
        (self.root / "python").chmod(0o700)
        self.ssh = self.root / "ssh"
        self.ssh.write_text("#!/bin/sh\nexit 42\n")
        self.ssh.chmod(0o700)
        self.bin = self.root / "bin"
        self.bin.mkdir()
        opener = self.bin / "open"
        opener.write_text('#!/bin/sh\n[ "$1" = -a ] && [ "$2" = Terminal ] || exit 1\n"$3" </dev/null &\n')
        opener.chmod(0o700)
        self.cfg = {"onboarded": True, "agents": {a: {"bin": str(self.cli)} for a in ("claude", "gemini", "hermes", "codex")}}
        self.cfg["agents"]["hermes"]["docker_bin"] = "/usr/bin/false"
        self.configure()
        self.srv = None
        self.addCleanup(self.stop_service)
        self.log = (self.root / "service.log").open("w+")
        self.addCleanup(self.log.close)
        self.start_service()

    def configure(self):
        (self.data / "config.json").write_text(json.dumps(self.cfg))

    def start_service(self):
        import socket
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        self.url = f"http://127.0.0.1:{port}"
        env = dict(os.environ, HOME=str(self.home), CODEX_HOME=str(self.home / ".codex"), AGENTROOM_DATA=str(self.data), AGENTROOM_SSH=str(self.ssh),
                   PATH=str(self.bin) + os.pathsep + os.environ["PATH"], AGENTROOM_PORT=str(port), AGENTROOM_HOST="127.0.0.1",
                   AGENTROOM_SKILLS_HOME=str(self.home), AGENTROOM_PREVIEW_PORT="0", PYTHONDONTWRITEBYTECODE="1")
        self.srv = subprocess.Popen([sys.executable, str(ROOT / "server" / "agentroom.py")],
                                    env=env, stdout=self.log, stderr=subprocess.STDOUT)
        for _ in range(100):
            if self.srv.poll() is not None:
                self.fail((self.root / "service.log").read_text())
            try:
                with urllib.request.urlopen(self.url + "/api/health", timeout=1) as response:
                    if response.status == 200:
                        break
            except OSError:
                time.sleep(.05)
        else:
            self.fail("Service did not start")
        self.token = (self.data / "token").read_text().strip()

    def stop_service(self):
        if self.srv and self.srv.poll() is None:
            self.srv.terminate()
            self.srv.wait(timeout=8)

    def api(self, path, body=None, method=None):
        req = urllib.request.Request(self.url + "/api/" + path, method=method, headers={"X-AgentRoom-Token": self.token},
                                     data=json.dumps(body).encode() if body is not None else None)
        # A refresh can wait on the gate's 70-second status probe. Git review and
        # pairing also run real subprocesses before the HTTP response is ready.
        timeout = 90 if path.partition("?")[0] == "agents/refresh" else 30
        with urllib.request.urlopen(req, timeout=timeout) as response:
            return json.load(response)

    def send(self, pid, text):
        return self.api(f"projects/{pid}/send", {"agent": "hermes", "text": text})

    def wait_done(self, pid, timeout=60):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            room = self.api(f"projects/{pid}/messages")
            if room["running"] is None:
                return room["messages"][-1]
            time.sleep(.05)
        self.fail(f"Turn did not finish within {timeout}s: {room['runs']}")

    def pending_writers(self, pid, expected):
        for _ in range(300):
            room = self.api(f"projects/{pid}/messages")
            cards = {run["agent"]: a for run in room["runs"] for a in run["approvals"]
                     if a["status"] == "pending" and a["operation_type"] in ("worktree", "direct")}
            if set(cards) == set(expected):
                return cards
            self.assertTrue(room["runs"], room["messages"][-1])
            time.sleep(.05)
        self.fail(f"Missing approval cards for {expected}: {room['runs']}")

    def allow_writers(self, pid, expected):
        for card in self.pending_writers(pid, expected).values():
            self.api(f'projects/{pid}/runs/{card["run_id"]}/approvals/{card["approval_id"]}',
                     {"decision": "allow_run"})


class Locations(ProjectService):
    def test_local_browser_stream_stop_restart_and_offline_host(self):
        self.assertTrue(any(d["name"] == "demo" for d in self.api("local/browse")["dirs"]))
        (self.home / ".ssh").mkdir()
        (self.home / "alias").symlink_to(self.home / ".ssh", target_is_directory=True)
        with self.assertRaises(urllib.error.HTTPError) as error:
            self.api("projects", {"path": str(self.home / "alias")})
        self.assertEqual(error.exception.code, 400)
        project = self.api("projects", {"path": str(self.project), "host": "local"})["project"]
        pid = project["id"]
        self.assertEqual(project["host"], "local")
        self.assertEqual(pid, hashlib.sha1(str(self.project).encode()).hexdigest()[:12])
        self.send(pid, "hello")
        self.assertEqual(self.wait_done(pid)["text"], str(self.project))
        self.stop_service()

        # Enable an unreachable remote after creating the room.
        self.cfg["agents"]["hermes"]["remote"] = "user@unavailable"
        self.configure()
        self.start_service()
        self.assertEqual(self.api("projects")["projects"][0]["id"], pid)
        room = self.api(f"projects/{pid}/messages")
        self.assertEqual(room["messages"][-1]["text"], str(self.project))
        self.assertTrue(room["hermes_files"])
        self.assertEqual(self.api(f"skills/menu?agent=hermes&pid={pid}")["place"], "laptop:hermes")
        states = self.api(f"agents/refresh?pid={pid}", {})
        self.assertEqual(states["agents"]["hermes"]["local"]["state"], "ok")
        with urllib.request.urlopen(self.url + f"/api/projects/{pid}/events?t={self.token}", timeout=6) as stream:
            self.assertTrue(stream.readline().startswith(b"retry:"))
            self.send(pid, "WAIT_FOR_STOP")
            while True:
                line = stream.readline()
                if line.startswith(b"data:") and json.loads(line[5:]).get("type") == "delta":
                    break
            self.assertTrue(self.api(f"projects/{pid}/stop", {})["was_running"])
            self.assertTrue(self.wait_done(pid)["stopped"])

    def install_test_gate(self, public_key):
        # Exercise the real host installer and forced-command gate with an isolated home.
        host = self.mini.parent
        env = dict(os.environ, HOME=str(host), LAPTOP_IP="100.64.0.2")
        subprocess.run([str(ROOT / "remote" / "setup_host.sh"), public_key], env=env, check=True,
                       capture_output=True)
        hermes = host / ".local/bin/hermes"
        hermes.parent.mkdir(parents=True)
        shutil.copy2(self.cli, hermes)
        shutil.copy2(ROOT / "tests/hermes_peer.py", hermes.with_name("python"))
        hermes.with_name("python").chmod(0o755)
        shutil.copy2(self.cli, hermes.with_name("codex"))
        shutil.copy2(ROOT / "tests" / "codex_peer.py", hermes.with_name("codex_peer.py"))
        shutil.copy2(self.cli, hermes.with_name("claude"))
        shutil.copy2(self.cli, hermes.with_name("agy"))
        shutil.copy2(ROOT / "tests" / "acp_peer.py", hermes.with_name("acp_peer.py"))
        gate = host / ".agentroom-remote/gate.py"
        self.ssh.write_text(f"""#!{sys.executable}
import json, os, subprocess, sys
from pathlib import Path
os.environ.update(HOME={str(host)!r}, SSH_ORIGINAL_COMMAND=sys.argv[-1])
command = [sys.executable, {str(gate)!r}]
omit = Path({str(host / "omit-status-flags.json")!r})
if sys.argv[-1] == "status" and omit.exists():
    report = json.loads(subprocess.check_output(command))
    for agent, flag in json.loads(omit.read_text()):
        report[agent].pop(flag, None)
    print(json.dumps(report))
else:
    os.execv(sys.executable, command)
""")

    def send_remote(self, pid, agent, text, ui_language=None, allow_handoff=False):
        info = self.api(f"agents/refresh?pid={pid}", {})["agents"][agent]["approval"]
        self.assertEqual(info["mode"], "ssh_interactive", info)
        return self.api(f"projects/{pid}/send", dict(agent=agent, text=text, ui_language=ui_language, allow_handoff=allow_handoff,
                        expected_recipient=info.get("route", {}).get("key", agent),
                        expected_approval=info["mode"], expected_remote_revision=info["remote_revision"]))

    def test_pair_real_gate_and_keep_projects_independent(self):
        target = "test@mini.example"
        local = self.api("projects", {"host": "local", "path": str(self.project)})["project"]
        old_dir = self.home / "existing"
        old_dir.mkdir()
        old_id = hashlib.sha1(str(old_dir).encode()).hexdigest()[:12]
        legacy = {"id": old_id, "name": "existing", "path": str(old_dir)}
        (self.data / "projects.json").write_text(json.dumps([local, legacy]))
        self.assertFalse((self.home / ".ssh").exists())
        key = self.api("host/setup/key", {})["public_key"]
        self.assertEqual(key, self.api("host/setup/key", {})["public_key"])
        with self.assertRaises(urllib.error.HTTPError):
            self.api("host/setup/connect", {"target": target})
        self.assertEqual(self.api("agents")["host"], "")
        self.install_test_gate(key)
        self.assertEqual(self.api("host/setup/connect", {"target": target})["host"], target)
        self.assertEqual(self.api("host/browse")["path"], str(self.mini.parent))
        self.send(old_id, "same location")
        self.assertEqual(self.wait_done(old_id)["text"], str(old_dir))
        remote = self.api("projects", {"host": "host", "path": str(self.mini)})["project"]
        self.assertEqual(remote["id"], hashlib.sha1(("host:" + str(self.mini)).encode()).hexdigest()[:12])
        self.assertEqual(self.api("projects", {"host": "host", "path": str(self.mini)})["project"]["id"], remote["id"])
        agents = self.api("agents/refresh", {})["agents"]
        self.assertEqual(agents["codex"]["host"]["models"][-1][0], "mini-test")
        self.api("agents/codex/model", {"host":"local", "model":"laptop-test"})
        self.api("agents/codex/model", {"host":"host", "model":"mini-test"})
        self.api("agents/codex/effort", {"host":"host", "model":"mini-test", "effort":"ultra"})
        with self.assertRaises(urllib.error.HTTPError):
            self.api("agents/codex/model", {"host":"host", "model":"laptop-test"})
        self.send_remote(remote["id"], "codex", "where")
        self.assertEqual(self.wait_done(remote["id"])["text"], str(self.mini))
        argv = json.loads((self.mini.parent / ".local/bin/codex.turn-args").read_text())
        self.assertEqual(argv["thread"]["model"], "mini-test")
        self.assertEqual(argv["turn"]["effort"], "ultra")
        self.assertEqual(self.api("agents")["agents"]["codex"]["model"], "laptop-test")
        self.send_remote(remote["id"], "hermes", "where")
        self.assertEqual(self.wait_done(remote["id"])["text"], str(self.mini))
        self.send(local["id"], "where")
        self.assertEqual(self.wait_done(local["id"])["text"], str(self.project))

        # A later setup cannot redirect existing remote rooms to a different machine.
        with self.assertRaises(urllib.error.HTTPError):
            self.api("host/setup/connect", {"target": "test@another.example"})
        self.ssh.write_text("#!/bin/sh\nexit 42\n")
        self.stop_service()
        self.start_service()
        self.assertEqual(self.api("agents")["host"], target)
        projects = self.api("projects")["projects"]
        self.assertEqual({p["id"] for p in projects}, {local["id"], remote["id"], old_id})
        self.send(local["id"], "still local")
        self.assertEqual(self.wait_done(local["id"])["text"], str(self.project))
        self.assertEqual(self.api(f"projects/{remote['id']}/messages")["messages"][-1]["text"], str(self.mini))

    def test_local_claude_login_and_status_use_configured_cli(self):
        marker = self.cli.with_suffix(".auth-status")

        def status():
            return self.api("agents/claude/refresh", {})["agents"]["claude"]["state"]

        self.assertEqual(status(), "ok")
        marker.write_text('{"loggedIn": false}')
        self.assertEqual(status(), "login")
        for invalid in ("", "status unavailable", '{"loggedIn": "false"}', "null"):
            marker.write_text(invalid)
            self.assertEqual(status(), "error")
        env = dict(os.environ, HOME=str(self.home), AGENTROOM_DATA=str(self.data))
        subprocess.run([sys.executable, "-B", str(ROOT / "server/agentroom.py"), "--login-claude"],
                       env=env, check=True)
        self.assertTrue(self.cli.with_suffix(".login-called").exists())
        marker.unlink()
        self.assertEqual(status(), "ok")
        self.assertEqual(self.api("agents")["agents"]["claude"]["state"], "ok")

    def test_automatic_handoff_and_review_on_laptop_and_protected_host_boundary(self):
        self.install_test_gate(self.api("host/setup/key", {})["public_key"])
        self.api("host/setup/connect", {"target":"test@mini.example"})
        for host, path in [("local", self.project), ("host", self.mini)]:
            pid = self.api("projects", {"host":host, "path":str(path)})["project"]["id"]
            if host == "host":
                sent = self.send_remote(pid, "claude", "HANDOFF_TEST", ui_language="en", allow_handoff=True)
            else:
                sent = self.api(f"projects/{pid}/send", {"agent":"claude", "allow_handoff": True, "text":"HANDOFF_TEST"})
            self.assertEqual(self.wait_done(pid)["text"], "Claude reviewed the result")
            if host == "host":
                request = json.loads((self.mini.parent / ".local/bin/codex.turn-args").read_text())
                self.assertIn("Use English", request["turn"]["input"][0]["text"])
            log = self.api(f"projects/{pid}/messages")["messages"]
            self.assertEqual([m["role"] for m in log], ["user","agent","agent","agent"])
            self.assertEqual([(m["agent"],m["phase"]) for m in log[1:]],
                             [("claude","delegate"),("codex","execute"),("claude","review")])
            self.assertTrue(all(m["request_id"] == sent["message"]["id"] for m in log[1:]))
            self.assertEqual(log[1]["assignment"], "check the fixture")
            self.assertIn(str(path), log[2]["text"])
            activity = self.api("activity")["events"]
            self.assertEqual([e["agent"] for e in activity if e["pid"] == pid], ["claude"])
        self.stop_service()
        self.start_service()
        self.assertEqual(self.api(f"projects/{pid}/messages")["messages"], log)

    def test_parallel_analysis_reconnect_and_stop(self):
        self.install_test_gate(self.api("host/setup/key", {})["public_key"])
        self.api("host/setup/connect", {"target": "test@mini.example"})
        for host, folder in [("local", self.project), ("host", self.mini)]:
            pid = self.api("projects", {"host": host, "path": str(folder)})["project"]["id"]
            base = f"projects/{pid}/"
            catalog = self.api(f"agents/refresh?pid={pid}", {})
            for target, survivor in [("claude", "codex"), ("codex", "claude")]:
                with self.subTest(host=host, target=target):
                    sent = self.api(base + "send", {"agents": ["claude", "codex"], "text": "ANALYSIS_TEST",
                                                    "expected_remote_revision": catalog["group_revision"]})
                    request_id = sent["message"]["id"]
                    for _ in range(150):
                        live = self.api(base + "messages")["runs"]
                        if len(live) == 2 and all(r["text"] for r in live):
                            break
                        time.sleep(.05)
                    else:
                        self.fail("Both agents must stream text before either completes")

                    # A new EventSource after reloading receives a single atomic snapshot.
                    stream_url = self.url + "/api/" + base + "events?t=" + self.token
                    with urllib.request.urlopen(stream_url, timeout=8) as stream:
                        events = (json.loads(line[5:]) for line in stream if line.startswith(b"data:"))
                        snapshot = next(events)
                        self.assertEqual(snapshot["type"], "sync")
                        self.assertEqual(snapshot["runs"], live)
                        ids = {r["agent"]: r["run_id"] for r in live}
                        self.assertEqual(len(set(ids.values())), 2)
                        with self.assertRaises(urllib.error.HTTPError) as err:
                            self.api(base + "stop", {})
                        self.assertEqual(err.exception.code, 409)
                        self.assertTrue(self.api(base + "stop", {"run_id": ids[target]})["was_running"])
                        end = next(e for e in events if e["type"] == "turn_end")
                        self.assertEqual(end["run_id"], ids[target])
                        self.assertTrue(end["message"]["stopped"])
                        self.assertEqual(end["message"]["text"].lower(), target + " started")
                        self.assertFalse(self.api(base + "stop", {"run_id": ids[target]})["was_running"])
                        (folder / "release").touch()
                        delta = next(e for e in events if e["type"] == "delta")
                        self.assertEqual((delta["run_id"], delta["text"]), (ids[survivor], " and finished"))
                        end = next(e for e in events if e["type"] == "turn_end")
                        self.assertEqual(end["run_id"], ids[survivor])
                        self.assertNotIn("error", end["message"])
                        self.assertNotIn("stopped", end["message"])
                    (folder / "release").unlink()
                    room = self.api(base + "messages")
                    self.assertEqual(room["runs"], [])
                    self.assertEqual(sum(m["id"] == request_id for m in room["messages"]), 1)
                    replies = [m for m in room["messages"] if m.get("request_id") == request_id]
                    self.assertEqual({m["run_id"] for m in replies}, set(ids.values()))

    def test_antigravity_parallel_analysis(self):
        pid = self.api("projects", {"host": "local", "path": str(self.project)})["project"]["id"]
        base = f"projects/{pid}/"
        self.api(f"agents/refresh?pid={pid}", {})
        (self.project / "release").touch()
        sent = self.api(base + "send", {"agents": ["claude", "gemini"], "text": "ANALYSIS_TEST"})
        self.wait_done(pid)
        replies = [m for m in self.api(base + "messages")["messages"] if m.get("request_id") == sent["message"]["id"]]
        self.assertEqual({m["agent"]: m["text"] for m in replies},
                         {"claude": "Claude started and finished", "gemini": "Antigravity finished"})

    def test_project_operations_govern_submissions(self):
        pid = self.api("projects", {"host": "local", "path": str(self.project)})["project"]["id"]
        room = f"projects/{pid}/"
        catalog = self.api(f"agents/refresh?pid={pid}", {})
        self.assertEqual(catalog["project_id"], pid)
        readers = catalog["operations"]["analysis"]
        self.assertCountEqual(readers, ["claude", "codex", "gemini", "hermes"])
        self.assertCountEqual(catalog["operations"]["worktree"], ["claude", "codex", "gemini", "hermes"])
        (self.project / "release").touch()
        (self.project / "analysis-input.txt").write_text("read me")
        for count in (2, 3, 4):
            for group in combinations(readers, count):
                with self.subTest(group=group):
                    result = self.api(room + "send", {"agents": group, "text": "ANALYSIS_TEST READCHECK"})["message"]
                    self.wait_done(pid)
                    replies = [m for m in self.api(room + "messages")["messages"] if m.get("request_id") == result["id"]]
                    self.assertCountEqual([m["agent"] for m in replies if not m.get("error")], group)
        history = self.api(room + "messages")["messages"]

        def reject(fields, reason):
            with self.assertRaises(urllib.error.HTTPError) as err:
                self.api(room + "send", {"text": "ANALYSIS_TEST", **fields})
            self.assertIn(reason, json.load(err.exception)["error"])
            snapshot = self.api(room + "messages")
            self.assertEqual((snapshot["messages"], snapshot["runs"]), (history, []))

        reject({"agents": ["hermes", "hermes"]}, "不同")
        reject({"agents": ["claude"], "mode": "worktree"}, "兩位")
        reject({"agents": ["claude", "codex"], "mode": "unknown"}, "模式")
        reject({"agents": ["claude", "claude"]}, "不同")
        reject({"agent": "claude", "mode": "analysis"}, "參與者")
        self.api("agents/hermes/nickname", {"key": "native", "nickname": "小紫"})
        self.api("settings", {"agents": {"codex": {"enabled": False}, "hermes": {"enabled": False}}})
        catalog = self.api(f"agents?pid={pid}")
        self.assertIn("analysis", catalog["agents"]["codex"]["capabilities"])
        for agents in catalog["operations"].values():
            self.assertNotIn("codex", agents)
        reject({"agents": ["claude", "codex"]}, "關閉")
        reject({"agents": ["gemini", "hermes"], "mode": "worktree"}, "關閉")
        reject({"agents": ["claude", "hermes"]}, "關閉")
        reject({"agent": "claude", "mention": "小紫"}, "關閉")

    def test_location_and_gate_flags_govern_worktree_and_analysis_independently(self):
        self.install_test_gate(self.api("host/setup/key", {})["public_key"])
        # A gate with worktree-run support but no read-only or direct-edit flag for Codex.
        omit = self.mini.parent / "omit-status-flags.json"
        omit.write_text(json.dumps([["codex", "can_analyze"], ["codex", "can_direct_edit"]]))
        self.cfg["agents"]["codex"]["bin"] = str(self.root / "absent-codex")
        self.configure()
        self.api("host/setup/connect", {"target": "test@mini.example"})
        local = self.api("projects", {"host": "local", "path": str(self.project)})["project"]["id"]
        host = self.api("projects", {"host": "host", "path": str(self.mini)})["project"]["id"]
        self.api(f"agents/refresh?pid={host}", {})
        here = self.api(f"agents?pid={local}")
        there = self.api(f"agents?pid={host}")
        self.assertEqual(here["agents"]["codex"]["state"], "missing")
        self.assertEqual(there["agents"]["codex"]["host"]["state"], "ok")
        self.assertNotIn("codex", here["operations"]["worktree"])
        self.assertNotIn("codex", there["operations"]["analysis"])
        self.assertNotIn("codex", there["operations"]["direct"])
        self.assertCountEqual(there["operations"]["worktree"], ["claude", "codex", "gemini", "hermes"])
        for pid, mode, reason in [(local, "worktree", "尚未就緒"), (host, "analysis", "另一台電腦"),
                                  (host, "direct", "另一台電腦")]:
            with self.assertRaises(urllib.error.HTTPError) as err:
                self.api(f"projects/{pid}/send", {"mode": mode, "agents": ["codex", "claude"],
                                                   "writer": "codex", "text": "should not launch"})
            self.assertIn(reason, json.load(err.exception)["error"])
            self.assertEqual(self.api(f"projects/{pid}/messages")["messages"], [])
        self.api(f"projects/{host}/repository", {})
        self.api(f"projects/{host}/send", {"mode": "worktree", "agents": there["operations"]["worktree"],
                                           "text": "WORKTREE_TEST", "expected_remote_revision": there["group_revision"]})
        self.allow_writers(host, there["operations"]["worktree"])
        self.wait_done(host)
        history = self.api(f"projects/{host}/messages")["messages"]
        self.assertEqual(len(history), 5)
        for reply in history[1:]:
            self.assertEqual(reply["review"]["files"], [{"status": "A", "path": reply["agent"] + ".txt"}])
        (self.mini / "release").touch()
        (self.mini / "analysis-input.txt").write_text("read me")
        self.api(f"projects/{host}/send", {"agents": ["gemini", "hermes"], "text": "ANALYSIS_TEST READCHECK",
                                          "expected_remote_revision": there["group_revision"]})
        self.wait_done(host)
        history = self.api(f"projects/{host}/messages")["messages"]
        self.assertEqual(next(m["text"] for m in history[-2:] if m["agent"] == "gemini"), "Antigravity finished")
        self.assertEqual(next(m["text"] for m in history[-2:] if m["agent"] == "hermes"), "Hermes read the project")
        self.assertFalse((self.mini / "analysis-write.txt").exists())
        omit.write_text(json.dumps([["codex", "can_worktree"], ["hermes", "can_worktree"], ["hermes", "can_analyze"]]))
        old_gate = self.api(f"agents/refresh?pid={host}", {})["operations"]
        self.assertIn("codex", old_gate["analysis"])
        self.assertNotIn("hermes", old_gate["analysis"])
        with self.assertRaises(urllib.error.HTTPError) as err:
            self.api(f"projects/{host}/send", {"agents": ["gemini", "hermes"], "text": "old analysis gate",
                                               "expected_remote_revision": there["group_revision"]})
        self.assertIn("另一台電腦", json.load(err.exception)["error"])
        self.assertNotIn("codex", old_gate["worktree"])
        self.assertNotIn("hermes", old_gate["worktree"])
        with self.assertRaises(urllib.error.HTTPError) as err:
            self.api(f"projects/{host}/send", {"mode": "worktree", "agents": ["gemini", "hermes"], "text": "old gate",
                                               "expected_remote_revision": there["group_revision"]})
        self.assertIn("另一台電腦", json.load(err.exception)["error"])
        with self.assertRaises(urllib.error.HTTPError) as err:
            self.api(f"projects/{host}/send", {"mode": "worktree", "agents": ["claude", "codex"], "text": "old gate",
                                               "expected_remote_revision": there["group_revision"]})
        self.assertIn("另一台電腦", json.load(err.exception)["error"])
        self.assertEqual(self.api(f"projects/{host}/messages")["messages"], history)

    def test_four_way_analysis_stop_and_reconnect(self):
        pid = self.api("projects", {"host": "local", "path": str(self.project)})["project"]["id"]
        readers = self.api(f"agents/refresh?pid={pid}", {})["operations"]["analysis"]
        self.assertCountEqual(readers, ["claude", "codex", "gemini", "hermes"])
        room = f"projects/{pid}/"
        self.api(room + "send", {"agents": readers, "text": "ANALYSIS_TEST"})
        for _ in range(100):
            live = self.api(room + "messages")["runs"]
            if len(live) == len(readers) and all(r["text"] for r in live):
                break
            time.sleep(.05)
        else:
            self.fail("All four participants must stream before stopping any")
        for run in live:
            with urllib.request.urlopen(self.url + "/api/" + room + "events?t=" + self.token, timeout=5) as stream:
                sync = next(json.loads(line[5:]) for line in stream if line.startswith(b"data:"))
                self.assertEqual(sync["type"], "sync")
                self.assertCountEqual([r["agent"] for r in sync["runs"]], readers)
                self.api(room + "stop", {"run_id": run["run_id"]})
                end = next(ev for line in stream if line.startswith(b"data:")
                           if (ev := json.loads(line[5:]))["type"] == "turn_end")
                self.assertEqual(end["run_id"], run["run_id"])
                self.assertTrue(end["message"]["stopped"])
            readers.remove(run["agent"])
        self.assertEqual(self.api(room + "messages")["runs"], [])

    def test_non_git_single_writer_with_parallel_reader(self):
        pid = self.api("projects", {"host": "local", "path": str(self.project)})["project"]["id"]
        base = f"projects/{pid}/"
        self.api(f"agents/refresh?pid={pid}", {})
        (self.project / "release").touch()
        sent = self.api(base + "send", {"mode": "direct", "writer": "claude", "agents": ["claude", "codex"],
                                       "text": "WORKTREE_TEST ANALYSIS_TEST"})
        self.allow_writers(pid, ["claude"])
        self.wait_done(pid)
        replies = [m for m in self.api(base + "messages")["messages"] if m.get("request_id") == sent["message"]["id"]]
        self.assertEqual({m["agent"]: m["text"] for m in replies},
                         {"claude": "saved", "codex": "Codex started and finished"})
        self.assertEqual((self.project / "claude.txt").read_text(), "claude")
        self.assertFalse((self.project / "codex.txt").exists())
        self.assertFalse((self.project / ".git").exists())

    def test_handoff_limit_and_request_scoped_stop(self):
        pid = self.api("projects", {"host": "local", "path": str(self.project)})["project"]["id"]
        base = f"projects/{pid}/"
        self.api(base + "send", {"agent": "claude", "allow_handoff": True, "text": "RELAY_TEST"})
        self.wait_done(pid)
        turns = self.api(base + "messages")["messages"][1:]
        self.assertEqual([m["agent"] for m in turns], ["claude", "gemini", "codex", "claude"])
        self.assertEqual([m["hops"] for m in turns], [0, 1, 2, 3])
        self.assertTrue(turns[-1]["limit_reached"])
        stale = turns[-1]["request_id"]
        sent = self.api(base + "send", {"agent": "claude", "allow_handoff": True, "text": "RELAY_TEST STOP_CHAIN"})
        for _ in range(100):
            live = self.api(base + "messages")["running"]
            if live and live["agent"] == "gemini":
                break
            time.sleep(.05)
        else:
            self.fail("Second agent never started")
        self.assertFalse(self.api(base + "stop", {"request_id": stale})["was_running"])
        rid = sent["message"]["id"]
        self.assertTrue(self.api(base + "stop", {"request_id": rid})["was_running"])
        self.assertTrue(self.wait_done(pid)["stopped"])
        self.assertEqual([m["agent"] for m in self.api(base + "messages")["messages"] if m.get("request_id") == rid], ["claude", "gemini"])
        self.api("settings", {"general": {"handoff_limit": 0}})
        self.api(base + "send", {"agent": "claude", "allow_handoff": True, "text": "RELAY_TEST"})
        self.assertTrue(self.wait_done(pid)["limit_reached"])

    def test_every_advertised_worktree_combination(self):
        pid = self.api("projects", {"host": "local", "path": str(self.project)})["project"]["id"]
        base = f"projects/{pid}/"
        self.api(base + "repository", {})
        editors = self.api(f"agents/refresh?pid={pid}", {})["operations"]["worktree"]
        self.assertCountEqual(editors, ["claude", "codex", "gemini", "hermes"])
        for count in range(2, len(editors) + 1):
            for group in combinations(editors, count):
                with self.subTest(group=group):
                    sent = self.api(base + "send", {"mode": "worktree", "agents": group, "text": "WORKTREE_TEST"})
                    ids = sent["message"]["worktrees"]
                    self.assertCountEqual(ids, group)
                    self.allow_writers(pid, group)
                    self.wait_done(pid)
                    reviews = {a: self.api(base + "reviews/" + rid) for a, rid in ids.items()}
                    self.assertEqual(len({r["base"] for r in reviews.values()}), 1)
                    for a, review in reviews.items():
                        self.assertEqual(review["files"], [{"status": "A", "path": a + ".txt"}])
                        self.assertFalse((self.project / (a + ".txt")).exists())
                        self.api(base + "reviews/" + ids[a], {"action": "discard", "commit": review["commit"]})

    def test_worktree_routing_and_persistent_reviews(self):
        self.install_test_gate(self.api("host/setup/key", {})["public_key"])
        self.api("host/setup/connect", {"target": "test@mini.example"})
        for host, folder in [("local", self.project), ("host", self.mini)]:
            with self.subTest(host=host):
                (folder / "base.txt").write_text("base")
                pid = self.api("projects", {"host": host, "path": str(folder)})["project"]["id"]
                base = f"projects/{pid}/"
                catalog = self.api(f"agents/refresh?pid={pid}", {})
                self.assertFalse(self.api(base + "repository")["committed"])
                self.assertTrue(self.api(base + "repository", {})["committed"])
                initial = subprocess.check_output(["git", "-C", str(folder), "rev-parse", "HEAD"], text=True).strip()
                sent = self.api(base + "send", {"mode": "worktree", "agents": ["claude", "hermes", "gemini", "codex"],
                                                "text": "WORKTREE_TEST", "expected_remote_revision": catalog["group_revision"]})
                ids = sent["message"]["worktrees"]
                self.allow_writers(pid, ids)
                self.wait_done(pid)
                self.assertFalse((folder / "claude.txt").exists())
                self.assertFalse((folder / "codex.txt").exists())
                for a in ids:
                    url = base + "reviews/" + ids[a]
                    info = self.api(url)
                    self.assertEqual(info["base"], initial)
                    self.assertEqual(info["files"], [{"status": "A", "path": a + ".txt"}])
                    self.assertIn("+" + a, self.api(url + "?path=" + a + ".txt")["diff"])
                    final = self.api(url, {"action": "merge" if a == "claude" else "discard", "commit": info["commit"]})
                    self.assertTrue(final["cleaned"])
                    self.assertEqual(self.api(url), final)
                self.assertEqual((folder / "claude.txt").read_text(), "claude")
                self.assertFalse((folder / "codex.txt").exists())
                info = self.api(f"agents?pid={pid}")["agents"]["claude"]["approval"]
                self.api(base + "send", dict(agent="claude", text="SINGLE_EDIT_TEST", expected_recipient="claude",
                         expected_approval=info["mode"], expected_remote_revision=info.get("remote_revision")))
                self.assertFalse(self.wait_done(pid).get("error"))
                self.assertEqual((folder / "single.txt").read_text(), str(folder))

    def test_stop_or_failed_codex_ends_the_handoff(self):
        pid = self.api("projects", {"host":"local", "path":str(self.project)})["project"]["id"]
        send = f"projects/{pid}/send"
        self.api(send, {"agent":"claude","allow_handoff": True, "text":"HANDOFF_TEST WAIT_FOR_STOP"})
        for _ in range(150):
            live = self.api(f"projects/{pid}/messages")["running"]
            if live and live["phase"] == "execute" and live["text"]:
                break
            time.sleep(.03)
        else:
            self.fail("Codex never took over")
        with self.assertRaises(urllib.error.HTTPError) as conflict:
            self.api(send, {"agent":"claude","text":"another message"})
        self.assertEqual(conflict.exception.code, 409)
        self.assertTrue(self.api(f"projects/{pid}/stop", {})["was_running"])
        self.assertTrue(self.wait_done(pid)["stopped"])
        self.api(f"projects/{pid}/reset", {})
        self.api(send, {"agent":"claude","allow_handoff": True, "text":"HANDOFF_TEST FAIL_CODEX"})
        self.assertTrue(self.wait_done(pid)["error"])
        self.assertEqual(self.api(f"projects/{pid}/messages")["messages"][-1]["phase"], "execute")

    def test_model_and_effort_reach_cli_and_survive_restart(self):
        pid = self.api("projects", {"path": str(self.project), "host":"local"})["project"]["id"]
        agents = self.api("agents/refresh", {})["agents"]
        self.assertEqual(agents["codex"]["models"], [["","使用 CLI 預設"],["laptop-test","laptop-test"]])
        self.assertIn(["opus","Opus 5.5"], agents["claude"]["models"])
        def turn_args(agent):
            self.api(f"projects/{pid}/send", {"agent":agent,"text":"where"})
            self.assertFalse(self.wait_done(pid).get("error"))
            return json.loads(self.cli.with_suffix(".turn-args").read_text())
        for agent, model in [("codex","laptop-test"),("claude","opus")]:
            self.api(f"agents/{agent}/model", {"model":model})
            self.api(f"agents/{agent}/effort", {"model":model,"effort":"xhigh"})
        self.api("agents/claude/ultracode", {"model":"opus","ultracode":True})
        with self.assertRaises(urllib.error.HTTPError):
            self.api("agents/claude/effort", {"model":"opus","effort":"ultra"})
        self.stop_service()
        self.start_service()
        agents = self.api("agents/refresh", {})["agents"]
        self.assertEqual(agents["codex"]["effort"], "xhigh")
        self.assertTrue(agents["claude"]["ultracode"])
        argv = turn_args("codex")
        self.assertEqual(argv["thread"]["model"], "laptop-test")
        self.assertEqual(argv["turn"]["effort"], "xhigh")
        self.assertEqual(turn_args("codex")["method"], "thread/resume")
        self.api("agents/codex/model", {"model":""})
        argv = turn_args("codex")
        self.assertEqual(argv["method"], "thread/start")
        self.assertNotIn("model", argv["thread"])
        self.assertIsNone(argv["turn"]["effort"])
        argv = turn_args("claude")
        self.assertEqual(argv[argv.index("--effort")+1], "xhigh")
        self.assertEqual(json.loads(argv[argv.index("--settings")+1]), {"ultracode":True})
        self.api("agents/claude/model", {"model":"haiku"})
        argv = turn_args("claude")
        self.assertNotIn("--effort", argv)
        self.assertNotIn("--settings", argv)

    def test_codex_local_status_stream_stop_and_resume(self):
        pid = self.api("projects", {"path": str(self.project), "host": "local"})["project"]["id"]

        def status():
            return self.api(f"agents/refresh?pid={pid}", {})["agents"]["codex"]["state"]

        self.assertEqual(status(), "ok")
        self.cli.with_suffix(".logged-out").touch()
        self.assertEqual(status(), "login")
        self.cli.with_suffix(".logged-out").unlink()
        self.cfg["agents"]["codex"]["bin"] = str(self.root / "absent-cli")
        self.configure()
        self.assertEqual(status(), "missing")
        self.cfg["agents"]["codex"]["bin"] = str(self.cli)
        self.configure()
        self.api(f"projects/{pid}/send", {"agent": "codex", "text": "where"})
        reply = self.wait_done(pid)
        self.assertEqual(reply["text"], str(self.project))
        self.assertEqual(reply["tools"][0]["detail"], "pwd")
        self.stop_service()
        self.start_service()
        with urllib.request.urlopen(self.url + f"/api/projects/{pid}/events?t={self.token}", timeout=8) as events:
            self.assertTrue(events.readline().startswith(b"retry:"))
            self.api(f"projects/{pid}/send", {"agent": "codex", "text": "WAIT_FOR_STOP"})
            for line in events:
                if line.startswith(b"data:"):
                    event = json.loads(line[5:])
                    if event.get("type") == "delta" and "continued" in event.get("text", ""):
                        break
            self.assertTrue(self.api(f"projects/{pid}/stop", {})["was_running"])
            self.assertTrue(self.wait_done(pid)["stopped"])

    def test_local_hermes_instances_keep_their_own_session_and_history_cursor(self):
        runtime = self.root / "hermes-python"
        runtime.write_text(f"#!{sys.executable}\n" + """import json, os, sys
from pathlib import Path
if sys.argv[-1].startswith('import importlib.util as u,sys;'):
    sys.exit(4)  # It runs its own tools.
key = Path(os.environ['HERMES_HOME']).name
def send(obj):
    print(json.dumps(obj), flush=True)
for line in sys.stdin:
    msg = json.loads(line)
    if msg['id'] == 1:
        resume = msg['method'] == 'session.resume'
        if resume and msg['params']['session_id'] != key:
            raise RuntimeError('wrong runtime')
        send({'id': 1, 'result': {'session_id': 'live', 'stored_session_id': key}})
    elif msg['id'] == 2:
        prompt = msg['params']['text']
        answer = ('resumed' if resume else 'new') + '/' + key
        if os.environ.get('HERMES_WRITE_SAFE_ROOT') == os.devnull:
            assert not resume and Path('analysis-input.txt').read_text() == 'read me'
            try:
                Path('analysis-write.txt').touch()
            except PermissionError:
                pass
            else:
                raise AssertionError('Hermes instance wrote during analysis')
            answer = 'read/' + key
        elif os.environ.get('HERMES_WRITE_SAFE_ROOT'):
            assert 'WORKTREE_TEST' in prompt and not resume and Path(os.environ['HERMES_WRITE_SAFE_ROOT']) == Path.cwd()
            Path('hermes.txt').write_text(key)
        if resume:
            assert 'other runtime message' in prompt and 'first runtime message' not in prompt
        for kind, data in [('message.delta', {'text': answer}), ('message.complete', {'text': answer})]:
            send({'method': 'event', 'params': {'session_id': 'live', 'type': kind, 'payload': data}})
""")
        runtime.chmod(0o700)
        self.cfg["agents"]["hermes"]["instances"] = [
            {"id": name, "name": name, "python": str(runtime), "home": str(self.root / name)}
            for name in ("alpha", "beta")]
        self.configure()
        pid = self.api("projects", {"path": str(self.project), "host": "local"})["project"]["id"]
        def check_catalog():
            rows = self.api("agents/refresh?pid=" + pid, {})["hermes_instances"]
            self.assertTrue({"alpha", "beta"}.issubset({r["id"] for r in rows if r["state"] == "ok"}))
        check_catalog()
        catalog = self.api("agents?pid=" + pid)
        self.assertIn("hermes:beta", catalog["operations"]["worktree"])
        self.assertIn("hermes:beta", catalog["operations"]["analysis"])
        self.api("agents/hermes/nickname", {"key": "instance:beta", "nickname": "小紫"})
        self.api(f"projects/{pid}/repository", {})
        group_request = {"mode": "worktree", "agents": ["gemini", "hermes:beta"], "mention": "小紫", "text": "WORKTREE_TEST"}
        sent = self.api(f"projects/{pid}/send", group_request)["message"]
        self.allow_writers(pid, sent["worktrees"])
        self.wait_done(pid)
        rid = sent["worktrees"]["hermes"]
        patch = self.api(f"projects/{pid}/reviews/{rid}?path=hermes.txt")["diff"]
        self.assertIn("+beta", patch)
        self.assertEqual(sent["participant_names"]["hermes"], "小紫")
        self.assertFalse((self.project / "hermes.txt").exists())
        (self.project / "analysis-input.txt").write_text("read me")
        (self.project / "release").touch()
        analysis = self.api(f"projects/{pid}/send", {**group_request, "mode": "analysis", "text": "ANALYSIS_TEST"})
        self.wait_done(pid)
        replies = self.api(f"projects/{pid}/messages")["messages"]
        reply = next(m for m in replies if m.get("request_id") == analysis["message"]["id"] and m["agent"] == "hermes")
        self.assertEqual((reply.get("text"), reply["instance_name"]), ("read/beta", "小紫"))
        for instance, prompt, expected in (("alpha", "first runtime message", "new/alpha"),
                                           ("beta", "other runtime message", "new/beta"),
                                           ("alpha", "resume please", "resumed/alpha")):
            if expected.startswith("resumed"):
                self.stop_service()
                self.start_service()
                check_catalog()
            self.api(f"projects/{pid}/send", {"agent": "hermes", "instance": instance, "text": prompt})
            answer = self.wait_done(pid)
            self.assertEqual(answer["text"], expected, answer.get("error"))
            self.assertEqual(answer["instance"], instance)
            self.assertIn("小紫" if instance == "beta" else instance, answer["instance_name"])
        with self.assertRaises(urllib.error.HTTPError):
            self.api(f"projects/{pid}/send", {"agent": "hermes", "instance": "unknown", "text": "hello"})

        # Old laptop folders keep their SSH default, but an explicit local instance stays local.
        legacy_path = self.home / "old-room"
        legacy_path.mkdir()
        legacy_id = hashlib.sha1(str(legacy_path).encode()).hexdigest()[:12]
        projects_file = self.data / "projects.json"
        existing = json.loads(projects_file.read_text())
        existing.append({"id": legacy_id, "name": "Old", "path": str(legacy_path)})
        projects_file.write_text(json.dumps(existing))
        self.cfg["agents"]["hermes"]["remote"] = "user@unavailable"
        self.configure()
        self.api(f"projects/{legacy_id}/send", {"agent": "hermes", "instance": "beta", "text": "local reply"})
        self.assertEqual(self.wait_done(legacy_id)["text"], "new/beta")

    def test_readonly_models_and_named_handoffs(self):
        runtime = self.root / "named-hermes"
        runtime.write_text(f"#!{sys.executable}\n" + """import json, os, sys
from pathlib import Path
home = Path(os.environ['HERMES_HOME'])
name = home.name
for line in sys.stdin:
    msg = json.loads(line)
    if msg['id'] == 1:
        resumed = msg['method'] == 'session.resume'
        assert not msg['params'].get('model') and not msg['params'].get('provider')
        print(json.dumps({'id':1,'result':{'session_id':'live','stored_session_id':name}}), flush=True)
    elif msg['id'] == 2:
        prompt = msg['params']['text']
        if '請檢查結果並回覆使用者' in prompt and name == 'alpha':
            answer = 'reviewed on alpha'
        elif name == 'alpha' and 'CALL_NICK' in prompt:
            assert '@小藍' in prompt
            answer = '@小藍' + chr(10) + 'VERIFY_NICK'
        else:
            answer = ('resumed/' if resumed else 'new/') + name
        print(json.dumps({'method':'event','params':{'session_id':'live','type':'message.complete',
              'payload':{'text':answer,'status':'complete'}}}), flush=True)
""")
        runtime.chmod(0o700)
        instances = []
        for name in ("alpha", "beta"):
            home = self.root / name
            home.mkdir()
            (home / "config.yaml").write_text("model:\n  default: old:7b\n  provider: custom\n")
            instances.append({"id":name, "python":str(runtime), "home":str(home), "model":"obsolete-pin"})
        self.cfg["agents"]["hermes"].update(instances=instances, model="obsolete-pin")
        self.configure()
        pid = self.api("projects", {"path":str(self.project), "host":"local"})["project"]["id"]
        def rows(refresh):
            return {x["id"]: x for x in self.api("agents/" + refresh + "?pid=" + pid, {})["hermes_instances"]}
        self.assertEqual(rows("refresh")["beta"]["model"], "old:7b")
        with self.assertRaises(urllib.error.HTTPError):
            self.api("agents/hermes/model", {"model":"something-else"})
        def rename(key, name):
            self.api("agents/hermes/nickname", {"key":"instance:" + key, "nickname":name})
        rename("alpha","紫色")
        rename("beta","小藍")
        with self.assertRaises(urllib.error.HTTPError):
            rename("beta","紫色")
        with self.assertRaises(urllib.error.HTTPError):
            rename("beta","cOdeX")
        def send(text, allow_handoff=False):
            self.api(f"projects/{pid}/send", {"agent":"claude", "text":text, "allow_handoff":allow_handoff})
            return self.wait_done(pid)
        self.assertEqual(send("@紫色：CALL_NICK", allow_handoff=True)["text"], "reviewed on alpha")
        turns = self.api(f"projects/{pid}/messages")["messages"]
        self.assertEqual([m["instance"] for m in turns], ["alpha","alpha","beta","alpha"])
        self.assertEqual([m["phase"] for m in turns[1:]], ["nickname_call","nickname_work","nickname_review"])
        self.assertEqual(turns[2]["instance_name"], "小藍")
        rename("beta","小藍二號")
        self.stop_service()
        self.start_service()
        self.assertEqual(rows("refresh")["beta"]["nickname"], "小藍二號")
        self.assertEqual(send("@小藍二號 續聊")["text"], "resumed/beta")
        (self.root / "beta/config.yaml").write_text(json.dumps({"model":{"default":"new:12b","provider":"custom"}}))
        catalog = rows("hermes/refresh")
        self.assertEqual([catalog[n]["model"] for n in ("alpha","beta")], ["old:7b","new:12b"])
        self.assertEqual(send("@小藍二號 換模型")["text"], "new/beta")
        rename("beta","")
        self.assertEqual(rows("hermes/refresh")["beta"]["nickname"], "")

    def test_remote_profile_model_and_nickname_follow_the_host(self):
        key = self.api("host/setup/key", {})["public_key"]
        self.install_test_gate(key)
        profile = self.mini.parent / ".hermes/profiles/editor"
        profile.mkdir(parents=True)
        config = profile / "config.yaml"
        config.write_text("model:\n  default: remote:7b\n  provider: custom\n")
        (profile.parent.parent / "active_profile").write_text("editor")
        target = "test@100.64.0.3"
        self.api("host/setup/connect", {"target": target})
        pr = self.api("projects", {"path":str(self.mini),"host":"host"})["project"]
        def status():
            return self.api("agents/hermes/refresh?pid=" + pr["id"], {})["agents"]["hermes"]
        remote = status()
        self.assertEqual(remote["model"], "remote:7b")
        self.api("agents/hermes/nickname", {"key":remote["nickname_key"], "nickname":"小主機"})
        self.api("agents/hermes/nickname", {"key":"native", "nickname":"小筆電"})
        info = self.api("agents/refresh?pid=" + pr["id"], {})["agents"]["hermes"]["approval"]
        self.api(f"projects/{pr['id']}/send", {"agent":"claude", "text":"@小主機：where",
                 "expected_recipient":remote["nickname_key"], "expected_approval":info["mode"],
                 "expected_remote_revision":info["remote_revision"]})
        msg = self.wait_done(pr["id"])
        self.assertEqual((msg["text"],msg["instance_name"]), (str(self.mini),"小主機"))
        with self.assertRaises(urllib.error.HTTPError):
            self.api(f"projects/{pr['id']}/send", {"agent":"claude", "text":"@小筆電 where"})
        config.write_text("model: 'remote:14b'\n")
        self.assertEqual(status()["model"], "remote:14b")
        key = remote["nickname_key"]
        catalog = self.api("agents/hermes/binding", {"key":key, "bound":False})
        self.assertEqual(catalog["host"], target)
        self.assertNotIn(key, [p["nickname_key"] for p in catalog["agents"]["hermes"]["profiles"]])
        with self.assertRaises(urllib.error.HTTPError):
            self.api(f"projects/{pr['id']}/send", {"agent":"hermes", "text":"@小主機 where"})
        self.api("agents/hermes/binding", {"key":key, "bound":True})
        self.assertEqual(status()["nickname"], "小主機")
        self.api("agents/hermes/binding", {"key":key, "bound":False})
        self.api("agents/hermes/binding", {"key":key}, method="DELETE")
        catalog = self.api("agents/hermes/refresh?pid=" + pr["id"], {})
        self.assertNotIn(key, catalog["unbound_hermes"])
        self.assertNotIn(key, [p["nickname_key"] for p in catalog["agents"]["hermes"]["profiles"]])
        self.assertEqual(catalog["agents"]["hermes"]["local"]["nickname"], "小筆電")
        self.assertTrue(config.is_file())
        self.assertEqual(self.api("projects")["projects"][0]["id"], pr["id"])

    def test_unbind_one_hermes_and_restore_after_restart(self):
        self.cfg["agents"]["hermes"]["instances"] = [{"id":"other", "name":"Second Hermes", "python":str(self.cli)}]
        self.configure()
        self.api("agents/refresh", {})
        pid = self.api("projects", {"path":str(self.project), "host":"local"})["project"]["id"]
        self.send(pid, "original chat")
        self.wait_done(pid)
        history = self.api(f"projects/{pid}/messages")["messages"]
        self.api("agents/hermes/nickname", {"key":"native", "nickname":"小紫"})
        def bind(key, enabled):
            return self.api("agents/hermes/binding", {"key":key, "bound":enabled})
        self.assertEqual(bind("native", False)["unbound_hermes"], {"native":"小紫"})
        self.stop_service()
        self.start_service()
        status = self.api("agents/refresh", {})
        self.assertIn("native", status["unbound_hermes"])
        self.assertEqual([i["id"] for i in status["hermes_instances"]], ["other"])
        with self.assertRaises(urllib.error.HTTPError):
            self.send(pid, "direct call")
        with self.assertRaises(urllib.error.HTTPError):
            self.api(f"projects/{pid}/send", {"agent":"claude", "text":"@小紫 hello"})
        self.assertEqual(history, self.api(f"projects/{pid}/messages")["messages"])
        self.assertEqual(bind("instance:other", False)["hermes_instances"], [])
        with self.assertRaises(urllib.error.HTTPError):
            self.api(f"projects/{pid}/send", {"agent":"hermes", "instance":"other", "text":"stale client"})
        self.assertEqual(bind("instance:other", True)["hermes_instances"][0]["id"], "other")
        self.assertEqual(bind("native", True)["unbound_hermes"], {})
        self.api(f"projects/{pid}/send", {"agent":"claude", "text":"@小紫 welcome back"})
        self.assertEqual(self.wait_done(pid)["instance_name"], "小紫")

    def test_permanently_delete_only_unbound_hermes(self):
        self.cfg["agents"]["hermes"]["instances"] = [{"id":"other", "python":str(self.cli)}]
        self.configure()
        self.api("agents/refresh", {})
        pid = self.api("projects", {"path":str(self.project), "host":"local"})["project"]["id"]
        self.send(pid, "keep this conversation")
        self.wait_done(pid)
        history = self.api(f"projects/{pid}/messages")["messages"]
        path = "agents/hermes/binding"
        self.api("agents/hermes/nickname", {"key":"native", "nickname":"小紫"})
        with self.assertRaises(urllib.error.HTTPError) as exc:
            self.api(path, {"key":"native"}, method="DELETE")
        self.assertEqual(exc.exception.code, 400)
        self.api(path, {"key":"native", "bound":False})
        self.api(path, {"key":"native"}, method="DELETE")
        self.api(path, {"key":"native"}, method="DELETE")  # a retried request is safe
        self.stop_service()
        self.start_service()
        catalog = self.api("agents/refresh", {})
        self.assertEqual(catalog["unbound_hermes"], {})
        self.assertEqual(catalog["deleted_hermes"], ["native"])
        self.assertEqual([i["id"] for i in catalog["hermes_instances"]], ["other"])
        for bound in [False, True]:
            with self.assertRaises(urllib.error.HTTPError):
                self.api(path, {"key":"native", "bound":bound})
        with self.assertRaises(urllib.error.HTTPError):
            self.send(pid, "stale selection")
        self.api("agents/hermes/nickname", {"key":"instance:other", "nickname":"小紫"})
        self.api(path, {"key":"instance:other", "bound":False})
        self.api(path, {"key":"instance:other"}, method="DELETE")
        catalog = self.api("agents/refresh", {})
        self.assertEqual(catalog["hermes_instances"], [])
        self.assertEqual(catalog["unbound_hermes"], {})
        self.assertTrue(self.cli.is_file())
        self.assertEqual(self.api(f"projects/{pid}/messages")["messages"], history)

    def test_unpair_host_offline_and_reconnect_with_original_history(self):
        self.install_test_gate(self.api("host/setup/key", {})["public_key"])
        first, second = "test@100.64.0.20", "test@100.64.0.21"
        def connect(target):
            self.api("host/setup/connect", {"target":target})
        def disconnect(target):
            return self.api("host/setup/disconnect", {"target":target})
        def add():
            return self.api("projects", {"host":"host", "path":str(self.mini)})["project"]["id"]
        connect(first)
        pid = add()
        self.send_remote(pid, "codex", "where")
        self.assertEqual(self.wait_done(pid)["text"], str(self.mini))
        history = self.api(f"projects/{pid}/messages")["messages"]
        authorized = self.mini.parent / ".ssh/authorized_keys"
        keys = authorized.read_bytes()
        with self.assertRaises(urllib.error.HTTPError):
            disconnect(second)
        # The host can be offline. Unbinding must work without even starting SSH.
        transport = self.ssh.read_text()
        self.ssh.write_text("#!/bin/sh\nexit 42\n")
        self.assertEqual(disconnect(first)["host"], "")
        self.stop_service()
        self.start_service()
        self.assertFalse(self.api("agents")["host"])
        self.assertEqual(authorized.read_bytes(), keys)
        self.assertEqual(self.api(f"projects/{pid}/messages")["messages"], history)
        with self.assertRaises(urllib.error.HTTPError):
            self.send(pid, "offline")
        self.ssh.write_text(transport)
        connect(second)
        self.assertNotEqual(add(), pid)
        with self.assertRaises(urllib.error.HTTPError):
            self.api(f"projects/{pid}/send", {"agent":"claude", "text":"wrong host"})
        with self.assertRaises(urllib.error.HTTPError):
            self.api(f"projects/{pid}/files?name=wrong-host.txt", {"test":"wrong host"})
        disconnect(second)
        connect(first)
        self.assertEqual(add(), pid)
        self.send_remote(pid, "codex", "resume")
        self.assertEqual(self.wait_done(pid)["text"], "continued")

    def test_add_existing_keeps_unmarked_room_and_history(self):
        pid = hashlib.sha1(str(self.project).encode()).hexdigest()[:12]
        legacy = {"path": str(self.project), "name": "Old", "id": pid}
        (self.data / "projects.json").write_text(json.dumps([legacy]))
        self.cfg["agents"]["hermes"]["remote"] = "user@unavailable"
        self.configure()
        self.assertEqual(self.api("projects", {"host":"local", "path":str(self.project)})["project"], legacy)
        self.assertFalse(self.api(f"projects/{pid}/messages")["hermes_files"])
        with self.assertRaises(urllib.error.HTTPError) as exc:
            self.send(pid, "hello")
        self.assertEqual(exc.exception.code, 409)
        self.assertIn("連不上", json.load(exc.exception)["error"])
        self.assertEqual(self.api(f"projects/{pid}/messages")["messages"], [])

    def test_legacy_antigravity_session_continues(self):
        self.stop_service()
        pid = hashlib.sha1(str(self.project).encode()).hexdigest()[:12]
        legacy = {"id": pid, "path": str(self.project), "name": "Existing"}
        (self.data / "projects.json").write_text(json.dumps([legacy]))
        self.cfg["agents"]["gemini"].update(model="gemini-test", effort="low")
        self.configure()
        saved = [{"id": "old-user", "role": "user", "agent": "gemini", "text": "先前的問題", "ts": 1},
                 {"id": "old-reply", "role": "agent", "agent": "gemini", "text": "先前的回覆", "ts": 2}]
        room = self.data / "rooms" / pid
        room.mkdir(parents=True)
        (room / "chat.jsonl").write_text("".join(json.dumps(m) + "\n" for m in saved))
        (room / "state.json").write_text(json.dumps({"sessions": {"gemini": "old-conversation"}, "seen": {"gemini": 2}}))
        self.start_service()
        self.assertEqual(self.api(f"projects/{pid}/messages")["messages"], saved)
        self.api(f"projects/{pid}/send", {"agent": "gemini", "text": "續聊"})
        self.assertFalse(self.wait_done(pid).get("error"))
        self.assertEqual(self.api(f"projects/{pid}/messages")["messages"][:2], saved)
        calls = dict(json.loads(line) for line in (self.project / "d4-calls").read_text().splitlines())
        self.assertEqual(calls["session/resume"]["sessionId"], "old-conversation")
        self.assertEqual(calls["session/set_mode"]["modeId"], "default")
        self.assertEqual(calls["session/set_model"]["modelId"], "gemini-test")
        self.assertEqual(calls["session/set_config_option"]["configId"], "thought_level")
        self.assertEqual(calls["session/set_config_option"]["value"], "low")

    def enable_pairing_transport(self):
        # Stand in for the SSH login only. Run the bundled installer and the actual
        # forced command independently, under a disposable host home without a checkout.
        host = self.mini.parent
        self.ssh.write_text(f"""#!{sys.executable}
import os, shlex, sys
from pathlib import Path
home = Path({str(host)!r})
os.environ["HOME"] = str(home)
if sys.argv[-1].startswith("/bin/sh -c "):
    silent = "BatchMode=yes" in sys.argv
    assert ("StrictHostKeyChecking=yes" if silent else "StrictHostKeyChecking=ask") in sys.argv and "-i" not in sys.argv
    with (home / "installs").open("a") as log:
        log.write("silent\\n" if silent else "terminal\\n")
    if silent and (home / "needs-password").exists():
        sys.exit("Permission denied (publickey,password).")
    os.environ["SSH_CONNECTION"] = (home / "peer").read_text() + " 5555 100.64.0.20 22"
    os.execv("/bin/sh", ["/bin/sh", "-c", sys.argv[-1]])
assert "IdentitiesOnly=yes" in sys.argv and "BatchMode=yes" in sys.argv
pub = Path(sys.argv[sys.argv.index("-i") + 1] + ".pub").read_text().split()[1]
entry = next(line for line in (home / ".ssh/authorized_keys").read_text().splitlines() if shlex.split(line)[1:3] == ["ssh-ed25519", pub])
assert entry.startswith('from="' + (home / "peer").read_text() + '",')
forced = shlex.split(entry)[0].split("command=", 1)[1].split(",no-port-forwarding")[0]
os.environ["SSH_ORIGINAL_COMMAND"] = sys.argv[-1]
os.execv("/bin/sh", ["/bin/sh", "-c", forced])
""")
        (host / "peer").write_text("100.64.0.2")
        hermes = host / ".local/bin/hermes"
        hermes.parent.mkdir(parents=True)
        shutil.copy2(self.cli, hermes)
        shutil.copy2(self.cli, hermes.with_name("codex"))

    def pairing_result(self):
        for _ in range(120):
            job = self.api("host/setup/pair")
            if job["state"] != "working":
                return job
            time.sleep(.05)
        self.fail("Pairing never finished")

    def test_automatic_pairing_retry_and_reconnect(self):
        target = {"target": "test@mini.example"}
        self.assertEqual(self.api("host/setup/pair"), {})
        self.api("host/setup/pair", target)
        self.assertEqual(self.pairing_result()["state"], "error")
        self.assertEqual(self.api("agents")["host"], "")

        self.enable_pairing_transport()
        host = self.mini.parent
        keys = host / ".ssh/authorized_keys"
        keys.parent.mkdir()
        pub = (self.home / ".ssh/agentroom_host.pub").read_bytes().split()
        other = b"ssh-ed25519 OtherPublicKey comment mentions " + b" ".join(pub[:2]) + b"\n"
        keys.write_bytes(other)
        start = self.api("host/setup/pair", target)
        self.assertEqual(self.api("host/setup/pair", target)["id"], start["id"])
        result = self.pairing_result()
        self.assertEqual(result["state"], "ready", result)
        self.assertEqual(self.api("host/browse")["path"], str(host))
        self.assertEqual(self.api("agents")["host"], target["target"])
        first = keys.read_bytes()
        self.assertTrue(first.startswith(other + b'from="100.64.0.2",command='))
        self.assertIn(b'no-port-forwarding,no-X11-forwarding,no-agent-forwarding,no-pty ssh-ed25519 ', first)
        self.assertFalse((host / ".ssh/agentroom_host").exists())
        (host / "peer").write_text("100.64.0.8")
        self.api("host/setup/pair", target)
        result = self.pairing_result()
        self.assertEqual(result["state"], "ready", result)
        self.assertEqual(keys.read_bytes(), first.replace(b"100.64.0.2", b"100.64.0.8"))
        self.stop_service()
        self.start_service()
        self.assertEqual(self.api("host/browse")["path"], str(host))
        custom = keys.read_bytes().replace(b',command=', b',restrict,command=')
        keys.write_bytes(custom)
        self.api("host/setup/pair", target)
        self.assertEqual(self.pairing_result()["state"], "error")
        self.assertEqual(keys.read_bytes(), custom)

    def test_app_update_refreshes_the_remote_gate_without_a_prompt(self):
        target = {"target": "test@mini.example"}
        self.api("host/setup/key", {})
        self.enable_pairing_transport()
        host = self.mini.parent
        gate, installs = host / ".agentroom-remote", host / "installs"
        self.api("host/setup/pair", target)
        self.assertEqual(self.pairing_result()["state"], "ready")
        pid = self.api("projects", {"host": "host", "path": str(self.mini)})["project"]["id"]
        self.api(f"agents/refresh?pid={pid}", {})
        self.assertEqual(installs.read_text(), "terminal\n")  # a current gate is left alone
        keys = (host / ".ssh/authorized_keys").read_bytes()

        def age_gate():
            # Gates from before group replies report neither a version nor the group capability.
            self.stop_service()
            (gate / "ssh_group.py").unlink()
            script = gate / "gate.py"
            script.chmod(0o700)
            script.write_text(script.read_text().replace("dict(agent_status(), gate_version=GATE_VERSION)", "agent_status()"))

        def settled(count):
            for _ in range(400):
                if len(installs.read_text().splitlines()) == count and self.api("host/setup/pair").get("state") != "working":
                    return self.api("host/setup/pair")
                time.sleep(.05)
            self.fail(installs.read_text())

        age_gate()
        self.start_service()
        self.assertEqual(settled(2)["state"], "ready")
        self.assertEqual(installs.read_text(), "terminal\nsilent\n")
        self.assertTrue((gate / "ssh_group.py").exists())
        self.assertEqual((host / ".ssh/authorized_keys").read_bytes(), keys)
        catalog = self.api(f"agents/refresh?pid={pid}", {})
        self.assertTrue(catalog["group_revision"])
        self.assertFalse(catalog["host_updating"])

        # Without a passwordless login, try once and leave the prompt to the user.
        age_gate()
        (host / "needs-password").touch()
        self.start_service()
        failed = settled(3)
        self.assertEqual(failed["state"], "error")
        self.assertIn("登入一次", failed["error"])
        self.assertFalse(self.api(f"agents/refresh?pid={pid}", {})["group_revision"])
        self.assertEqual(len(installs.read_text().splitlines()), 3)
        self.api("host/setup/pair", target)
        self.assertEqual(settled(4)["state"], "ready")
        self.assertTrue(self.api(f"agents/refresh?pid={pid}", {})["group_revision"])

    def test_gate_version_follows_the_installed_files(self):
        # Paired hosts only update when GATE_VERSION rises. If this fails, raise it, then copy the new pair here.
        digest = hashlib.sha256()
        for name in pairing.GATE_FILES:
            digest.update(name.encode() + b"\0" + (ROOT / name).read_bytes() + b"\0")
        self.assertEqual((GATE_VERSION, digest.hexdigest()[:16]), (13, "8656f5376ac7a20a"))


if __name__ == "__main__":
    unittest.main()
