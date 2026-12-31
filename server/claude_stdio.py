"""One Claude print-mode turn over the SDK's bidirectional JSON-lines channel."""
from collections import deque
import json
import os
import select
import signal
import subprocess
import time
import uuid

from stream_io import byte_lines


class ProtocolError(ValueError):
    pass


def frame(message):
    return memoryview((json.dumps(message, ensure_ascii=False) + "\n").encode())


def operation(name, args):
    """Validate the same operation on either side of the SSH boundary."""
    required = {"Bash": ("command",), "Read": ("file_path",), "Write": ("file_path", "content"),
                "Edit": ("file_path", "old_string", "new_string")}
    if (not isinstance(name, str) or not name.strip() or not isinstance(args, dict)
            or any(not isinstance(args.get(key), str) for key in required.get(name, ()))
            or name in required and not args[required[name][0]].strip()):
        raise ProtocolError("Claude Code 權限請求的工具參數格式錯誤")
    return name.lower() if name in required else "mcp" if name.startswith("mcp__") else "tool"


class Channel:
    def __init__(self, proc, inbox, prompt):
        self.proc = proc
        self.inbox = inbox
        self.prompt = prompt
        self.init_id = uuid.uuid4().hex
        self.ready = False
        self.finished = False
        self.requests = {}
        self.tool_ids = {}
        self.seen = set()
        self.partial = None
        # A plain local chat may keep the process for its guess at the next message (next_prompt.py).
        self.linger = getattr(inbox, "linger", None)
        self.guess = None
        self.kept = False
        hello = {"subtype": "initialize", **({"promptSuggestions": True} if self.linger else {})}
        self.outgoing = deque([(None, frame({"type": "control_request", "request_id": self.init_id, "request": hello}))])

    def receive(self, event):
        kind = event.get("type")
        if kind == "control_response":
            response = event.get("response")
            if (self.ready or not isinstance(response, dict) or response.get("request_id") != self.init_id
                    or response.get("subtype") != "success" or not isinstance(response.get("response"), dict)):
                raise ProtocolError("Claude Code 核准協議初始化失敗")
            self.ready = True
            self.outgoing.append((None, frame({"type": "user", "message": {"role": "user", "content": self.prompt}})))
        elif kind == "control_cancel_request":
            rid = event.get("request_id")
            if not isinstance(rid, str):
                raise ProtocolError("Claude Code 取消請求格式錯誤")
            if rid in self.requests:
                aid, _, _ = self.requests.pop(rid)
                self.inbox.cancel(aid)
                # A partially sent JSON line cannot be withdrawn safely.
                if self.partial == rid:
                    raise ProtocolError("Claude Code 在回傳決策時取消了請求")
                self.outgoing = deque(item for item in self.outgoing if item[0] != rid)
        elif kind == "control_request":
            req, rid = event.get("request"), event.get("request_id")
            if (not self.ready or self.finished or not isinstance(req, dict) or req.get("subtype") != "can_use_tool"
                    or not isinstance(rid, str) or not rid or rid in self.seen
                    or not isinstance(req.get("tool_name"), str) or not req["tool_name"]
                    or not isinstance(req.get("input"), dict)):
                raise ProtocolError("Claude Code 權限請求格式錯誤或協議不相容")
            self.seen.add(rid)
            name, args = req["tool_name"], req["input"]
            op = operation(name, args)
            description = req.get("description")
            aid, future = self.inbox.request(name, op, args, description if isinstance(description, str) else name)
            self.requests[rid] = (aid, future, args)
            # Some versions omit tool_use_id. Never infer completion from a grant
            # or from an ambiguous (reused) tool ID.
            tid = req.get("tool_use_id")
            if isinstance(tid, str) and tid:
                self.tool_ids[tid] = aid if tid not in self.tool_ids else None
        else:
            if self.finished:
                if kind == "prompt_suggestion":
                    self.guess = event  # it came in the same read as the reply
                return True
            if kind == "system" and event.get("permissionMode") == "bypassPermissions":
                raise ProtocolError("Claude Code 未啟用互動核准模式")
            if kind == "user" and self.tool_ids:
                for item in (event.get("message") or {}).get("content") or []:
                    if not isinstance(item, dict) or item.get("type") != "tool_result":
                        continue
                    tid = item.get("tool_use_id")
                    if self.tool_ids.get(tid) and isinstance(item.get("is_error"), bool):
                        self.inbox.tool_finished(self.tool_ids[tid], "failed" if item["is_error"] else "completed")
                        self.tool_ids[tid] = None
            if kind == "result":
                if not self.ready or self.requests:
                    raise ProtocolError("Claude Code 在核准通道就緒或完成前結束")
                self.finished = True
            return False
        return True

    def queue_decisions(self):
        for rid, (aid, future, args) in self.requests.items():
            if future is None or not future.done() or future.cancelled():
                continue
            decision = future.result()
            reply = ({"behavior": "deny", "message": "使用者拒絕這次操作。", "interrupt": False}
                     if decision == "deny" else {"behavior": "allow", "updatedInput": args})
            response = {"type": "control_response", "response": {"subtype": "success", "request_id": rid, "response": reply}}
            self.outgoing.append((rid, frame(response)))
            self.requests[rid] = (aid, None, None)

    def write(self):
        rid, data = self.outgoing[0]
        # Serialize stop/expiry with the actual nonblocking write, never a pipe wait.
        with self.inbox.lock:
            if self.inbox.closed:
                return
            sent = os.write(self.proc.stdin.fileno(), data[:65536])
            if sent < len(data):
                self.partial = rid
                self.outgoing[0] = (rid, data[sent:])
            else:
                self.partial = None
                self.outgoing.popleft()
                if rid is not None:
                    aid, _, _ = self.requests.pop(rid)
                    self.inbox.delivered(aid)


def exchange(channel, acc, parse, limit, stopped, stderr_tail, raw_log):
    proc = channel.proc
    deadline = time.monotonic() + limit
    poller = select.poll()
    stdout, stderr, stdin = (f.fileno() for f in (proc.stdout, proc.stderr, proc.stdin))
    buffers = {stdout: bytearray(), stderr: bytearray()}
    for fd in (*buffers, stdin):
        os.set_blocking(fd, False)
        poller.register(fd, select.POLLIN)
    while stdout in buffers and not stopped():
        if deadline and time.monotonic() >= deadline:
            raise ProtocolError("Claude Code 結束逾時" if channel.finished else
                                f"Claude Code 核准通道啟動逾時（{limit} 秒）")
        channel.queue_decisions()
        if not proc.stdin.closed:
            # Darwin requires a nonzero event mask to report a closed pipe reader.
            poller.modify(stdin, select.POLLOUT if channel.outgoing else select.POLLIN)
        events = poller.poll(100)
        if not events and proc.poll() is not None:
            # The peer can flush a final frame and exit between the two polls.
            # Do not wait for descendants that inherited a still-open pipe.
            events = poller.poll(0)
            if not events:
                break
        # A closed input pipe must not hide a response already on stdout.
        for fd, flags in sorted(events, key=lambda pair: pair[0] != stdout):
            if fd == stdin:
                if proc.stdin.closed:
                    continue
                if flags & (select.POLLHUP | select.POLLERR):
                    raise ProtocolError("Claude Code 核准輸入通道已中斷")
                if channel.outgoing:
                    channel.write()
                continue
            chunk = os.read(fd, 65536)
            if len(buffers[fd]) + len(chunk) > 16 * 1024 * 1024:
                raise ProtocolError("Claude Code 核准通道訊息過大")
            for line in byte_lines(buffers[fd], chunk):
                if not line.strip():
                    continue
                if fd == stderr:
                    stderr_tail.append(line.decode("utf-8", "replace").rstrip())
                    del stderr_tail[:-40]
                    continue
                event = json.loads(line)
                if not isinstance(event, dict):
                    raise ProtocolError("Claude Code 核准通道收到無效事件")
                if not channel.receive(event):
                    if raw_log:
                        raw_log.write(line.decode("utf-8"))
                    parse(event, acc)
                if channel.finished and channel.linger and acc.completed and not acc.error:
                    continue  # the rest of this read, then the process goes to whoever waits for its guess
                if channel.finished and not proc.stdin.closed:
                    poller.unregister(stdin)
                    proc.stdin.close()
                    deadline = time.monotonic() + limit
                elif channel.ready and not channel.finished and event.get("type") not in ("control_response", "keep_alive"):
                    deadline = None
            if not chunk:
                poller.unregister(fd)
                del buffers[fd]
        if (channel.finished and channel.linger and acc.completed and not acc.error and stdout in buffers
                and not channel.outgoing and not stopped()):
            rest = json.dumps(channel.guess).encode() + b"\n" if channel.guess else bytes(buffers[stdout])
            channel.kept = True
            return channel.linger(proc, rest)
    if not stopped():
        if not channel.finished:
            raise ProtocolError("Claude Code 核准通道提前結束，請確認 CLI 版本及登入狀態")
        try:
            proc.wait(timeout=limit)
        except subprocess.TimeoutExpired:
            raise ProtocolError("Claude Code 結束逾時") from None


def run(proc, prompt, inbox, acc, parse, limit, stopped, stderr_tail, raw_log):
    channel = Channel(proc, inbox, prompt)
    try:
        exchange(channel, acc, parse, int(limit), stopped, stderr_tail, raw_log)
    except (OSError, ValueError, TypeError, RecursionError) as exc:
        if not stopped():
            acc.error = str(exc) if isinstance(exc, ProtocolError) else "Claude Code 核准通道讀寫失敗或收到無效的 JSON"
            if not channel.ready and stderr_tail:
                acc.error += "\n" + "\n".join(stderr_tail)[-600:]
    finally:
        if not channel.kept:
            end(proc, channel)
        inbox.close("cancelled" if stopped() else "expired")


def end(proc, channel):
    if proc.poll() is None or not channel.finished:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        except PermissionError:
            # Darwin can report EPERM for an exiting process group. Reap the leader.
            proc.kill()
    for stream in (proc.stdin, proc.stdout, proc.stderr):
        stream.close()
    proc.wait()
