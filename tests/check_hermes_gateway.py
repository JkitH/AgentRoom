"""Optional offline check against a native Hermes Python, the gate or a local Docker image.

No mounts or model calls. Keep the installation's TUI server, native approval queue,
event redaction and JSON-RPC dispatcher. Replace only the prompt handler.
"""
import argparse
from pathlib import Path
import os
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))
from adapters import Acc, hermes_parse
from approvals import RunApprovals
from hermes_instances import IMAGE, gateway_request
import hermes_stdio


FIXTURE = '''
    import threading
    from tui_gateway import server

    @server.method("prompt.submit")
    def prompt(rid, params):
        sid = params["session_id"]
        key = server._sessions[sid]["session_key"]
        seen = threading.Event()
        answers = {}

        def ask(name):
            def notify(data):
                server._emit_approval_request(sid, data)
                if name == "first":
                    seen.set()

            result = approval._await_gateway_decision(key, notify,
                dict(command="echo same" if identical else "echo " + name,
                     description="offline check", allow_permanent=True))
            answers[name] = result["choice"]

        def work():
            first = threading.Thread(target=ask, args=("first",))
            first.start()
            seen.wait(5)
            ask("second")
            first.join()
            answer = answers["first"] + " " + answers["second"]
            server._emit("message.complete", sid, {"text": answer})

        threading.Thread(target=work, daemon=True).start()
        return server._ok(rid, {})
'''


def offline_source(source, *, identical=False):
    marker = "    entry.main()"
    if source.count(marker) != 1:
        raise RuntimeError("Cannot install offline Hermes prompt fixture")
    return source.replace(marker, f"    identical = {identical}\n" + FIXTURE + "\n" + marker)


def check_gate(binary):
    """Real AgentRoom HTTP service, installed gate and TUI. Only SSH transport and prompt are simulated."""
    from test_remote_approvals import RemoteService

    service = RemoteService()
    try:
        service.setUp()
        cli = service.peer.with_name("hermes")
        cli.unlink()
        cli.symlink_to(Path(binary).expanduser().absolute())
        # Modify only the temporary gate's copy. Never write to the Hermes installation.
        adapter = service.gate / "hermes_approval_scope.py"
        adapter.chmod(0o600)
        adapter.write_text(offline_source(adapter.read_text(), identical=True))
        agents = service.api("agents/refresh?pid=" + service.pid, {})["agents"]
        info = agents["hermes"]["approval"]
        service.assertEqual(info["mode"], "ssh_interactive")
        body = dict(service.body, agent="hermes", expected_recipient=info["route"]["key"],
                    expected_remote_revision=info["remote_revision"])
        service.api(service.base + "send", body)
        first, second = service.cards(2)
        for card in (first, second):
            service.assertEqual(card["tool_input"]["command"], "echo same")
            service.assertEqual(card["profile"], "default")
        service.decide(second, "allow_once")
        service.assertEqual(service.cards()[0]["approval_id"], first["approval_id"])
        service.decide(first, "deny")
        message = service.wait_done(service.pid)
        service.assertNotIn("error", message)
        service.assertEqual(message["text"], "deny once")
        service.assertEqual([a["status"] for a in message["approvals"]], ["denied", "allowed"])
        print("Hermes via gate: reversed two identical requests, first denied, second granted once.")
    finally:
        service.doCleanups()


def check(args, temp):
    if args.gate_hermes:
        return check_gate(args.gate_hermes)
    native = args.native_python
    cwd = temp if native else "/tmp"
    req = gateway_request({"python": native or "python"}, "check", None, cwd, os.environ, interactive=True)
    source = offline_source(req["argv"][-1])
    if native:
        cmd = [*req["argv"][:-1], source]
        env = dict(PATH=os.environ["PATH"], HOME=temp, HERMES_HOME=temp + "/hermes", TMPDIR=temp)
    else:
        cmd = ["docker", "run", "-i", "--rm", "--pull=never", "--network", "none", "--read-only",
               "--tmpfs", "/tmp", "--user", "hermes", "--env", "HOME=/tmp", "--env", "HERMES_HOME=/tmp/hermes",
               "--entrypoint", "python", args.image, "-I", "-B", "-c", source]
        env = None
    proc = subprocess.Popen(cmd, env=env, cwd=temp, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, start_new_session=True)
    ids = {}

    def event(kind, record):
        if kind == "approval_requested":
            command = record["tool_input"]["command"]
            ids[command] = record["approval_id"]
            if command == "echo second":
                inbox.decide(ids[command], "allow_once")
        if kind == "approval_resolved" and record["decision"] == "allow_once":
            inbox.decide(ids["echo first"], "deny")

    inbox = RunApprovals("test", "run", "hermes", "hermes:test", cwd,
                         ("allow_once", "deny", "allow_run"), event)
    acc = Acc(lambda _: None, lambda _: None)
    tail = []
    hermes_stdio.run(proc, "check", inbox, acc, hermes_parse, 25, lambda: False, tail, None, request=req)
    assert proc.returncode == 0 and acc.completed and acc.final == "deny once", (proc.returncode, acc.error, acc.final, tail)
    assert [a["status"] for a in inbox.snapshot()] == ["denied", "allowed"]
    print("Hermes native queue: reversed two approvals, first denied, second granted once.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    target = parser.add_mutually_exclusive_group()
    target.add_argument("--native-python")
    target.add_argument("--gate-hermes", metavar="PATH", help="Installed Hermes executable for a disposable gate")
    target.add_argument("--image", default=IMAGE)
    with tempfile.TemporaryDirectory() as temp:
        check(parser.parse_args(), temp)
