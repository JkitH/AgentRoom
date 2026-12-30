"""One Codex App Server turn over duplex JSONL, on the laptop or installed gate."""
from collections import deque
from concurrent.futures import Future
from dataclasses import dataclass
import os
from typing import Optional

import rpc_stdio
from rpc_stdio import ProtocolError, require


def initialize():
    return {"clientInfo": {"name": "agentroom", "version": "1"},
            "capabilities": {"experimentalApi": True, "requiredHumanApproval": True}}


def probe(binary, env):
    """A real App Server handshake without starting a thread or sending a prompt."""
    frame = {"id": "approval-probe", "method": "initialize", "params": initialize()}
    return rpc_stdio.probe([binary, "app-server"], env, frame) is not None


@dataclass
class PendingApproval:
    aid: str
    method: str
    params: dict
    future: Optional[Future]


def identifier(value):
    return isinstance(value, str) and bool(value.strip())


def valid_permissions(profile):
    """Only round-trip scopes this client can show. Do not normalize or broaden paths."""
    if not isinstance(profile, dict) or profile.keys() - {"fileSystem", "network"}:
        return False
    net, fs = profile.get("network"), profile.get("fileSystem")
    if net is not None and (not isinstance(net, dict) or net.keys() - {"enabled"}
                            or (net.get("enabled") is not None and type(net["enabled"]) is not bool)):
        return False
    network_enabled = bool(net and net.get("enabled"))
    if fs is None:
        return network_enabled
    if not isinstance(fs, dict) or fs.keys() - {"read", "write", "entries", "globScanMaxDepth"}:
        return False
    for key in ("read", "write"):
        paths = fs.get(key)
        if paths is not None and (not isinstance(paths, list) or not all(identifier(p) and os.path.isabs(p) for p in paths)):
            return False
    entries = fs.get("entries")
    if entries is not None:
        if not isinstance(entries, list):
            return False
        for entry in entries:
            if not isinstance(entry, dict) or entry.get("access") not in ("read", "write", "deny"):
                return False
            path = entry.get("path")
            if not isinstance(path, dict):
                return False
            kind = path.get("type")
            if kind == "path":
                if not identifier(path.get("path")) or not os.path.isabs(path["path"]):
                    return False
            elif kind == "glob_pattern":
                if not identifier(path.get("pattern")):
                    return False
            elif kind == "special":
                if not isinstance(path.get("value"), dict) or not identifier(path["value"].get("kind")):
                    return False
            else:
                return False
    depth = fs.get("globScanMaxDepth")
    return (depth is None or (type(depth) is int and depth > 0)) and bool(network_enabled or entries or fs.get("read") or fs.get("write"))


def validate_changes(changes):
    require(isinstance(changes, list) and changes, "Codex 缺少可核對的檔案修改內容")
    for change in changes:
        require(isinstance(change, dict) and identifier(change.get("path")) and isinstance(change.get("diff"), str)
                and isinstance(change.get("kind"), dict) and change["kind"].get("type") in ("add", "update", "delete"),
                "Codex 檔案修改內容格式錯誤")
        move_path = change["kind"].get("move_path")
        require(move_path is None or identifier(move_path), "Codex 檔案移動路徑格式錯誤")


def valid_command_decision(value):
    if isinstance(value, str):
        return value in ("accept", "acceptForSession", "decline", "cancel")
    if not isinstance(value, dict) or len(value) != 1:
        return False
    name, data = next(iter(value.items()))
    if not isinstance(data, dict):
        return False
    if name == "acceptWithExecpolicyAmendment":
        args = data.get("execpolicy_amendment")
        return isinstance(args, list) and all(isinstance(arg, str) for arg in args)
    if name == "applyNetworkPolicyAmendment":
        rule = data.get("network_policy_amendment")
        return isinstance(rule, dict) and identifier(rule.get("host")) and rule.get("action") in ("allow", "deny")
    return False


def approval(method, p, item):
    """Return the preview and the choices safe for this particular native request."""
    why = p.get("reason")
    require(why is None or isinstance(why, str), "Codex 核准原因格式錯誤")
    fields = {}
    if why:
        fields["reason"] = why
    if method == "item/permissions/requestApproval":
        profile = p.get("permissions")
        require(valid_permissions(profile) and identifier(p.get("cwd")), "Codex 額外權限的範圍不明")
        fields.update(permissions=profile, cwd=p["cwd"])
        return ("permissions", fields, ("deny", "allow_permissions"), "turn")
    if method == "item/fileChange/requestApproval":
        changes = item.get("changes")
        require(item.get("type") == "fileChange", "Codex 缺少可核對的檔案修改內容")
        validate_changes(changes)
        fields["changes"] = changes
        if p.get("grantRoot") is not None:
            fields["grantRoot"] = p["grantRoot"]
            return ("file_change", fields, ("deny",), "session")
        return ("file_change", fields, ("deny", "allow_once", "allow_run"), "operation")

    net, extra = p.get("networkApprovalContext"), p.get("additionalPermissions")
    kind = p.get("kind", "command")
    require(kind in ("command", "humanCommand", "writeStdin"), "Codex 指令類型格式錯誤")
    # Only absent or null fields may refer back to the native command item.
    for key, label in (("command", "指令"), ("cwd", "工作目錄")):
        value = p.get(key)
        if value is None and item.get("type") == "commandExecution" and (key == "cwd" or p.get("approvalId") is None):
            value = item.get(key)
        if value is not None:
            require(identifier(value), f"Codex {label}格式錯誤")
            fields[key] = value
    if extra is not None:
        require(valid_permissions(extra), "Codex 指令要求的額外權限範圍不明")
        fields["additionalPermissions"] = extra
    choices = ["deny"]
    offered = p.get("availableDecisions")
    if offered is not None:
        require(isinstance(offered, list) and all(valid_command_decision(d) for d in offered),
                "Codex 可用決策格式錯誤")
    allow = offered is None or "accept" in offered
    if net is not None:
        require(isinstance(net, dict) and identifier(net.get("host")) and identifier(net.get("protocol")),
                "Codex 網路目標不明")
        fields["networkApprovalContext"] = net
        if allow:
            choices.append("allow_once")
        return "network", fields, choices, "destination"
    require("command" in fields and "cwd" in fields, "Codex 缺少完整指令或工作目錄")
    fields["kind"] = kind
    if allow and kind in ("command", "humanCommand"):
        choices.append("allow_once")
        if kind == "command" and extra is None:
            choices.append("allow_run")
    return "bash", fields, choices, "operation"


class Channel(rpc_stdio.Channel):
    def __init__(self, proc, inbox, acc, prompt, session, model, effort):
        super().__init__(proc, inbox, acc)
        self.prompt, self.session, self.model, self.effort = prompt, session, model, effort
        self.cwd = inbox.context["cwd"]
        self.thread = self.turn = None
        self.pending_rpc = set()
        self.steering = None
        self.before_turn_ack = []
        self.requests = {}
        self.seen = set()
        self.items = {}
        self.completed_items = set()
        self.delivered_items = {}
        self.streams = {}
        self.acc.handoff_text = ""
        self.has_final_answer = False
        self.call("initialize", initialize())

    def call(self, method, params):
        self.pending_rpc.add(method)
        self.enqueue({"method": method, "id": method, "params": params})

    def response(self, rid, event):
        if self.steering and rid == self.steering[0]:
            _, done = self.steering
            self.steering = None
            result = event.get("result") or {}
            error = event.get("error") or {}
            done("error" not in event and isinstance(result, dict) and result.get("turnId") == self.turn
                 and not self.interrupting, isinstance(error, dict) and error.get("code") == -32601)
            return
        require(rid in self.pending_rpc, "Codex 回覆了未知的協議請求")
        self.pending_rpc.remove(rid)
        if "error" in event:
            message = (event["error"] or {}).get("message", "")
            if rid == "thread/resume" and "no rollout found" in message.lower():
                message = "thread not found: " + message
            failure = f"Codex {rid} 失敗：{message}"
            if rid == "turn/start" and getattr(self.acc, "provider_failure", None):
                self.acc.provider_failure("codex", failure, event["error"])
            raise ProtocolError(failure)
        result = event["result"]
        if rid == "initialize":
            self.enqueue({"method": "initialized"})
            params = {"cwd": self.cwd, "sandbox": "workspace-write", "approvalPolicy": "on-request",
                      "approvalsReviewer": "user", "config": {"features": {"request_permissions_tool": True},
                      "sandbox_workspace_write": {"network_access": False, "writable_roots": []}}}
            if self.model:
                params["model"] = self.model
            if self.session:
                params["threadId"] = self.session
            self.call("thread/resume" if self.session else "thread/start", params)
        elif rid in ("thread/start", "thread/resume"):
            sandbox = result["sandbox"]
            require(result.get("approvalPolicy") == "on-request" and result.get("approvalsReviewer") == "user"
                    and sandbox.get("type") == "workspaceWrite" and not sandbox.get("networkAccess")
                    and all(os.path.commonpath([os.path.realpath(self.cwd), os.path.realpath(root)]) == os.path.realpath(self.cwd)
                            for root in sandbox.get("writableRoots", []))
                    and os.path.realpath(result["cwd"]) == os.path.realpath(self.cwd),
                    "Codex 未確認工作區沙盒與聊天室核准政策")
            self.thread = result["thread"]["id"]
            require(identifier(self.thread) and (not self.session or self.session == self.thread), "Codex Thread 不相符")
            self.acc.session_id = self.thread
            self.acc.model = result.get("model")
            self.call("turn/start", {"threadId": self.thread, "effort": self.effort or None,
                                     "input": [{"type": "text", "text": self.prompt}]})
        elif rid == "turn/start":
            self.bind_turn(result["turn"]["id"])
            early, self.before_turn_ack = self.before_turn_ack, []
            for event in early:
                self.receive(event)

    def bind_turn(self, tid):
        require(identifier(tid) and (self.turn is None or self.turn == tid), "Codex Turn 不相符")
        self.turn = tid

    def native_request(self, rid, method, p):
        require((identifier(rid) or type(rid) is int) and rid not in self.seen, "Codex 重複或無效的請求識別碼")
        self.seen.add(rid)
        if method not in ("item/commandExecution/requestApproval", "item/fileChange/requestApproval",
                          "item/permissions/requestApproval"):
            self.acc.tool("不支援的互動", method, error=True)
            if method == "mcpServer/elicitation/request":
                self.enqueue({"id": rid, "result": {"action": "decline", "content": None}})
            else:
                self.enqueue({"id": rid, "error": {"code": -32601, "message": "AgentRoom does not support this interaction"}})
            return
        self.open_approval(rid, method, p)

    def open_approval(self, rid, method, p, *, revised=False):
        iid = p.get("itemId")
        require(not self.finished and not self.interrupting and self.turn and p.get("threadId") == self.thread and p.get("turnId") == self.turn
                and identifier(iid) and iid not in self.completed_items, "Codex 核准請求的 Thread、Turn 或操作已失效")
        op, fields, decisions, scope = approval(method, p, self.items.get(iid, {}))
        require(p.get("approvalId") is None or identifier(p["approvalId"]), "Codex 原生核准識別碼無效")
        ids = {k: p[k] for k in ("threadId", "turnId", "itemId", "approvalId") if p.get(k) is not None}
        ids["requestId"] = rid
        aid, future = self.inbox.request(method, op, fields, p.get("reason") or "", decisions=decisions,
                                         scope=scope, native=ids, require_confirmation=revised)
        self.acc.activity = True
        self.requests[rid] = PendingApproval(aid, method, p, future)

    def withdraw(self, rid):
        if rid not in self.requests:
            return
        request = self.requests.pop(rid)
        self.inbox.cancel(request.aid)
        require(not (self.partial and self.outgoing[0][0] == rid), "Codex 在決策傳送途中撤回請求")
        self.outgoing = deque(row for row in self.outgoing if row[0] != rid)

    def update_patch(self, iid, changes):
        item = self.items.get(iid)
        if not item or item["type"] != "fileChange" or item.get("changes") == changes:
            return
        validate_changes(changes)
        # Replace the card and any unsent decision together. An old tab must
        # never approve the new bytes using the previous preview's ID.
        with self.inbox.lock:
            self.items[iid] = dict(item, changes=changes)
            for rid, request in list(self.requests.items()):
                if request.method == "item/fileChange/requestApproval" and request.params["itemId"] == iid:
                    self.withdraw(rid)
                    self.open_approval(rid, request.method, request.params, revised=True)

    def receive(self, event):
        method, rid, p = event.get("method"), event.get("id"), event.get("params") or {}
        # A notification may precede our turn/start response. Establish identity
        # from that response before exposing any native request to the room.
        if method and self.thread and not self.turn and "turn/start" in self.pending_rpc and p.get("threadId") == self.thread:
            require(len(self.before_turn_ack) < 512, "Codex 在確認 Turn 前送出過多事件")
            self.before_turn_ack.append(event)
            return
        if method is None:
            self.response(rid, event)
        elif rid is not None:
            self.native_request(rid, method, p)
        elif method == "account/rateLimits/updated":
            # About the account, so it names no thread. The installed gate only forwards; the laptop reads it.
            if getattr(self.acc, "account_limits", None):
                self.acc.account_limits(p.get("rateLimits"))
        elif not self.thread or p.get("threadId") != self.thread:
            return
        elif method == "serverRequest/resolved":
            self.withdraw(p["requestId"])
        elif method == "turn/started":
            require(self.turn and self.turn == p["turn"]["id"], "Codex 啟動了未要求的 Turn")
        elif method == "turn/completed":
            require(self.turn and p["turn"]["id"] == self.turn, "Codex 回合結束識別碼不符")
            self.finished = True
            self.acc.completed = p["turn"]["status"] == "completed"
            if self.acc.completed and self.requests:
                raise ProtocolError("Codex 在核准請求完成前結束回合")
            if not self.acc.completed:
                error = p["turn"].get("error") or {}
                self.acc.error = error.get("message") or "Codex 回合已中止"
                if (p["turn"]["status"] == "failed" and not self.interrupting and not self.requests
                        and getattr(self.acc, "provider_failure", None)):
                    self.acc.provider_failure("codex", self.acc.error, error)
        elif self.turn and p.get("turnId") == self.turn:
            if method == "item/agentMessage/delta":
                iid, delta = p["itemId"], p["delta"]
                if iid not in self.streams and self.acc.text:
                    self.acc.need_sep = True
                self.streams[iid] = True
                self.acc.text_delta(delta)
            elif method in ("item/started", "item/completed"):
                self.item(p["item"], method == "item/completed")
            elif method == "item/fileChange/patchUpdated":
                self.update_patch(p["itemId"], p["changes"])

    def finish_message(self, item):
        iid = item["id"]
        phase = item.get("phase") or self.items.get(iid, {}).get("phase")
        require(isinstance(item.get("text"), str), "Codex 回覆文字格式錯誤")
        # Stream all phases. Only a final answer or the last completed
        # message from a legacy provider may address another agent.
        if phase == "final_answer":
            self.acc.handoff_text = item["text"]
            self.has_final_answer = True
        elif not self.has_final_answer:
            self.acc.handoff_text = item["text"] if phase is None else ""
        if iid not in self.streams:
            self.acc.need_sep = bool(self.acc.text)
            self.acc.text_delta(item["text"])

    def finish_tool(self, item):
        outcome = item.get("status")
        if outcome not in ("completed", "failed", "declined"):
            return
        if item["type"] == "commandExecution" and item.get("exitCode") not in (None, 0):
            outcome = "failed"
        # Native completion identifies the parent item, not individual callbacks.
        # Leave ambiguous successes unattributed instead of crediting every card.
        records = self.delivered_items.pop(item["id"], [])
        allowed = [r for r in records if r["status"] == "allowed"]
        for record in records:
            if record["status"] == "denied" or len(allowed) == 1:
                self.inbox.tool_finished(record["approval_id"], outcome)

    def item(self, item, done):
        iid, kind = item["id"], item["type"]
        if kind == "userMessage" and getattr(self.inbox, "input_read", None):
            # Accepting an added message only queues it. This is where the model gets to see it.
            self.inbox.input_read(iid, item.get("clientId"), "".join(
                part["text"] for part in item.get("content") or [] if part.get("type") == "text"))
        if not done and kind == "fileChange" and getattr(self.acc, "before_change", None):
            for change in item.get("changes") or []:
                self.acc.before_change(change.get("path"))
        if done:
            if kind == "agentMessage":
                self.finish_message(item)
            elif kind in ("commandExecution", "fileChange"):
                self.finish_tool(item)
            self.completed_items.add(iid)
            self.items.pop(iid, None)
            for rid, request in list(self.requests.items()):
                if request.params["itemId"] == iid:
                    self.withdraw(rid)
        elif kind == "fileChange" and iid in self.items:
            self.update_patch(iid, item["changes"])
        elif kind in ("commandExecution", "fileChange", "agentMessage"):
            self.items[iid] = item
        checked = getattr(self.acc, "checked", None) if done else None
        if checked and kind == "commandExecution":
            checked.ran(item["command"], item.get("exitCode"), item.get("aggregatedOutput"))
        elif checked and kind == "fileChange":
            for change in item["changes"]:
                if item["status"] == "completed":
                    checked.edited(change["path"])
                if item["status"] != "declined":
                    checked.tried(change["path"], item["status"] == "failed")
        elif checked and kind == "mcpToolCall":
            checked.elsewhere()
        if kind == "commandExecution":
            if not done:
                self.acc.tool("執行指令", item["command"][:160])
            elif item.get("status") in ("failed", "declined") or item.get("exitCode") not in (0, None):
                self.acc.tool("指令未完成", item["command"][:160], error=True)
        elif kind == "fileChange" and done:
            for change in item["changes"]:
                self.acc.tool("修改檔案", change["path"], error=item["status"] != "completed")
        elif kind == "mcpToolCall" and not done:
            self.acc.tool(item["tool"], item["server"])

    def queue_decisions(self):
        # The driver is the only writer to the channel. Bind each correction
        # to the acknowledged turn, never a subsequent turn in the thread.
        take = getattr(self.inbox, "take_steer", None)
        if take and self.turn and not self.steering:
            update = take()
            if update:
                rid, text, done = update
                self.steering = rid, done
                self.enqueue({"method": "turn/steer", "id": rid,
                              "params": {"threadId": self.thread, "expectedTurnId": self.turn, "clientUserMessageId": rid,
                                         "input": [{"type": "text", "text": text}]}})
        for rid, request in self.requests.items():
            future = request.future
            if future is None or not future.done() or future.cancelled():
                continue
            decision = future.result()
            if request.method != "item/permissions/requestApproval":
                native = {"deny": "decline", "allow_once": "accept", "allow_run": "accept"}
                result = {"decision": native[decision]}
            else:
                require(decision in ("deny", "allow_permissions"), "Codex 額外權限決策不符")
                profile = request.params["permissions"]
                result = {"permissions": profile if decision == "allow_permissions" else {}, "scope": "turn"}
            self.enqueue({"id": rid, "result": result}, rid)
            request.future = None

    def interrupt(self):
        self.interrupting = True
        if self.partial or not self.turn:
            return False
        self.outgoing.clear()
        self.call("turn/interrupt", {"threadId": self.thread, "turnId": self.turn})
        return True

    def delivered(self, rid):
        request = self.requests.pop(rid)
        record = self.inbox.delivered(request.aid)
        # Permission grants and managed checkpoints do not execute
        # the command whose item they reference.
        if record["operation_type"] in ("file_change", "bash") and request.params.get("kind", "command") == "command":
            self.delivered_items.setdefault(request.params["itemId"], []).append(record)


def run(proc, prompt, inbox, acc, parse, limit, stopped, stderr_tail, raw_log, *, session, model, effort):
    channel = Channel(proc, inbox, acc, prompt, session, model, effort)
    channel.linger = getattr(inbox, "linger", None)  # a plain local chat may ask for a guess at the next message
    rpc_stdio.drive(channel, "Codex App Server", limit, stopped, stderr_tail)
