"""Optional check against an installed Hermes whose turns run in its shared gateway.

Starts that Hermes with a disposable home and a loopback model that asks for one
command. The user's Hermes home, gateway and models are never contacted, and a
sandbox denies writes to that home and to the installation.

    python3 tests/check_hermes_attached.py ~/.local/bin/hermes
"""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))
from adapters import Acc, hermes_parse
from approvals import RunApprovals
import hermes_approval_scope
import hermes_stdio


class Model(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b'{"data": []}')

    def do_POST(self):
        messages = json.loads(self.rfile.read(int(self.headers["Content-Length"]))).get("messages")
        if not messages:
            return self.send_error(404)
        last = max(i for i, m in enumerate(messages) if m["role"] == "user")
        text, done = str(messages[last]["content"]), [m for m in messages[last:] if m["role"] == "tool"]
        commands = json.loads(text[text.index("RUN ") + 4:].splitlines()[0]) if "RUN " in text and not done else []
        delta = {"role": "assistant", "content": None if commands else "turn finished"}
        if commands:
            delta["tool_calls"] = [{"index": i, "id": f"call-{time.time_ns()}-{i}", "type": "function", "function": {
                "name": "terminal", "arguments": json.dumps({"command": c})}} for i, c in enumerate(commands)]
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        for body, finish in ((delta, None), ({}, "tool_calls" if commands else "stop")):
            frame = {"id": "local", "object": "chat.completion.chunk", "created": 1, "model": "stub",
                     "choices": [{"index": 0, "delta": body, "finish_reason": finish}]}
            self.wfile.write(("data: " + json.dumps(frame) + "\n\n").encode())
        self.wfile.write(b"data: [DONE]\n\n")


def confine(argv, home):
    """macOS only. Outside the temporary folders, allow just the lease any running Hermes takes on its packages."""
    allowed = [home, Path(tempfile.gettempdir()).resolve(), Path("/private/tmp"), Path("/dev"),
               *(Path.home() / ".hermes/installs").glob("*/leases")]
    paths = " ".join("(subpath " + json.dumps(str(p)) + ")" for p in allowed)
    return ["/usr/bin/sandbox-exec", "-p",
            "(version 1)(allow default)(deny file-write*)(allow file-write* " + paths + ")", *argv]


def borrow_dependencies(state):
    """Point the disposable home at the installed packages. Its own locks and records are copies."""
    real = Path.home() / ".hermes"
    (state / "tools").mkdir()
    for item in (real / "tools").iterdir():
        (state / "tools" / item.name).symlink_to(item)
    for install in (real / "installs").iterdir():
        copy = state / "installs" / install.name
        copy.mkdir(parents=True)
        for item in install.iterdir():
            if item.name in ("environments", "test-environment", "pm-runtime"):
                (copy / item.name).symlink_to(item)
            elif item.is_dir():
                shutil.copytree(item, copy / item.name, symlinks=True)
            else:
                shutil.copy2(item, copy / item.name)


@contextmanager
def hermes(binary, home, state, **approvals):
    """That installation's gateway, owning only `state`."""
    model = ThreadingHTTPServer(("127.0.0.1", 0), Model)
    threading.Thread(target=model.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{model.server_port}/v1"
    state.mkdir(mode=0o700, parents=True, exist_ok=True)
    borrow_dependencies(state)
    config = {"gateway": {"multiplex_profiles": False}, "approvals": {"mode": "manual", "timeout": 60, **approvals},
              "model": {"provider": "custom", "default": "stub", "base_url": url, "api_key": "loopback-only"},
              "auxiliary": {"title_generation": {"enabled": False}}}
    (state / "config.yaml").write_text(json.dumps(config))
    env = {"PATH": os.environ["PATH"], "LANG": "en_US.UTF-8", "HOME": str(home), "HERMES_HOME": str(state),
           "HERMES_DISABLE_LAZY_INSTALLS": "1"}
    argv = json.loads(subprocess.run([binary, "--print-runtime-command", "--module", "gateway.run"], env=env,
                                     stdin=subprocess.DEVNULL, capture_output=True, check=True, timeout=20).stdout)
    with open(home / "gateway.log", "wb") as log:
        proc = subprocess.Popen(confine(argv, home), env=env, cwd=home, stdin=subprocess.DEVNULL,
                                stdout=log, stderr=log, start_new_session=True)
        try:
            ready = ("import json,sys;from hermes_cli.gateway_runtime import *;"
                     f"r=discover_gateway_endpoint({str(state)!r});sys.exit(r.state != 'ready')")
            command = confine(hermes_approval_scope.command(hermes_approval_scope.interpreter(binary, env), ready), home)
            for _ in range(60):
                if proc.poll() is not None:
                    raise RuntimeError((home / "gateway.log").read_text()[-3000:])
                if subprocess.run(command, env=env, stderr=subprocess.DEVNULL).returncode == 0:
                    break
                time.sleep(.3)
            else:
                raise RuntimeError("gateway not ready: " + (home / "gateway.log").read_text()[-3000:])
            yield env
        finally:
            proc.send_signal(signal.SIGINT)
            try:
                proc.wait(20)
            except subprocess.TimeoutExpired:
                pass
            try:
                os.killpg(proc.pid, signal.SIGKILL)  # And any helper it left behind.
            except ProcessLookupError:
                pass
            proc.wait()
            model.shutdown()
            model.server_close()


def turn(binary, env, cwd, commands, decide, *, session=None, interrupt=None):
    """Run one turn through the shipped adapter and driver.

    `decide(command, number)` answers a card, or leaves it open with None.
    `interrupt(proc, stop, asked)` runs beside the turn.
    """
    source = Path(hermes_approval_scope.__file__).read_text(encoding="utf-8")
    argv = hermes_approval_scope.command(hermes_approval_scope.interpreter(binary, env), source)
    proc = subprocess.Popen(confine(argv + ["--require-approval"], Path(env["HOME"])), env=env, cwd=cwd, stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True)
    stopped, asked, cards = threading.Event(), threading.Event(), []

    def event(kind, record):
        if kind != "approval_requested":
            return
        cards.append(record["tool_input"]["command"])
        asked.set()
        choice = decide(cards[-1], len(cards))
        if choice:
            threading.Thread(target=inbox.decide, args=(record["approval_id"], choice)).start()

    inbox = RunApprovals("test", "run", "hermes", "hermes:test", str(cwd), ("allow_once", "deny", "allow_run"), event)
    acc, tail = Acc(lambda _: None, lambda _: None), []
    prompt = "RUN " + json.dumps(commands)
    request = {"cwd": str(cwd), "session": session, "prompt": prompt, "profile": "default"}
    if interrupt:
        threading.Thread(target=interrupt, args=(proc, stopped.set, asked), daemon=True).start()
    hermes_stdio.run(proc, prompt, inbox, acc, hermes_parse, 40, stopped.is_set, tail, None, request=request)
    return acc, [a["status"] for a in inbox.snapshot()], cards, tail


def check_decisions(binary, root):
    work = root / "project"
    work.mkdir()

    def removal(name):
        (work / name).mkdir()
        return "rm -r -- " + str(work / name)

    # The chat platform's approver list must not decide who answers this connection's cards.
    with hermes(binary, root, root / ".hermes", timeout=5, approvers=["1"], approvers_only=True) as env:
        def run(*args, **kwargs):
            return turn(binary, env, kwargs.pop("cwd", work), *args, **kwargs)

        acc, status, cards, tail = run([removal("denied")], lambda *_: "deny")
        assert status == ["denied"] and (work / "denied").is_dir() and acc.completed, (status, acc.error, tail)
        session = acc.session_id
        print("denied: not run", flush=True)

        acc, status, cards, tail = run([removal("allowed")], lambda *_: "allow_once", session=session)
        assert status == ["allowed"] and not (work / "allowed").exists(), (status, acc.error, tail)
        assert acc.completed and acc.session_id == session
        print("allowed: run, in the resumed session", flush=True)

        two = [removal("one"), removal("two")]
        acc, status, cards, tail = run(two, lambda command, _: "allow_once" if command == two[1] else "deny")
        assert sorted(cards) == sorted(two) and (work / "one").is_dir() and not (work / "two").exists(), (cards, status, acc.error)
        print("two cards: each answer reached its own command", flush=True)

        counted = removal("again") + "; echo ran >> " + str(work / "count")
        acc, status, cards, tail = run([counted] * 2, lambda _, n: "allow_once" if n == 1 else "deny")
        ran = (work / "count").read_text().count("ran")
        assert ran == status.count("allowed") == 1, (ran, cards, status, acc.error)
        print("identical commands: one grant ran one command,", len(cards), "card(s)", flush=True)

        acc, status, cards, tail = run([removal("expired")], lambda *_: None)
        assert (work / "expired").is_dir() and status not in (["allowed"], ["pending"]), (status, acc.error, tail)
        print("expired in Hermes: not run,", status, acc.error or "turn finished", flush=True)

        def stop(proc, stopping, asked):
            asked.wait(20)
            stopping()

        acc, status, cards, tail = run([removal("stopped")], lambda *_: None, session=session, interrupt=stop)
        assert cards and (work / "stopped").is_dir() and "allowed" not in status, (cards, status)
        acc, status, cards, tail = run([], lambda *_: None, session=session)
        assert acc.completed, ("the stopped turn still holds the session", acc.error, tail)
        print("stopped at a card: turn withdrawn, session free again", flush=True)

        def stop_later(proc, stopping, asked):
            while (work / "running").exists():
                time.sleep(.05)
            stopping()

        late = removal("running") + "; sleep 3; touch " + str(work / "late")
        started = time.monotonic()
        acc, status, cards, tail = run([late], lambda *_: "allow_once", interrupt=stop_later)
        time.sleep(max(0, 5 - (time.monotonic() - started)))
        assert not (work / "running").exists() and not (work / "late").exists(), "command outlived Stop"
        print("stopped while running: command ended", flush=True)

        def kill(proc, stopping, asked):
            asked.wait(20)
            os.killpg(proc.pid, signal.SIGKILL)

        acc, status, cards, tail = run([removal("killed")], lambda *_: None, interrupt=kill)
        time.sleep(6)
        assert acc.error and (work / "killed").is_dir(), (status, acc.error)
        print("connection lost at a card: not run after Hermes' own timeout", flush=True)

        other = root / "other"
        other.mkdir()
        acc, *_ = run([], lambda *_: None, session=session, cwd=other)
        assert acc.session_missing and not acc.completed, acc.error
        acc, *_ = run([], lambda *_: None, session="local-" + "0" * 64)
        assert acc.session_missing, acc.error
        print("another folder's or a missing session is never reused", flush=True)


def check_unattended(binary, root):
    with hermes(binary, root, root / ".hermes", mode="off") as env:
        target = root / "kept"
        target.mkdir()
        acc, status, cards, tail = turn(binary, env, root, ["rm -r -- " + str(target)], lambda *_: "deny")
        assert acc.error and "approvals.mode" in acc.error and target.is_dir() and not cards, (acc.error, tail)
        print("approvals off: refused before the prompt was sent", flush=True)


def check_service(binary, _):
    """AgentRoom's HTTP service, the installed gate and this Hermes. Only the SSH transport is simulated."""
    from test_remote_approvals import RemoteService

    service = RemoteService()
    try:
        service.setUp()
        home = service.mini.parent
        for name in ("hermes", "python"):
            (home / ".local/bin" / name).unlink()
        (home / ".local/bin/hermes").symlink_to(binary)
        if (home / ".hermes").exists():
            shutil.rmtree(home / ".hermes")
        with hermes(binary, home, home / ".hermes"):
            catalog = service.api("agents/refresh?pid=" + service.pid, {})
            info = catalog["agents"]["hermes"]["approval"]
            service.assertEqual(info["mode"], "ssh_interactive", info)
            for operation, agents in catalog["operations"].items():
                service.assertNotIn("hermes", agents, operation)
            body = dict(service.body, agent="hermes", expected_recipient=info["route"]["key"],
                        expected_remote_revision=info["remote_revision"])
            for decision, kept in (("deny", True), ("allow_once", False)):
                target = service.mini / decision
                target.mkdir()
                command = "rm -r -- '" + str(target) + "'"
                service.api(service.base + "send", dict(body, text="RUN " + json.dumps([command])))
                card, = service.cards()
                service.assertEqual(card["tool_input"]["command"], command)
                service.assertTrue(target.is_dir())
                service.decide(card, decision)
                message = service.wait_done(service.pid)
                service.assertNotIn("error", message)
                service.assertEqual(target.is_dir(), kept)
            target.mkdir()
            service.api(service.base + "send", dict(body, text="RUN " + json.dumps([command])))
            service.cards()
            service.api(service.base + "stop", {})
            service.assertTrue(service.wait_done(service.pid)["stopped"])
            time.sleep(1)
            service.assertTrue(target.is_dir())
        print("through AgentRoom and its gate: deny, allow and stop all held; file-restricted modes not offered", flush=True)
    finally:
        service.doCleanups()


if __name__ == "__main__":
    binary = os.path.expanduser(sys.argv[1])
    with ThreadPoolExecutor() as pool:
        temps = [tempfile.TemporaryDirectory(prefix="arh") for _ in range(3)]
        try:
            for result in [pool.submit(check, binary, Path(temp.name).resolve())
                           for check, temp in zip((check_decisions, check_unattended, check_service), temps)]:
                result.result()
        finally:
            for temp in temps:
                temp.cleanup()
