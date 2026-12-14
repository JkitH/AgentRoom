#!/usr/bin/env python3
"""Deterministic Claude stdio peer for permissions tests. Runs in a disposable project."""
import json
import os
from pathlib import Path
import sys
import time


def emit(event):
    print(json.dumps(event), flush=True)


def receive():
    return json.loads(sys.stdin.readline())


def request(number):
    args = {"file_path": str(Path.cwd() / f"file-{number}"), "content": "fixture-only secret"}
    if Path("scenario").read_text() == "partial_reply":
        args["content"] = "x" * (2 * 1024 * 1024)
    if Path("scenario").read_text() == "browser":
        args["content"] = '<img src=x onerror="window.injected=true">' + "繁體檔名" * 80
    emit({"type": "control_request", "request_id": str(number),
          "request": {"subtype": "can_use_tool", "tool_name": "Write", "input": args}})
    return args


def complete(inputs):
    response = receive()["response"]
    assert response["subtype"] == "success"
    n, decision = response["request_id"], response["response"]
    args = inputs.pop(n)
    if decision["behavior"] == "allow":
        assert decision["updatedInput"] == args
        with Path(args["file_path"]).open("x") as dest:
            dest.write(args["content"])
    else:
        assert decision["behavior"] == "deny" and not decision.get("interrupt")


if __name__ == "__main__":
    if "--permission-prompt-tool" not in sys.argv:
        print('{"loggedIn":true}')
        sys.exit()
    assert "--permission-mode" in sys.argv and "default" in sys.argv and "bypassPermissions" not in sys.argv
    init = receive()
    mode = Path("scenario").read_text()
    if mode == "init_failure":
        emit({"type": "control_response", "response": {"subtype": "error", "request_id": init["request_id"]}})
        sys.exit()
    emit({"type": "control_response", "response": {"subtype": "success", "request_id": init["request_id"], "response": {}}})
    assert receive()["type"] == "user"
    if mode == "malformed":
        emit({"type": "control_request", "request_id": "bad", "request": {"subtype": "can_use_tool"}})
        time.sleep(20)
    inputs = {"1": request(1)}
    if mode == "partial_reply":
        assert os.read(0, 1) == b"{"
        Path("started-reply").touch()
        while not Path("release").exists():
            time.sleep(.01)
        os.close(0)
        time.sleep(20)
    if mode in ("exit", "channel"):
        while not Path("release").exists():
            time.sleep(.01)
        if mode == "channel":
            os.close(0)
            time.sleep(20)
        sys.exit(3)
    if mode == "parallel":
        inputs["2"] = request(2)
    if mode == "withdraw":
        emit({"type": "control_cancel_request", "request_id": "1"})
        inputs = {"2": request(2)}
    while inputs:
        complete(inputs)
    if mode == "sequential":
        complete({"2": request(2)})
    emit({"type": "result", "result": "finished", "session_id": "fixture"})
    assert sys.stdin.readline() == ""
