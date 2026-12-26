"""One SSH connection per parallel participant. Only writers need a launch decision."""
import json
import os
import re
import select
import signal
import subprocess
import time

import antigravity_cli
import worktree_reviews as wt
from review_evidence import test_runner
from claude_stdio import frame
from ssh_protocol import DECISION_SECONDS, Link, MAX_FRAME, require
from stream_io import byte_lines


def identity(req):
    return {k: req[k] for k in ("agent", "cwd", "capability", "group", "profile", "checkout")}


def exchange(link, prompt, inbox, acc, parse, limit, stopped, req, preview):
    """Laptop. Only the matching gate's receipt can consume this launch decision."""
    mode = req["group"]
    stage = "hello"
    decision = aid = future = None
    deadline = time.monotonic() + limit
    while not stopped():
        if deadline and time.monotonic() > deadline:
            raise TimeoutError
        link.heartbeat()
        packet = link.poll(.1)
        if packet == ("ping", {}):
            packet = None
        if packet:
            kind, body = packet
            if kind == "error" and body == {"reason": "editor"}:
                require(stage == "output" and req["agent"] == "claude" and mode != "analysis")
                acc.error = "另一台電腦上的 Claude 改檔工具未就緒，工作還沒開始。請確認那台電腦的 Claude Code 是新版，再試一次。"
                return
            if kind == "error" and body.get("reason") in ("changed", "timeout"):
                require(set(body) == {"reason"} and stage in ("waiting", "receipt", "output"))
                if aid and (stage == "receipt" or stage == "waiting" and body["reason"] == "changed"):
                    inbox.cancel(aid)
                acc.error = ("等你同意等太久，請求已逾時，工作還沒開始。請再送一次。" if body["reason"] == "timeout" else
                             "另一台電腦上的資料夾或設定已變更，工作還沒開始。請再送一次。")
                return
            if stage == "hello":
                require(kind == "hello" and body == identity(req))
                if mode != "analysis":
                    with inbox.lock:
                        if inbox.closed or stopped():
                            return
                        aid, future = inbox.request(req["agent"], mode, preview, "", scope="turn",
                                                    require_confirmation=True)
                    stage = "waiting"
                    deadline = time.monotonic() + DECISION_SECONDS + 5
                    continue
            elif stage == "receipt":
                require(kind == "delivered" and body == {"decision": decision})
                with inbox.lock:
                    if stopped() or inbox.closed:
                        return
                    inbox.delivered(aid)
                if decision == "deny":
                    acc.final, acc.completed = "你按了「拒絕」，所以這次沒有動手。", True
                    return
            elif stage == "output":
                if kind == "end":
                    require(set(body) == {"code"} and type(body["code"]) is int)
                    if body["code"] and not acc.error:
                        acc.error = f"這位夥伴在另一台電腦上沒有做完（代碼 {body['code']}）。請再試一次。"
                    return
                require(kind == "output" and set(body) == {"event"} and isinstance(body["event"], dict))
                event = body["event"]
                if event.get("agentroom") == "model":
                    acc.model = event.get("model") or acc.model
                else:
                    if mode == "worktree":
                        # The gate supplies the tree for this event only, never the child's claim.
                        tree = event.pop("agentroom_test_tree", None)
                        acc.test_snapshot = lambda tree=tree: tree
                    parse(event, acc)
                deadline = None
                continue
            else:
                require(False)
            if stopped():
                return
            link.send("start", prompt=prompt)
            stage, deadline = "output", time.monotonic() + limit
        if stage == "waiting" and future.done():
            with inbox.lock:
                if inbox.closed or stopped() or future.cancelled():
                    return
                decision = future.result()
                require(decision in ("deny", "allow_run"))
                link.send("decision", decision=decision)
                stage, deadline = "receipt", time.monotonic() + 15


def authorize(link, req, current, max_prompt):
    """Gate. Keep the writer lease and check the target again before launch."""
    link.send("hello", **identity(req))
    waiting = req["group"] != "analysis"
    limit = time.monotonic() + (DECISION_SECONDS if waiting else 45)
    while True:
        link.heartbeat()
        if time.monotonic() >= limit:
            link.send("error", reason="timeout")
            return None
        packet = link.poll(.2)
        if not current(False):
            link.send("error", reason="changed")
            return None
        if not packet or packet == ("ping", {}):
            continue
        if packet == ("stop", {}):
            return None
        kind, body = packet
        if waiting:
            choice = body.get("decision")
            require(kind == "decision" and set(body) == {"decision"} and choice in ("allow_run", "deny"))
            if choice == "allow_run" and not current(True):
                link.send("error", reason="changed")
                return None
            link.send("delivered", decision=choice)
            if choice == "deny":
                return None
            waiting, limit = False, time.monotonic() + 45
            continue
        require(kind == "start" and set(body) == {"prompt"})
        prompt = body["prompt"]
        require(isinstance(prompt, str) and len(prompt.encode()) <= max_prompt)
        if not current(True):
            link.send("error", reason="changed")
            return None
        return prompt


def run(req, argv, env, cwd, max_prompt, workspace, current, model_after, on_launch, grace=0):
    """Gate. Keep CLI data separate from control frames and reap on disconnect."""
    require(isinstance(req["channel"], str) and re.fullmatch("[0-9a-f]{32}", req["channel"]))
    link = Link(0, 1, req["run_id"], req["channel"])

    def abort(*_):
        raise EOFError

    for sig in (signal.SIGHUP, signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, abort)
    prompt = authorize(link, req, current, max_prompt)
    if prompt is None:
        return 0
    agy = req["agent"] == "gemini"
    editor = req["agent"] == "claude" and req["group"] != "analysis"
    if agy:
        argv += antigravity_cli.prompt_args(prompt, cwd, readonly=req["group"] == "analysis")
    elif editor:
        argv += ["--input-format", "stream-json"]
    started = time.time()
    proc = subprocess.Popen(argv, cwd=cwd, env=env, start_new_session=True,
                            stdin=subprocess.DEVNULL if agy else subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                            pass_fds=(workspace[1],) if workspace else ())
    finished = False
    try:
        if editor:
            if not editor_ready(link, proc, current):
                link.send("error", reason="editor")
                return 0
            if not current(True):
                link.send("error", reason="changed")
                return 0
            data = frame({"type": "user", "message": {"role": "user", "content": prompt}})
        else:
            data = memoryview(prompt.encode())
        on_launch()
        stream(link, proc, data, current, workspace[0] if workspace else None)
        if agy:
            label = model_after(started)
            if label:
                link.send("output", event={"agentroom": "model", "model": label})
        link.send("end", code=proc.returncode)
        finished = True
        return 0
    finally:
        # A CLI can exit before its descendants release the streaming pipe.
        if not finished:
            for sig in (signal.SIGHUP, signal.SIGTERM, signal.SIGINT):
                signal.signal(sig, signal.SIG_IGN)
            try:
                if grace:
                    os.killpg(proc.pid, signal.SIGTERM)
                    proc.wait(timeout=grace)
            except (ProcessLookupError, PermissionError, subprocess.TimeoutExpired):
                pass
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass
            proc.wait()
        if proc.stdin:
            proc.stdin.close()
        proc.stdout.close()


def editor_ready(link, proc, current):
    """Claude may start its first model request while the scoped MCP server is pending."""
    deadline = time.monotonic() + 15
    fd = proc.stdout.fileno()
    buffer = bytearray()
    request = 0
    while time.monotonic() < deadline and proc.poll() is None:
        kind = "initialize" if not request else "mcp_status"
        request += 1
        proc.stdin.write(frame({"type": "control_request", "request_id": str(request), "request": {"subtype": kind}}))
        proc.stdin.flush()
        result = None
        while result is None:
            link.heartbeat()
            require(link.poll() in (None, ("ping", {})))
            if time.monotonic() >= deadline:
                return False
            if fd not in select.select([fd, link.reader], [], [], .1)[0]:
                continue
            block = os.read(fd, 65536)
            if not block:
                return False
            for line in byte_lines(buffer, block):
                event = json.loads(line)
                if event.get("type") != "control_response":
                    continue
                reply = event["response"]
                if reply.get("request_id") != str(request) or reply.get("subtype") != "success":
                    return False
                result = reply["response"]
                require(isinstance(result, dict))
            require(len(buffer) < MAX_FRAME)
        if kind == "initialize":
            continue
        for server in result.get("mcpServers", []):
            if server.get("name") == "worktree":
                if server.get("status") == "connected":
                    return any(tool.get("name") == "edit_file" for tool in server.get("tools", []))
                if server.get("status") != "pending":
                    return False
        require(current(False))
        time.sleep(.1)
    return False


def test_result_event(event):
    kind = event.get("type")
    if kind == "item.completed":
        item = event.get("item")
        return (isinstance(item, dict) and item.get("type") == "command_execution"
                and test_runner(item.get("command")))
    # The client still checks the matching tool ID, actual command and exit status.
    if kind == "user":
        result = event.get("tool_use_result")
        return isinstance(result, dict) and ("exit_code" in result or "exitCode" in result)
    return kind == "tool_result" and ("exit_code" in event or "exitCode" in event
                                      or isinstance(event.get("output"), dict)
                                      or str(event.get("output", "")).startswith("{"))


def stream(link, proc, data, current, worktree=None):
    inputs = [proc.stdout.fileno()]
    outputs = [proc.stdin.fileno()] if proc.stdin else []
    for fd in inputs + outputs:
        os.set_blocking(fd, False)
    buffer = bytearray()
    next_check = time.monotonic() + 1
    while inputs or proc.poll() is None:
        if time.monotonic() >= next_check:
            require(current(False))
            next_check = time.monotonic() + 1
        link.heartbeat()
        packet = link.poll()
        if packet == ("stop", {}):
            raise EOFError
        require(packet in (None, ("ping", {})))
        readable, writable, _ = select.select(inputs + [link.reader], outputs, [], .1)
        if writable:
            data = data[os.write(writable[0], data[:65536]):]
            if not data:
                proc.stdin.close()
                outputs.clear()
        if inputs and inputs[0] in readable:
            block = os.read(inputs[0], 65536)
            for line in byte_lines(buffer, block):
                try:
                    event = json.loads(line)
                except ValueError:
                    continue
                if isinstance(event, dict):
                    event.pop("agentroom_test_tree", None)
                    if worktree and test_result_event(event):
                        event["agentroom_test_tree"] = wt.test_tree(worktree)
                    link.send("output", event=event)
            require(len(buffer) < MAX_FRAME)
            if not block:
                inputs.clear()
