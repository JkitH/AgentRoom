"""End-to-end project routing tests with disposable rooms, CLI and SSH transport."""
import hashlib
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

# Never consult the developer's installed CLIs, credentials or gate.
CLI = '''#!/usr/bin/env python3
import json, os, sys, time
from pathlib import Path
if sys.argv[1:] == ["auth", "status"]:
    print('{"loggedIn":true}')
elif sys.argv[1:] == ["models"]:
    print("gemini-test")
elif sys.argv[1:] == ["--version"]:
    print("Hermes test")
else:
    prompt = sys.stdin.read()
    print(json.dumps({"type":"text","text":"working"}), flush=True)
    if "WAIT_FOR_STOP" in prompt:
        time.sleep(15)
    print(json.dumps({"type":"result","text":str(Path.cwd()),"session_id":"test-session"}), flush=True)
'''

class Locations(unittest.TestCase):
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
        self.cli.chmod(0o700)
        self.ssh = self.root / "ssh"
        self.ssh.write_text("#!/bin/sh\nexit 42\n")
        self.ssh.chmod(0o700)
        self.bin = self.root / "bin"
        self.bin.mkdir()
        opener = self.bin / "open"
        opener.write_text('#!/bin/sh\n[ "$1" = -a ] && [ "$2" = Terminal ] || exit 1\n"$3" </dev/null &\n')
        opener.chmod(0o700)
        self.cfg = {"agents": {a: {"bin": str(self.cli)} for a in ("claude", "gemini", "hermes")}}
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
        env = dict(os.environ, HOME=str(self.home), AGENTROOM_DATA=str(self.data), AGENTROOM_SSH=str(self.ssh),
                   PATH=str(self.bin) + os.pathsep + os.environ["PATH"], AGENTROOM_PORT=str(port), AGENTROOM_HOST="127.0.0.1",
                   AGENTROOM_SKILLS_HOME=str(self.home), PYTHONDONTWRITEBYTECODE="1")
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

    def api(self, path, body=None):
        req = urllib.request.Request(self.url + "/api/" + path, headers={"X-AgentRoom-Token": self.token},
                                     data=json.dumps(body).encode() if body is not None else None)
        with urllib.request.urlopen(req, timeout=5) as response:
            return json.load(response)

    def send(self, pid, text):
        return self.api(f"projects/{pid}/send", {"agent": "hermes", "text": text})

    def wait_done(self, pid):
        for _ in range(100):
            room = self.api(f"projects/{pid}/messages")
            if room["running"] is None:
                return room["messages"][-1]
            time.sleep(.05)
        self.fail("Turn did not finish")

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
        gate = host / ".agentroom-remote/gate.py"
        self.ssh.write_text(f"""#!{sys.executable}
import os, sys
os.environ.update(HOME={str(host)!r}, SSH_ORIGINAL_COMMAND=sys.argv[-1])
os.execv(sys.executable, [sys.executable, {str(gate)!r}])
""")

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
        self.send(remote["id"], "where")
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

    def test_add_existing_keeps_unmarked_room_and_history(self):
        pid = hashlib.sha1(str(self.project).encode()).hexdigest()[:12]
        legacy = {"path": str(self.project), "name": "Old", "id": pid}
        (self.data / "projects.json").write_text(json.dumps([legacy]))
        self.cfg["agents"]["hermes"]["remote"] = "user@unavailable"
        self.configure()
        self.assertEqual(self.api("projects", {"host":"local", "path":str(self.project)})["project"], legacy)
        self.assertFalse(self.api(f"projects/{pid}/messages")["hermes_files"])
        self.send(pid, "hello")
        self.assertIn("42", self.wait_done(pid)["error"])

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
    assert "StrictHostKeyChecking=ask" in sys.argv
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


if __name__ == "__main__":
    unittest.main()
