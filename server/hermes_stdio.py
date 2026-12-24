"""One Hermes gateway. Only an acknowledged, per-entry reply grants a run."""
from collections import deque
import json
import os
import re
import select
import signal
import subprocess
import time

from hermes_gateway import run_session
from stream_io import byte_lines


class ProtocolError(ValueError):
    pass


def frame(rid, method, params):
    return (json.dumps({"jsonrpc": "2.0", "id": rid, "method": method, "params": params},
                       ensure_ascii=False) + "\n").encode()


def choices(data):
    options = data.get("choices", ["once", "deny"])
    if (not isinstance(options, list) or not all(isinstance(v, str) for v in options)
            or not set(options) <= {"once", "session", "always", "deny"} or "deny" not in options
            or not isinstance(data.get("command"), str) or not data["command"].strip()
            or not isinstance(data.get("description", ""), str)):
        raise ProtocolError("Hermes 核准請求格式錯誤")
    if "once" not in options:
        return ("deny",)
    # A local run grant replays 'once' only. Never persist Hermes session/always.
    if ("session" in options and data.get("smart_denied", False) is False
            and data.get("pattern_key") != "mcp_elicitation"):
        return ("allow_once", "deny", "allow_run")
    return ("allow_once", "deny")


class Channel:
    def __init__(self, inbox, request, acc, forward_approval=None):
        self.inbox = inbox
        self.forward_approval = forward_approval
        self.request = request
        self.acc = acc
        self.sid = None
        self.seen = set()
        self.pending = {}
        self.sent = {}
        self.outgoing = deque()
        self.terminal = None

    def send(self, rid, method, params):
        self.outgoing.append(memoryview(frame(rid, method, params)))

    def ask(self, data):
        token = data.get("agentroom_id")
        if (not isinstance(token, str) or not re.fullmatch("[0-9a-f]{32}", token)
                or token in self.seen or self.terminal):
            raise ProtocolError("無法識別 Hermes 核准請求，已停止。請檢查 TUI gateway 版本。")
        self.seen.add(token)
        self.acc.activity = True
        available = choices(data)
        if self.forward_approval:
            self.pending[token] = self.forward_approval(data, available)
            return
        inputs = {"command": data["command"], "cwd": self.request["cwd"]}
        self.pending[token] = self.inbox.request("Hermes", "hermes", inputs, data.get("description", ""),
                                                 decisions=available)

    def write(self, fd):
        with self.inbox.lock:
            if self.inbox.closed:
                return
            if self.outgoing:
                chunk = self.outgoing[0]
                n = os.write(fd, chunk[:65536])
                if n == len(chunk):
                    self.outgoing.popleft()
                else:
                    self.outgoing[0] = chunk[n:]
                return
            for token, (_, future) in self.pending.items():
                if future.cancelled() or not future.done() or token in self.sent:
                    continue
                params = {"session_id": self.sid, "agentroom_id": token,
                          "choice": "deny" if future.result() == "deny" else "once"}
                # A control frame fits in PIPE_BUF. Don't leave a partial grant
                # buffered behind a later stop/expiry.
                line = frame(token, "agentroom.approval.respond", params)
                if len(line) > select.PIPE_BUF or os.write(fd, line) != len(line):
                    raise ProtocolError("Hermes 核准回覆未完整送出")
                self.sent[token] = time.monotonic() + 10
                return

    def receive(self, msg):
        if not isinstance(msg, dict):
            raise ProtocolError("Hermes 回傳無效事件")
        rid = msg.get("id")
        if isinstance(rid, str):
            result = msg.get("result")
            if (rid not in self.sent or msg.get("error") or not isinstance(result, dict)
                    or result.get("agentroom_id") != rid or type(result.get("resolved")) is not int
                    or result["resolved"] not in (0, 1)):
                raise ProtocolError("Hermes 未確認核准結果")
            del self.sent[rid]
            item = self.pending.pop(rid, None)
            with self.inbox.lock:
                if item and not self.inbox.closed:
                    if result["resolved"]:
                        self.inbox.delivered(item[0])
                    else:
                        self.inbox.cancel(item[0])
            return
        if rid is not None and (type(rid) is not int or rid not in (1, 2)):
            raise ProtocolError("Hermes 回覆識別錯誤")
        # Only the initial resume RPC can fail before prompt.submit. Never infer
        # a safe retry from a later message or a disconnected process.
        error = msg.get("error")
        if (rid == 1 and not self.sid and self.request.get("session") and isinstance(error, dict)
                and error.get("code") == 4007 and error.get("message") == "session not found"):
            self.acc.session_missing = True
        if rid == 1 and not msg.get("error"):
            sid = msg["result"]["session_id"]
            if self.sid or not isinstance(sid, str) or not sid or len(sid) > 128:
                raise ProtocolError("Hermes 工作階段識別錯誤")
            self.sid = sid
        event = msg.get("params", {}) if msg.get("method") == "event" else {}
        if self.sid and event.get("session_id") == self.sid:
            kind = event.get("type")
            if kind == "approval.request":
                self.ask(event["payload"])
                return
            if kind == "agentroom.approval.expired":
                item = self.pending.pop(event["payload"]["agentroom_id"], None)
                if item:
                    self.inbox.cancel(item[0])
                return
            if kind == "message.complete":
                # The worker can finish before the gateway writes the RPC ack.
                self.terminal = msg
                return
        return msg

    def messages(self, proc, limit, stopped, stderr_tail):
        out, err, inp = (s.fileno() for s in (proc.stdout, proc.stderr, proc.stdin))
        buffers = {out: bytearray(), err: bytearray()}
        poll = select.poll()
        for fd in (out, err, inp):
            os.set_blocking(fd, False)
            poll.register(fd, select.POLLIN)
        deadline = time.monotonic() + limit
        while not stopped():
            if self.terminal and not self.sent:
                if self.pending:
                    raise ProtocolError("Hermes 在核准完成前結束本輪")
                yield self.terminal
                return
            now = time.monotonic()
            if (deadline and now >= deadline) or any(now >= t for t in self.sent.values()):
                raise ProtocolError("Hermes 未在期限內回應，已停止本輪。")
            ready = not self.terminal and (self.outgoing or any(
                f.done() and token not in self.sent for token, (_, f) in self.pending.items()))
            poll.modify(inp, select.POLLOUT if ready else select.POLLIN)
            events = poll.poll(80)
            if not events and proc.poll() is not None:
                break
            for fd, flags in sorted(events, key=lambda item: item[0] == inp):
                if fd == inp:
                    if self.terminal:
                        continue
                    if flags & (select.POLLERR | select.POLLHUP):
                        raise ProtocolError("Hermes 核准通道已中斷")
                    if flags & select.POLLOUT:
                        try:
                            self.write(inp)
                        except BlockingIOError:
                            pass
                    continue
                chunk = os.read(fd, 65536)
                if not chunk:
                    poll.unregister(fd)
                    if fd == out and not (self.terminal and not self.sent):
                        raise ProtocolError("Hermes 已離線，核准通道已關閉。")
                for line in byte_lines(buffers[fd], chunk):
                    if fd == err:
                        stderr_tail.append(line.decode("utf-8", "replace").rstrip())
                        del stderr_tail[:-20]
                    elif line.strip():
                        result = self.receive(json.loads(line))
                        if result is not None:
                            yield result
                        if self.sid and not self.outgoing:
                            deadline = None


def run(proc, prompt, inbox, acc, parse, limit, stopped, stderr_tail, raw_log, *, request, forward_approval=None):
    channel = Channel(inbox, request, acc, forward_approval)

    def publish(kind, **fields):
        event = dict(type=kind, **fields)
        if raw_log:
            raw_log.write(json.dumps(event, ensure_ascii=False) + "\n")
        parse(event, acc)

    try:
        run_session(request, channel.send, channel.messages(proc, limit, stopped, stderr_tail), publish,
                    provider_failure=getattr(acc, "provider_failure", None))
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError) as exc:
        if not stopped():
            acc.error = (str(exc) if type(exc) in (ValueError, ProtocolError)
                         else "Hermes 核准通道收到無效資料或傳送失敗")
    finally:
        inbox.close("cancelled" if stopped() else "expired")
        proc.stdin.close()
        try:
            proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            proc.wait()
        proc.stdout.close()
        proc.stderr.close()
        if request.get("cleanup"):
            try:
                subprocess.run(request["cleanup"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, timeout=10)
            except (OSError, subprocess.TimeoutExpired):
                acc.error = acc.error or "請在 Docker 檢查本輪的暫存容器是否已移除。"
