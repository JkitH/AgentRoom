"""Laptop side of the gate protocol. The inbox, not the SSH peer, owns grants."""
import hashlib
import json
import os
import re
import signal
import subprocess
import time

import claude_stdio
from ssh_protocol import Link, VERSION, require

UNAVAILABLE = "SSH 無法核准，請檢查遠端 Claude 登入狀態並重新配對更新門衛。"
CHANGED = "SSH 執行目標或核准方式已變更，請核對後再送出。"


def supported(value):
    return (isinstance(value, dict) and set(value) == {"version", "binding", "account"}
            and type(value["version"]) is int and value["version"] == VERSION
            and isinstance(value["binding"], str) and re.fullmatch("[a-f0-9]{32}", value["binding"])
            and isinstance(value["account"], str) and 0 < len(value["account"]) <= 128
            and value["account"].isprintable())


def revision(project, target, capability, generation):
    if not target or not supported(capability):
        return None
    key = [project["id"], project["path"], target, capability, generation]
    return hashlib.sha256(json.dumps(key, sort_keys=True).encode()).hexdigest()


def request(inbox, body):
    name, op, args = body.get("name"), body.get("operation"), body.get("args")
    require(set(body) == {"key", "name", "operation", "args", "description"}
            and isinstance(body["description"], str) and op == claude_stdio.operation(name, args))
    ordinary = op in ("read", "write", "edit", "bash") and args.get("cwd", inbox.context["cwd"]) == inbox.context["cwd"]
    # MCP, delegated and unknown operations must always get a separate decision.
    choices = inbox.decisions if ordinary else ("deny", "allow_once")
    return inbox.request(name, op, args, body["description"], decisions=choices,
                         require_confirmation=not ordinary)


def exchange(link, prompt, inbox, acc, parse, limit, stopped, req):
    deadline = time.monotonic() + limit
    ready = result = False
    waiting, seen, sent = {}, set(), set()
    delivered = {}
    while not stopped():
        if deadline and time.monotonic() >= deadline:
            raise TimeoutError
        link.heartbeat()
        packet = link.poll(0.1)
        if packet:
            kind, body = packet
            if kind == "ping" and not body:
                continue
            if not ready:
                require(kind == "hello" and body == {"agent": "claude", "cwd": req["cwd"],
                                                      "capability": req["capability"]})
                link.send("start", prompt=prompt)
                ready = True
                continue
            if kind == "end":
                require(not body and result and not waiting)
                return
            if kind == "error" and body == {"reason": "timeout"}:
                acc.activity = True
                acc.error = "SSH 核准等待逾時，舊請求已失效。請先核對遠端檔案。"
                return
            require(not result)
            if kind == "output":
                event = body.get("event")
                require(set(body) == {"event"} and isinstance(event, dict)
                        and not str(event.get("type")).startswith("control_"))
                parse(event, acc)
                if event.get("type") == "result":
                    require(not waiting)
                    result = True
                    deadline = time.monotonic() + limit
                elif event.get("type") != "keep_alive":
                    deadline = None
            else:
                key = body.get("key")
                require(isinstance(key, str) and re.fullmatch("[0-9a-f]{32}", key))
                with inbox.lock:
                    if inbox.closed:
                        return
                    if kind == "request":
                        require(key not in seen and len(waiting) < 64)
                        seen.add(key)
                        acc.activity = True
                        deadline = None
                        waiting[key] = request(inbox, body)
                    elif kind in ("cancel", "delivered"):
                        require(set(body) == {"key"} and key in waiting)
                        aid, _ = waiting.pop(key)
                        if kind == "cancel":
                            inbox.cancel(aid)
                        else:
                            require(key in sent)
                            inbox.delivered(aid)
                            delivered[key] = aid
                    elif kind == "outcome":
                        require(set(body) == {"key", "outcome"} and key in delivered
                                and body["outcome"] in ("completed", "failed"))
                        inbox.tool_finished(delivered.pop(key), body["outcome"])
                    else:
                        require(False)
        for key, (aid, future) in waiting.items():
            if key in sent or not future.done() or future.cancelled():
                continue
            with inbox.lock:
                if inbox.closed or stopped():
                    return
                decision = future.result()
                require(decision in ("deny", "allow_once", "allow_run"))
                sent.add(key)
                # A single nonblocking pipe write is serialized with stop/expiry.
                link.send("decision", key=key, decision="deny" if decision == "deny" else "allow_once")


def run(proc, prompt, inbox, acc, parse, limit, stopped, stderr_tail, raw_log, *, request):
    """Never replay an interrupted operation, including an unacknowledged decision."""
    try:
        link = Link(proc.stdout.fileno(), proc.stdin.fileno(), request["run_id"], request["channel"])
        exchange(link, prompt, inbox, acc, parse, int(limit), stopped, request)
        if stopped():
            link.send("stop")
        proc.stdin.close()
        if proc.wait(timeout=5) and not acc.error:
            raise EOFError
    except (OSError, EOFError, ValueError, KeyError, TypeError, AttributeError, RecursionError, subprocess.TimeoutExpired):
        if not stopped():
            acc.activity = True
            acc.error = "SSH 核准通道中斷或協議不相容，執行結果未知。請先核對遠端檔案，再檢查連線或重新配對。"
    finally:
        inbox.close("cancelled" if stopped() else "expired")
        for stream in (proc.stdin, proc.stdout, proc.stderr):
            if stream:
                stream.close()
        if proc.poll() is None:
            try:
                proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                proc.wait()
