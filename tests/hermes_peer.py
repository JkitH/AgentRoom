#!/usr/bin/env python3
"""Deterministic native Python / docker exec peers for HTTP and browser tests."""
import json
import os
from pathlib import Path
import sys


def send(msg):
    print(json.dumps(msg), flush=True)


args = sys.argv[1:]
if args[-1].startswith("import importlib.util as u,sys;"):
    # By default this peer stands for a Hermes that runs its own tools.
    sys.exit(3 if (Path.home() / "hermes-shared-gateway").exists() else 0)
docker = Path(sys.argv[0]).name == "docker-peer"
if docker:
    if args[0] == "ps":
        send({"image": "hermes-agent:latest", "name": "test-box", "state": "running"})
        sys.exit()
    if args[0] == "inspect":
        send([{"Type": "bind", "Source": str(Path.home() / "demo"), "Destination": "/workspace", "RW": True}])
        sys.exit()
    if args[0] != "exec" or "--workdir" not in args:
        sys.exit()
    assert args[args.index("--workdir") + 1] == "/workspace"
assert "HERMES_YOLO_MODE" not in os.environ
remote = args[-1] in ("--probe", "--require-approval")
flag = args.pop() if remote else None
assert "agentroom.approval.respond" in args[-1]
if remote:
    assert args[:3] == ["-I", "-B", "-c"]
    if flag == "--probe":
        print("agentroom-approvals-v1")
        sys.exit()
mode = Path("d3-mode").read_text() if Path("d3-mode").exists() else "where"
sid = "live"
first, second, third = ("a" * 32, "b" * 32, "c" * 32)


def receive():
    line = sys.stdin.readline()
    if not line:
        sys.exit()
    return json.loads(line)


def event(kind, data, session=sid):
    send({"method": "event", "params": {"session_id": session, "type": kind, "payload": data}})


def ask(token, **options):
    data = dict(command="echo <img src=x onerror=window.injected=true> 繁體檔名", description="Check <file>",
                agentroom_id=token, choices=["once", "session", "always", "deny"])
    data.update(options)
    event("approval.request", data)


def answer(token, resolved=1, complete_first=False):
    reply = receive()
    choice = reply["params"]["choice"]
    assert reply["id"] == token and reply["method"] == "agentroom.approval.respond"
    assert reply["params"] == dict(agentroom_id=token, session_id=sid, choice=choice)
    assert choice in ("once", "deny")
    if complete_first:
        event("message.complete", {"text": "done"})
    send({"id": token, "result": {"agentroom_id": token, "resolved": resolved}})
    if choice == "once" and resolved == 1:
        Path("allowed-" + token[0]).touch()


create = receive()
assert create["method"] in ("session.create", "session.resume")
if remote:
    profile = create["params"]["profile"]
    home = Path.home() / ".hermes"
    assert Path(os.environ["HERMES_HOME"]) == (home if profile == "default" else home / "profiles" / profile)
    assert os.environ["TERMINAL_CWD"] == create["params"]["cwd"] == os.getcwd()
if create["method"] == "session.resume":
    assert create["params"]["session_id"] == "stored"
    if mode == "missing":
        send({"id": 1, "error": {"code": 4007, "message": "session not found"}})
        sys.exit()
send({"id": 1, "result": {"session_id": sid, "stored_session_id": "stored"}})
assert receive()["method"] == "prompt.submit"
send({"id": 2, "result": {}})
event("approval.request", {}, "foreign")
if mode == "where":
    event("message.complete", {"text": os.getcwd()})
    sys.exit()
if mode == "secret":
    event("secret.request", {"description": "do not show"})
elif mode == "unsupported":
    ask(None)
elif mode == "malformed":
    ask(first, command=[])
elif mode == "restricted":
    ask(first, choices=["once", "deny"], smart_denied=True)
    answer(first)
elif mode == "overlap":
    ask(first)
    ask(second)
    answer(second)
    answer(first)
elif mode == "scope":
    ask(first)
    answer(first)
    ask(second)
    answer(second)
    ask(third, choices=["once", "deny"], smart_denied=True)
    answer(third)
elif mode == "expired":
    ask(first)
    event("agentroom.approval.expired", {"agentroom_id": first})
    ask(second)
    answer(second)
elif mode == "noack":
    ask(first)
    receive()
    sys.exit(1)
elif mode == "invalid-ack":
    ask(first)
    receive()
    send({"id": first, "result": {"agentroom_id": second, "resolved": 1}})
elif mode == "premature":
    ask(first)
elif mode == "handoff":
    ask(first)
    answer(first)
    if not docker and create["method"] == "session.create":
        event("message.complete", {"text": "@小紫\n請確認結果"})
        sys.exit()
elif mode == "stale":
    ask(first)
    answer(first, resolved=0)
    ask(second)
    answer(second)
elif mode == "ackrace":
    ask(first)
    answer(first, complete_first=True)
    sys.exit()
else:
    ask(first)
    answer(first)
event("message.complete", {"text": create["method"]})
