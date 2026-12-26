"""One Antigravity turn over ACP v1, locally or on the paired SSH host."""
from collections import deque
from concurrent.futures import Future
from dataclasses import dataclass
import re
from typing import Optional

import rpc_stdio
from rpc_stdio import ProtocolError, require

TOOL_FIELDS = ("name", "kind", "args", "rawInput", "content", "locations", "title")


def initialize():
    return dict(protocolVersion=1, clientCapabilities={}, clientInfo={"name": "AgentRoom", "version": "1"})


def compatible(result):
    return (isinstance(result, dict) and type(result.get("protocolVersion")) is int
            and result["protocolVersion"] == 1 and isinstance(result.get("agentCapabilities"), dict))


def probe(binary, env):
    frame = dict(jsonrpc="2.0", id=1, method="initialize", params=initialize())
    return compatible(rpc_stdio.probe([binary, "acp", "--stdio"], env, frame))


def identifier(value):
    return isinstance(value, str) and bool(value.strip())


def permission_options(options):
    """Keep provider IDs opaque. Never translate a decision into a persistent grant."""
    require(isinstance(options, list) and options, "ACP 核准選項格式錯誤")
    ids, choices = set(), {}
    for item in options:
        kind, oid = item.get("kind"), item.get("optionId")
        require(identifier(oid) and oid not in ids and identifier(kind), "ACP 核准選項識別碼無效")
        ids.add(oid)
        if kind in ("allow_once", "reject_once"):
            require(kind not in choices, "ACP 核准選項不明確")
            choices[kind] = oid
    return choices


def edit_pair(edit):
    require(isinstance(edit, dict) and edit.keys() == {"Target", "Replacement"}
            and all(isinstance(value, str) for value in edit.values()), "ACP 編輯格式錯誤")
    return {"old_string": edit["Target"], "new_string": edit["Replacement"]}


def preview(tool):
    """Only recognized, inspectable native operations can inherit a run grant."""
    name, kind = tool.get("name"), tool.get("kind")
    title = tool.get("title") or name
    require(identifier(title) and (name is None or identifier(name)), "ACP 缺少操作說明")
    args = tool.get("rawInput", tool.get("args", {}))
    require(tool.get("args", args) == args, "ACP 操作參數不一致")
    fields = dict(args) if isinstance(args, dict) else {}
    if name == "run_command" and kind == "execute":
        require(identifier(fields.get("CommandLine")) and not {"command", "cwd"}.intersection(fields)
                and ("Cwd" not in fields or identifier(fields["Cwd"])), "ACP 指令格式錯誤")
        fields["command"] = fields.pop("CommandLine")
        if "Cwd" in fields:
            fields["cwd"] = fields.pop("Cwd")
        return "bash", fields
    if name in ("write_file", "edit_file") and kind == "edit":
        path = fields.get("Path")
        require(identifier(path) and not {"file_path", "content", "old_string", "new_string"}.intersection(fields),
                "ACP 檔案路徑格式錯誤")
        for entry in (tool.get("locations") or []) + (tool.get("content") or []):
            require(entry.get("path", path) == path, "ACP 檔案路徑不一致")
        fields["file_path"] = fields.pop("Path")
        if tool.get("content"):
            fields["diff"] = tool["content"]
        if name == "write_file":
            require(isinstance(fields.get("Content"), str), "ACP 寫檔格式錯誤")
            fields["content"] = fields.pop("Content")
            return "write", fields
        require("edits" not in fields, "ACP 編輯格式錯誤")
        if "Edits" in fields:
            # agy submits all replacements for this path as one permission request.
            edits = fields.pop("Edits")
            require(isinstance(edits, list) and edits and not {"Target", "Replacement"}.intersection(fields),
                    "ACP 編輯格式錯誤")
            fields["edits"] = [edit_pair(edit) for edit in edits]
        else:
            fields.update(edit_pair({key: fields.pop(key, None) for key in ("Target", "Replacement")}))
        return "edit", fields
    return "tool", {"title": title, "kind": kind, "arguments": args,
                    "content": tool.get("content"), "locations": tool.get("locations")}


def approval(tool, allow_once):
    op, fields = preview(tool)
    choices = ["deny"]
    if allow_once:
        choices.append("allow_once")
        if op in ("bash", "write", "edit"):
            choices.append("allow_run")
    return op, fields, choices


def request_permission(inbox, tool, native, allow_once):
    op, fields, choices = approval(tool, allow_once)
    return inbox.request(tool.get("name") or "ACP", op, fields, tool.get("title") or "",
                         decisions=choices, native=native)


@dataclass
class Pending:
    aid: str
    tid: str
    options: dict
    future: Optional[Future]


class Channel(rpc_stdio.Channel):
    def __init__(self, proc, inbox, acc, prompt, session, model, effort, ask=request_permission):
        super().__init__(proc, inbox, acc)
        self.ask = ask
        self.prompt, self.session = prompt, session
        self.model, self.effort = model, effort
        self.can_load = False
        self.turn = False
        self.seq = 0
        self.settings = deque()
        self.seen = set()
        self.requests = {}
        self.tools = {}
        self.closed_tools = set()
        self.decisions = {}
        self.denied = False
        self.acc.handoff_text = ""
        self.call("initialize", **initialize())

    def call(self, method, **params):
        # Initialization, session setup and prompt are strictly sequential.
        self.seq += 1
        self.method = method
        self.enqueue(dict(jsonrpc="2.0", id=self.seq, method=method, params=params))

    def open_session(self, method):
        args = dict(cwd=self.inbox.context["cwd"], mcpServers=[])
        if self.session:
            args["sessionId"] = self.session
        self.call(method, **args)

    def receive(self, event):
        if self.finished:
            return
        require(event.get("jsonrpc") == "2.0", "Antigravity 需要支援 ACP 的 agy CLI")
        rid, method = event.get("id"), event.get("method")
        if "method" not in event:
            require(type(rid) is int and rid == self.seq, "ACP 回應識別碼不符")
            if not self.interrupting:
                self.response(event)
            elif self.method == "session/prompt":
                self.finished = True
            return
        params = event.get("params", {})
        if "id" in event:
            require((identifier(rid) or type(rid) is int) and rid not in self.seen, "ACP 重複或無效的請求識別碼")
            self.seen.add(rid)
            if method != "session/request_permission":
                self.enqueue(dict(jsonrpc="2.0", id=rid, error={"code": -32601, "message": "Unsupported method"}))
            elif self.interrupting or self.method != "session/prompt" or params.get("sessionId") != self.session:
                self.reply(rid)
            else:
                self.permission(rid, params)
        elif method == "session/update" and params.get("sessionId") == self.session and not self.interrupting:
            # session/load may replay an entire conversation, including tool calls.
            checking_mode = (self.method in ("session/set_mode", "session/set_model", "session/set_config_option")
                             and params["update"]["sessionUpdate"] in ("current_mode_update", "config_option_update"))
            if self.method == "session/prompt" or checking_mode:
                self.update(params["update"])

    def response(self, event):
        method = self.method
        if "error" in event:
            code = event["error"].get("code")
            # agy 1.5.31 reports a missing resume snapshot as an internal
            # error. Only session/load distinguishes it from an unknown session.
            if method == "session/resume" and self.can_load and code in (-32601, -32603):
                self.open_session("session/load")
                return
            if method in ("session/resume", "session/load") and code == -32002:
                raise ProtocolError("Antigravity session not found")
            if code == -32000:
                raise ProtocolError("請先用 agy login 登入 Antigravity。")
            message = f"Antigravity ACP {method} 失敗（{code}）"
            if method == "session/prompt" and not self.requests and getattr(self.acc, "provider_failure", None):
                self.acc.provider_failure("gemini", message, event["error"])
            raise ProtocolError(message)
        result = event["result"]
        require(isinstance(result, dict), "ACP 回應格式錯誤")
        if method == "initialize":
            require(compatible(result), "Antigravity 需要 ACP v1")
            caps = result["agentCapabilities"]
            self.can_load = caps.get("loadSession") is True
            if not self.session:
                self.open_session("session/new")
            elif "resume" in caps.get("sessionCapabilities", {}):
                self.open_session("session/resume")
            else:
                require(self.can_load, "目前的 agy 不支援續接 ACP 對話，請更新 CLI。")
                self.open_session("session/load")
            return
        if method in ("session/new", "session/resume", "session/load"):
            sid = result.get("sessionId", self.session)
            require(identifier(sid) and (not self.session or self.session == sid), "ACP 對話識別碼不符")
            self.session = self.acc.session_id = sid
            self.acc.model = self.model or (result.get("models") or {}).get("currentModelId")
            self.settings.append(("session/set_mode", {"modeId": "default"}))
            if self.model:
                self.settings.append(("session/set_model", {"modelId": self.model}))
            if not re.search(r"-(low|medium|high|xhigh|max)$", self.model or ""):
                if self.effort or any(o.get("id") == "thought_level" for o in result.get("configOptions") or []):
                    self.settings.append(("session/set_config_option", {"configId": "thought_level",
                                                                        "value": self.effort or "high"}))
        elif method == "session/prompt":
            require(not self.requests, "ACP 在核准完成前結束回合")
            reason = result["stopReason"]
            require(reason == "end_turn", f"Antigravity 未完成回合（{reason}）")
            self.acc.final = self.acc.text or ("已拒絕操作。" if self.denied else "")
            self.acc.completed = self.finished = True
            return
        else:
            self.check_mode(result.get("configOptions") or [])
        if self.settings:
            method, params = self.settings.popleft()
            self.call(method, sessionId=self.session, **params)
        else:
            self.call("session/prompt", sessionId=self.session, prompt=[{"type": "text", "text": self.prompt}])

    def permission(self, rid, params):
        tool = params["toolCall"]
        tid = tool["toolCallId"]
        require(identifier(tid) and tid not in self.closed_tools and tid not in self.decisions and
                all(r.tid != tid for r in self.requests.values()), "ACP 重複或無效的工具請求")
        tool = {**self.tools.get(tid, {}), **tool}
        require(tool.get("status") in (None, "pending", "in_progress"), "ACP 工具請求已失效")
        options = permission_options(params["options"])
        self.tools[tid] = tool
        self.turn = self.acc.activity = True
        self.acc.handoff_text = ""
        native = dict(sessionId=self.session, toolCallId=tid, requestId=rid)
        aid, future = self.ask(self.inbox, tool, native, "allow_once" in options)
        self.requests[rid] = Pending(aid, tid, options, future)

    @staticmethod
    def check_mode(options):
        for option in options:
            if option.get("id") == "mode":
                require(option["currentValue"] == "default", "Antigravity 已離開預設核准模式")

    def update(self, update):
        kind = update["sessionUpdate"]
        if kind == "current_mode_update":
            require(update["currentModeId"] == "default", "Antigravity 已離開預設核准模式")
        elif kind == "config_option_update":
            self.check_mode(update["configOptions"])
        elif kind == "agent_message_chunk":
            content = update["content"]
            if content.get("type") == "text":
                self.turn = True
                self.acc.text_delta(content["text"])
                self.acc.handoff_text += content["text"]
        elif kind in ("tool_call", "tool_call_update"):
            tid = update["toolCallId"]
            require(identifier(tid), "ACP 工具識別碼無效")
            if tid in self.closed_tools:
                return
            self.turn = True
            old = self.tools.get(tid, {})
            tool = {**old, **update}
            status = tool.get("status")
            if not old:
                self.acc.handoff_text = ""
                self.acc.tool(tool.get("name") or tool.get("kind") or "ACP")
            done = status in ("completed", "failed")
            for rid, req in list(self.requests.items()):
                if req.tid == tid and (done or any(old.get(k) != tool.get(k) for k in TOOL_FIELDS)):
                    self.withdraw(rid)
            if done:
                self.closed_tools.add(tid)
                self.tools.pop(tid, None)
                if tid in self.decisions:
                    self.inbox.tool_finished(self.decisions.pop(tid), status)
            elif tid not in self.closed_tools:
                self.tools[tid] = tool

    def reply(self, rid, option=None, *, decision=False):
        outcome = {"outcome": "cancelled"} if option is None else {"outcome": "selected", "optionId": option}
        self.enqueue(dict(jsonrpc="2.0", id=rid, result={"outcome": outcome}), rid if decision else None)

    def withdraw(self, rid):
        request = self.requests.pop(rid)
        self.closed_tools.add(request.tid)
        self.tools.pop(request.tid, None)
        self.inbox.cancel(request.aid)
        require(not (self.partial and self.outgoing[0][0] == rid), "ACP 在決策傳送途中撤回請求")
        self.outgoing = deque(row for row in self.outgoing if row[0] != rid)
        self.reply(rid)

    def queue_decisions(self):
        for rid, request in self.requests.items():
            future = request.future
            if future is None or not future.done() or future.cancelled():
                continue
            kind = "reject_once" if future.result() == "deny" else "allow_once"
            self.reply(rid, request.options.get(kind), decision=True)
            request.future = None

    def delivered(self, rid):
        request = self.requests.pop(rid)
        record = self.inbox.delivered(request.aid)
        self.decisions[request.tid] = request.aid
        self.denied |= record["status"] == "denied"

    def interrupt(self):
        self.interrupting = True
        if self.partial or self.method != "session/prompt":
            return False
        self.outgoing.clear()
        for rid in list(self.requests):
            self.withdraw(rid)
        self.enqueue(dict(jsonrpc="2.0", method="session/cancel", params={"sessionId": self.session}))
        return True


def run(proc, prompt, inbox, acc, parse, limit, stopped, stderr_tail, raw_log, *, session, model, effort,
        ask=request_permission):
    channel = Channel(proc, inbox, acc, prompt, session, model, effort, ask)
    rpc_stdio.drive(channel, "Antigravity ACP", limit, stopped, stderr_tail)
