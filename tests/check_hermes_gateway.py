"""Optional offline check against a native Hermes Python or a local Docker image.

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
                dict(command="echo " + name, description="offline check", allow_permanent=True))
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


def check(args, temp):
    native = args.native_python
    cwd = temp if native else "/tmp"
    req = gateway_request({"python": native or "python"}, "check", None, cwd, os.environ, interactive=True)
    source = req["argv"][-1].replace("    entry.main()", FIXTURE + "\n    entry.main()")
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
    target.add_argument("--image", default=IMAGE)
    with tempfile.TemporaryDirectory() as temp:
        check(parser.parse_args(), temp)
