"""Laptop side of the gate protocol. The inbox, not the SSH peer, owns grants."""
import hashlib
import json
import os
from pathlib import PurePosixPath
import re
import signal
import subprocess
import time

import antigravity_acp
import claude_stdio
import codex_stdio
import hermes_stdio
import ssh_group
from ssh_protocol import FOLDER_REFUSED, Link, VERSION, require

# What the person sees. Say what happened, whether the message left, and what to do next.
UNAVAILABLE = "另一台電腦上的這位夥伴現在連不上，訊息還沒送出。請按「再檢查一次」。還是不行的話，按「重新連線」。"
FOLDER = ("另一台電腦不開放這個資料夾，或資料夾已經不在了。你的訊息還沒送出，檔案沒有被改動。"
          "請換一個資料夾。名稱以「.」開頭的隱藏資料夾，要先在那台電腦上開放才能使用。")
CHANGED = "連線設定已變更，所以先停下來。請看一下要交給誰、在哪台電腦，再送一次。"
UNSENT = "和另一台電腦的連線中斷了。你的訊息還沒送出，檔案沒有被改動。請稍後按「再試一次」。"
OFFLINE = "找不到另一台電腦，它可能在睡眠、關機或沒連上網路。你的訊息還沒送出，檔案沒有被改動。請確認它開著並連上網路，再按「再試一次」。"
LOGIN = "另一台電腦要你重新登入一次。你的訊息還沒送出，檔案沒有被改動。請按「重新連線」，照畫面登入。"
IDENTITY = "這次連到的電腦和上次不一樣，為了保護你的檔案，先停下來。你的訊息還沒送出。請先確認那是你的電腦，再按「重新連線」。"
REPAIRING = "另一台電腦上的 AgentRoom 需要更新，正在自動處理。你的訊息還沒送出，檔案沒有被改動。請等一分鐘，再按「再試一次」。"
UNKNOWN = "工作到一半，和另一台電腦的連線斷了。你的訊息已經送出，但執行結果未知。請先看看檔案有沒有被改到，再決定要不要按「再試一次」。"
STOPPED = "這位夥伴做到一半停了下來，執行結果未知。請先看看檔案有沒有被改到，再決定要不要按「再試一次」。"
WAITED = "等你同意等太久，這次先停下來了。舊請求已逾時，請先看看檔案有沒有被改到，再按「再試一次」。"
HELP = {UNAVAILABLE: "check", CHANGED: "retry"}  # Also tells the page to show the current connection again.


def connection_problem(code, stderr):
    """Turn a failed OpenSSH command into (what to say, which way out). The caller checks a working one."""
    text = stderr.lower()
    if code != 255:
        return REPAIRING, "retry"
    if "host key verification failed" in text or "identification has changed" in text:
        return IDENTITY, "pair"
    if "permission denied" in text or "too many authentication failures" in text:
        return LOGIN, "pair"
    return OFFLINE, "retry"


def supported(value):
    return (isinstance(value, dict) and set(value) == {"version", "binding", "account"}
            and type(value["version"]) is int and value["version"] == VERSION
            and isinstance(value["binding"], str) and re.fullmatch("[a-f0-9]{32}", value["binding"])
            and isinstance(value["account"], str) and 0 < len(value["account"]) <= 128
            and value["account"].isprintable())


def revision(agent, project, target, capability, generation, *, route=None):
    if not target or not supported(capability):
        return None
    key = [agent, project["id"], project["path"], target, capability, generation]
    if route:
        key.append(route)
    return hashlib.sha256(json.dumps(key, sort_keys=True).encode()).hexdigest()


def codex_request(inbox, body, req, requests, withdrawn):
    """Recheck the preview locally. A remote offer can only narrow native choices."""
    require(set(body) == {"key", "name", "operation", "args", "description", "decisions", "scope", "native", "revised"})
    method, fields, ids = body["name"], body["args"], body["native"]
    require(method in ("item/commandExecution/requestApproval", "item/fileChange/requestApproval",
                       "item/permissions/requestApproval") and isinstance(fields, dict) and isinstance(ids, dict))
    require(not ids.keys() - {"requestId", "itemId", "threadId", "turnId", "approvalId"}
            and all(codex_stdio.identifier(ids.get(k)) for k in ("threadId", "turnId", "itemId"))
            and ("approvalId" not in ids or codex_stdio.identifier(ids["approvalId"])))
    rid = ids["requestId"]
    require((type(rid) is int or codex_stdio.identifier(rid)) and type(body["revised"]) is bool)
    require(not req["session"] or req["session"] == ids["threadId"])
    if requests:
        first = next(iter(requests.values()))
        require(all(ids[k] == first[k] for k in ("threadId", "turnId")))
    if body["revised"]:
        require(method == "item/fileChange/requestApproval" and requests.get(rid) == ids and rid in withdrawn)
        withdrawn.remove(rid)
    else:
        require(rid not in requests)
    requests[rid] = ids
    item = {"type": "fileChange", "changes": fields.get("changes")}
    op, normalized, choices, scope = codex_stdio.approval(method, fields, item)
    require(op == body["operation"] and fields == normalized and body["scope"] == scope
            and body["description"] == fields.get("reason", ""))
    offered = body["decisions"]
    require(isinstance(offered, list) and (offered == list(choices) or offered == ["deny"]))
    if fields.get("cwd", req["cwd"]) != req["cwd"]:
        offered = [d for d in offered if d != "allow_run"]
    return inbox.request(method, op, fields, body["description"], decisions=offered, scope=scope,
                         native=ids, require_confirmation=body["revised"])


def acp_request(inbox, body, req, requests):
    """Rebuild the preview and single-use choices on the laptop, scoped to this ACP session."""
    require(set(body) == {"key", "tool", "native", "allow_once", "in_project"}
            and type(body["allow_once"]) is bool and type(body["in_project"]) is bool)
    tool, ids = body["tool"], body["native"]
    require(isinstance(tool, dict) and set(tool).issubset(antigravity_acp.TOOL_FIELDS)
            and isinstance(ids, dict) and set(ids) == {"requestId", "sessionId", "toolCallId"})
    rid, sid, tid = ids["requestId"], ids["sessionId"], ids["toolCallId"]
    require((type(rid) is int or antigravity_acp.identifier(rid)) and rid not in requests
            and antigravity_acp.identifier(sid) and antigravity_acp.identifier(tid)
            and (not req["session"] or req["session"] == sid)
            and all(old["sessionId"] == sid and old["toolCallId"] != tid for old in requests.values()))
    op, fields, choices = antigravity_acp.approval(tool, body["allow_once"])
    cwd = req["cwd"]
    if "allow_run" in choices:
        path = PurePosixPath(fields.get("file_path", cwd))
        if (not body["in_project"] or fields.get("cwd", cwd) != cwd
                or ".." in path.parts or not path.is_relative_to(cwd)):
            choices.remove("allow_run")
    requests[rid] = ids
    return inbox.request(tool.get("name") or "ACP", op, fields, tool.get("title") or "",
                         decisions=choices, native=ids)


def hermes_request(inbox, body):
    require(set(body) == {"key", "permission"})
    data = body["permission"]
    require(isinstance(data, dict) and not data.keys() - {
        "command", "description", "choices", "smart_denied", "pattern_key"})
    choices = hermes_stdio.choices(data)
    return inbox.request("Hermes", "hermes", {"command": data["command"], "cwd": inbox.context["cwd"]},
                         data.get("description", ""), decisions=choices)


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
    delivered, requests, withdrawn = {}, {}, set()
    codex, acp = req["agent"] == "codex", req["agent"] == "gemini"
    hermes = req["agent"] == "hermes"
    rpc = "codex" if codex else "acp" if acp else None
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
                identity = {"profile": req["profile"]} if hermes else {}
                require(kind == "hello" and body == {"agent": req["agent"], "cwd": req["cwd"],
                                                      "capability": req["capability"], **identity})
                link.send("start", prompt=prompt)
                ready = True
                continue
            if kind == "end":
                require(not body and result and not waiting)
                return
            if kind == "error" and body == {"reason": "timeout"}:
                acc.activity = True
                acc.error, acc.help = WAITED, "retry"
                return
            require(not result)
            if kind == "error" and body.get("reason") == "interrupted":
                # The other computer closed the turn itself, and may know why.
                why = body.get("detail", "")
                require(set(body) <= {"reason", "detail"} and isinstance(why, str) and len(why) <= 500)
                acc.activity = True
                acc.error, acc.help = STOPPED + ("\n" + why if why else ""), "retry"
                return
            if hermes and kind == "error" and body == {"reason": "hermes_session_missing"}:
                require(req["session"] and not seen and not acc.activity)
                acc.error = "Hermes session not found"
                return
            if acp and kind == "error" and body == {"reason": "acp_session_missing"}:
                require(req["session"] and not requests and not acc.activity)
                acc.error = "Antigravity session not found"
                return
            if rpc and kind == rpc + "_text":
                require(set(body) == {"delta", "separate"} and isinstance(body["delta"], str)
                        and type(body["separate"]) is bool)
                acc.need_sep = body["separate"]
                acc.text_delta(body["delta"])
                deadline = None
            elif rpc and kind == rpc + "_tool":
                require(set(body) == {"name", "error"} and isinstance(body["name"], str)
                        and type(body["error"]) is bool)
                acc.tool(body["name"], error=body["error"])
                deadline = None
            elif rpc and kind == rpc + "_done":
                session_key = "sessionId" if acp else "threadId"
                require(not waiting and set(body) == {"thread", "model", "answer"}
                        and codex_stdio.identifier(body["thread"]) and isinstance(body["answer"], str)
                        and (body["model"] is None or isinstance(body["model"], str))
                        and (not req["session"] or req["session"] == body["thread"])
                        and all(ids[session_key] == body["thread"] for ids in requests.values()))
                acc.session_id, acc.model, acc.handoff_text = body["thread"], body["model"], body["answer"]
                if acp and not acc.text and any(a["status"] == "denied" for a in inbox.records.values()):
                    acc.final = "已拒絕操作。"
                result = acc.completed = True
                deadline = time.monotonic() + limit
            elif not rpc and kind == "output":
                event = body.get("event")
                require(set(body) == {"event"} and isinstance(event, dict)
                        and not str(event.get("type")).startswith("control_"))
                if hermes:
                    require(event.get("type") in ("system", "text", "tool_use", "result"))
                    if event["type"] == "result":
                        require(event.get("exit_code") == 0 and isinstance(event.get("text"), str)
                                and (event.get("session_id") is None or isinstance(event["session_id"], str)))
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
                        if hermes:
                            waiting[key] = hermes_request(inbox, body)
                        elif acp:
                            waiting[key] = acp_request(inbox, body, req, requests)
                        elif codex:
                            waiting[key] = codex_request(inbox, body, req, requests, withdrawn)
                        else:
                            waiting[key] = request(inbox, body)
                    elif kind in ("cancel", "delivered"):
                        require(set(body) == {"key"} and key in waiting)
                        aid, _ = waiting.pop(key)
                        if kind == "cancel":
                            if codex and inbox.records[aid]["operation_type"] == "file_change":
                                withdrawn.add(inbox.records[aid]["native"]["requestId"])
                            inbox.cancel(aid)
                        else:
                            require(key in sent)
                            inbox.delivered(aid)
                            delivered[key] = aid
                    elif kind == "outcome":
                        require(not hermes and set(body) == {"key", "outcome"} and key in delivered
                                and body["outcome"] in ("completed", "failed", "declined"))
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
                require(decision in ("deny", "allow_once", "allow_run", "allow_permissions"))
                sent.add(key)
                # A single nonblocking pipe write is serialized with stop/expiry.
                link.send("decision", key=key, decision="allow_once" if decision == "allow_run" else decision)


def refused_folder(proc):
    try:
        return proc.wait(timeout=2) == FOLDER_REFUSED
    except subprocess.TimeoutExpired:
        return False


def run(proc, prompt, inbox, acc, parse, limit, stopped, stderr_tail, raw_log, *, request, preview=None):
    """Never replay an interrupted operation, including an unacknowledged decision."""
    link = None
    try:
        link = Link(proc.stdout.fileno(), proc.stdin.fileno(), request["run_id"], request["channel"])
        if "group" in request:
            ssh_group.exchange(link, prompt, inbox, acc, parse, int(limit), stopped, request, preview)
        else:
            exchange(link, prompt, inbox, acc, parse, int(limit), stopped, request)
        if stopped():
            link.send("stop")
        proc.stdin.close()
        if proc.wait(timeout=5) and not acc.error:
            raise EOFError
    except (OSError, EOFError, ValueError, KeyError, TypeError, AttributeError, RecursionError, subprocess.TimeoutExpired):
        if stopped():
            pass
        elif link and not link.received and refused_folder(proc):
            acc.error, acc.help = FOLDER, "folder"
        elif not (link and link.started):
            acc.error, acc.help, acc.unsent = UNSENT, "retry", True
        else:
            acc.activity = True
            acc.error, acc.help = UNKNOWN, "retry"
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
