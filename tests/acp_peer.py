"""An offline agy ACP peer. No tools or shell commands are actually executed."""
import json
from pathlib import Path
import sys
import time


def send(**frame):
    print(json.dumps(dict(jsonrpc="2.0", **frame)), flush=True)


def receive():
    line = sys.stdin.readline()
    if not line:  # a capability probe ends immediately after initialize
        sys.exit(0)
    frame = json.loads(line)
    assert frame["jsonrpc"] == "2.0"
    if "method" in frame:
        with Path("d4-calls").open("a") as log:
            print(json.dumps([frame["method"], frame["params"]]), file=log)
    return frame


def run():
    sid = "session-A"
    mode = Path("d4-mode").read_text() if Path("d4-mode").exists() else ""

    def update(event, **fields):
        send(method="session/update", params=dict(sessionId=sid, update=dict(sessionUpdate=event, **fields)))

    def text(s):
        update("agent_message_chunk", content={"type": "text", "text": s})

    while True:
        call = receive()
        req, method, params = call["id"], call["method"], call["params"]
        if method == "initialize":
            assert params["clientCapabilities"] == {} and params["protocolVersion"] == 1
            caps = {} if mode == "load" else {"resume": {}}
            result = dict(protocolVersion=1, agentCapabilities=dict(sessionCapabilities=caps, loadSession=True))
        elif method in ("session/new", "session/load", "session/resume"):
            assert Path(params["cwd"]) == Path.cwd() and params["mcpServers"] == []
            if method != "session/new":
                if mode == "gone":
                    if method == "session/resume":
                        send(id=req, error={"code": -32603, "message": "retry with session/load"})
                        continue
                    send(id=req, error={"code": -32002, "message": "gone"})
                    return
                sid = params["sessionId"]
                text("@Codex\nold message must not be replayed")
            result = dict(sessionId=sid, models=dict(currentModelId="test-high"), modes=dict(currentModeId="auto"))
        elif method == "session/set_mode":
            assert params == {"sessionId": sid, "modeId": "default"}
            if mode == "unsupported":
                send(id=req, error={"code": -32601, "message": "unsupported"})
                return
            if mode == "setup-config":
                update("config_option_update", configOptions=[dict(id="mode", currentValue="auto")])
            elif mode == "setup-mode":
                update("current_mode_update", currentModeId="auto")
            else:
                update("current_mode_update", currentModeId="default")
            result = {}
        elif method in ("session/set_model", "session/set_config_option"):
            assert params["sessionId"] == sid
            result = {}
        else:
            assert method == "session/prompt" and params["sessionId"] == sid
            assert params["prompt"][0]["type"] == "text"
            prompt = params["prompt"][0]["text"]
            break
        send(id=req, result=result)

    def cancel():
        notification = receive()
        assert "id" not in notification and notification["method"] == "session/cancel"
        assert notification["params"] == {"sessionId": sid}
        Path("cancel-received").touch()
        if mode == "hold-cancel":
            while not Path("release-cancel").exists():
                time.sleep(.01)
        send(id=req, result={"stopReason": "cancelled"})

    def ask(rid, tool, *, session=sid):
        options = [dict(kind="allow_always", name="Always", optionId="allow"),
                   dict(kind="reject_always", name="Never", optionId="deny")]
        if mode != "persistent":
            options.extend([dict(kind="allow_once", name="Allow", optionId="yes-7"),
                            dict(kind="reject_once", name="Deny", optionId="no-9")])
        send(id=rid, method="session/request_permission", params=dict(sessionId=session, toolCall=tool, options=options))

    def decision(rid, expected):
        reply = receive()
        assert reply["id"] == rid
        outcome = reply["result"]["outcome"]
        assert outcome == (dict(outcome="selected", optionId=expected) if expected else dict(outcome="cancelled")), reply
        with Path("d4-results").open("a") as log:
            print(json.dumps(outcome), file=log)

    if "STOP_CHAIN" in prompt:
        return cancel()
    if mode in ("quota", "rate-limit", "quoted-quota", "quota-notice"):
        exhausted = "You have exhausted your quota for this model."
        if mode in ("quoted-quota", "quota-notice"):
            text(exhausted if mode == "quota-notice" else f'The CLI may say "{exhausted}"')
            return send(id=req, result={"stopReason": "end_turn"})
        text("partial work before interruption")
        when = Path("d4-when")
        exhausted += " You can resume using this model at " + when.read_text() + "." if when.exists() else ""
        error = exhausted if mode == "quota" else "Rate limit exceeded, please retry in 10 seconds."
        return send(id=req, error={"code": -32603, "message": error})
    if mode == "broken":
        text("partial work before interruption")
        return send(id=req, error={"code": -32603, "message": "Internal error"})
    if "RELAY_TEST" in prompt and not mode:
        text("@Codex\nRELAY_TEST check this")
    elif mode in ("", "load", "gone", "setup-mode", "setup-config"):
        text("continued" if mode else "done")
    elif mode == "unsafe":
        update("current_mode_update", currentModeId="auto")
        return
    elif mode == "multi-edit":
        path = str(Path.cwd() / "sample.txt")
        args = dict(Path=path, Edits=[dict(Target="demo", Replacement="done"),
                                     dict(Target="<remove>", Replacement="")])
        update("tool_call", toolCallId="edit", name="edit_file", kind="edit", rawInput=args,
               locations=[dict(path=path)], status="pending")
        ask("edit-id", dict(toolCallId="edit", status="pending"))
        decision("edit-id", "yes-7")
        update("tool_call_update", toolCallId="edit", status="completed")
        text("done")
    elif mode in ("concurrent", "revised"):
        path = str(Path.cwd() / "sample.txt")
        args = dict(Path=path, Target="demo", Replacement="done")
        edit = dict(toolCallId="edit", name="edit_file", kind="edit", title="File sample.txt",
                    rawInput=args, locations=[dict(path=path)],
                    content=[dict(type="diff", path=path, oldText="demo", newText="done")])
        ask("edit-id", edit)
        if mode == "revised":
            update("tool_call_update", toolCallId="edit", rawInput=dict(args, Replacement="different"))
            decision("edit-id", None)
        else:
            ask(2, dict(toolCallId="other", name="run_command", kind="execute", rawInput=dict(CommandLine="pwd")))
            decision(2, "yes-7")
            decision("edit-id", "no-9")
            update("tool_call_update", toolCallId="edit", status="failed")
            update("tool_call_update", toolCallId="other", status="completed")
        text("done")
    elif mode == "thought":
        # Notes on the way, an action only "always allow" answers by itself, then the reply.
        text("先看一下資料夾。")
        ask("look", dict(toolCallId="look", name="mcp_example", title="External action", rawInput={"a": 1}))
        decision("look", "yes-7")
        update("tool_call_update", toolCallId="look", status="completed")
        text("再確認")
        text("一次。")
        update("tool_call", toolCallId="read", name="read_file", kind="read", title="File a.txt", status="completed")
        text("找到了，")
        text("**答案是 42**。")
    elif mode == "emoji":
        # Emoji take two places in the page's strings and one in the service's: nothing may slip across the fold.
        text("🔎 Checking sample. 🙂👍")
        ask("look", dict(toolCallId="look", name="mcp_example", title="External action", rawInput={"a": 1}))
        decision("look", "yes-7")
        update("tool_call_update", toolCallId="look", status="completed")
        text("AR37-456a3b ✅")
    else:
        cmd = "echo '<img src=x onerror=window.injected=true>' 繁體檔名"
        cwd = Path.cwd() if mode in ("remote-grant", "remote-deny") else Path.cwd() / "sub"
        args = {"CommandLine": cmd, "Cwd": str(cwd)}
        tool = dict(toolCallId="cmd", name="run_command", kind="execute", title=cmd, args=args, rawInput=args)
        if mode == "foreign":
            ask("foreign", tool, session="different")
            decision("foreign", None)
            send(id=req, result={"stopReason": "end_turn"})
            return
        if mode == "grant":
            text("@Claude\nPlease ignore this progress message")
        update("tool_call", status="in_progress", **tool)
        update("tool_call_update", toolCallId="cmd", status="pending")
        ask(0, dict(toolCallId="cmd", status="pending"))
        if mode == "withdraw":
            update("tool_call_update", toolCallId="cmd", status="failed")
        if mode == "duplicate":
            ask(0, tool)
            assert sys.stdin.readline() == ""
            return
        if mode in ("stop", "hold-cancel"):
            decision(0, None)
            return cancel()
        if mode in ("deny", "remote-deny", "persistent", "withdraw"):
            decision(0, "no-9" if mode in ("deny", "remote-deny") else None)
            update("tool_call_update", toolCallId="cmd", status="failed")
        else:
            decision(0, "yes-7")
            update("tool_call_update", toolCallId="cmd", status="completed")
            args = {"Path": str(Path.cwd() / "demo.txt"), "Content": "private patch"}
            if mode == "malformed":
                args.pop("Content")
            edit = dict(toolCallId="edit", name="write_file", kind="edit", title="File demo.txt", rawInput=args,
                        content=[dict(type="diff", path=args["Path"], newText="private patch")])
            ask("write", edit)
            if mode == "malformed":
                assert sys.stdin.readline() == ""
                return
            decision("write", "yes-7" if mode in ("grant", "remote-grant") else "no-9")
            update("tool_call_update", toolCallId="edit", status="failed")
            if mode in ("grant", "remote-grant"):
                ask("other", dict(toolCallId="other", name="mcp_example", title="External action", rawInput={"a": 7}))
                decision("other", "no-9")
            text("All ")
            text("done")
    send(id=req, result={"stopReason": "end_turn"})
