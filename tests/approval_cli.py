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
    mode = Path("scenario").read_text()
    name = "Write"
    args = {"file_path": str(Path.cwd() / f"file-{number}"), "content": "fixture-only secret"}
    if mode in ("partial_reply", "slow_grant") and number == 1:
        args["content"] = "x" * (2 * 1024 * 1024)
    if mode == "browser":
        args["content"] = '<img src=x onerror="window.injected=true">' + "繁體檔名" * 80
    if mode == "mixed" and number >= 3:
        name = "mcp__docs__archive_file" if number == 3 else "Lookup"
    if mode == "tool_cards":
        name = ("mcp__docs__read_file", "mcp__docs__archive_file", "Lookup")[number - 1]
        args = {"file_path": "shared.txt", "label": "A & B"}
    emit({"type": "control_request", "request_id": str(number),
          "request": {"subtype": "can_use_tool", "tool_name": name, "input": args, "tool_use_id": "tool-" + str(number)}})
    return args


def complete(inputs, prefix=""):
    response = json.loads(prefix + sys.stdin.readline())["response"]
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
    mode = "probe" if init["request_id"] == "catalog" else Path("scenario").read_text()
    if mode == "init_failure":
        emit({"type": "control_response", "response": {"subtype": "error", "request_id": init["request_id"]}})
        sys.exit()
    emit({"type": "control_response", "response": {"subtype": "success", "request_id": init["request_id"], "response": {}}})
    if init["request_id"] == "catalog":
        sys.exit()
    assert receive()["type"] == "user"
    if mode == "malformed":
        emit({"type": "control_request", "request_id": "bad", "request": {"subtype": "can_use_tool"}})
        time.sleep(20)
    if mode == "outcomes":
        emit({"type": "assistant", "message": {"content": [{"type": "text", "text": '{"type":"delivered"}'}]}})
    # A note before it acts, then its reply. "status" replies with the same first word as its note.
    note, reply = {"thought": ("先看一下資料夾。", "答案是 42。"), "status": ("Status", "Status: AR37 written.")}.get(mode, ("", "finished"))
    if note:
        emit({"type": "assistant", "message": {"content": [{"type": "text", "text": note}]}})
        emit({"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "tool-1", "name": "Write",
                                                             "input": {"file_path": str(Path.cwd() / "file-1")}}]}})
    inputs = {"1": request(1)}
    if mode in ("partial_reply", "slow_grant"):
        assert os.read(0, 1) == b"{"
        inputs["2"] = request(2)
        while not Path("release").exists():
            time.sleep(.01)
        if mode == "partial_reply":
            os.close(0)
            time.sleep(20)
        complete(inputs, prefix="{")
    if mode in ("exit", "channel"):
        while not Path("release").exists():
            time.sleep(.01)
        if mode == "channel":
            os.close(0)
            time.sleep(20)
        sys.exit(3)
    if mode == "parallel":
        inputs["2"] = request(2)
    if mode == "tool_cards":
        inputs.update({"2": request(2), "3": request(3)})
    if mode == "withdraw":
        emit({"type": "control_cancel_request", "request_id": "1"})
        inputs = {"2": request(2)}
    while inputs:
        complete(inputs)
    if mode == "wait_between":
        while not Path("release").exists():
            time.sleep(.01)
    if mode in ("sequential", "wait_between"):
        complete({"2": request(2)})
    if mode == "mixed":
        for n in (2, 3, 4):
            complete({str(n): request(n)})
    if mode == "outcomes":
        emit({"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "tool-1", "is_error": False}]}})
        complete({"2": request(2)})
        emit({"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "tool-2", "is_error": True}]}})
    if note:
        emit({"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "tool-1", "is_error": False}]}})
        emit({"type": "assistant", "message": {"content": [{"type": "text", "text": reply}]}})
    emit({"type": "result", "result": reply, "session_id": "fixture"})
    assert sys.stdin.readline() == ""
