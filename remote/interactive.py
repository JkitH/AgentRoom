"""Host side of an interactive run. The laptop owns all user decisions."""
from concurrent.futures import Future
from dataclasses import dataclass
import os
from pathlib import Path
import pwd
import re
import signal
import subprocess
import threading
import time
import uuid

import claude_stdio
import codex_stdio
from project_folders import project_dir
from ssh_protocol import DECISION_SECONDS, Link, VERSION, require


def capability(base):
    stamp = (Path(base) / "approval-id").read_text().strip()
    require(re.fullmatch("[0-9a-f]{32}", stamp))
    return {"version": VERSION, "binding": stamp, "account": pwd.getpwuid(os.geteuid()).pw_name}


@dataclass
class Pending:
    future: Future
    deadline: float
    operation: str
    allowed: set


class RemoteInbox:
    """Bridge validated native requests. Never forward user-supplied updatedInput."""

    def __init__(self, link, current, cwd):
        self.context = {"cwd": cwd}
        self.link = link
        self.current = current
        self.lock = threading.RLock()
        self.closed = False
        self.expired = False
        self.pending = {}
        self.delivered_keys = set()
        self.withdrawn = set()

    def request(self, name, op, args, description, *, decisions=None, scope=None, native=None,
                require_confirmation=False):
        require(self.current() and len(self.pending) < 64)
        key = uuid.uuid4().hex
        future = Future()
        options = {}
        if native:
            options.update(decisions=decisions, scope=scope, native=native, revised=require_confirmation)
        allowed = set(decisions or ("deny", "allow_once")) - {"allow_run"}
        self.pending[key] = Pending(future, time.monotonic() + DECISION_SECONDS, op, allowed)
        self.link.send("request", key=key, name=name, operation=op, args=args, description=description, **options)
        return key, future

    def delivered(self, key):
        pending = self.pending.pop(key)
        self.delivered_keys.add(key)
        self.link.send("delivered", key=key)
        return {"approval_id": key, "operation_type": pending.operation,
                "status": "denied" if pending.future.result() == "deny" else "allowed"}

    def tool_finished(self, key, outcome):
        if key in self.delivered_keys:
            self.delivered_keys.remove(key)
            self.link.send("outcome", key=key, outcome=outcome)

    def cancel(self, key):
        future = self.pending.pop(key).future
        if not future.done():
            self.withdrawn.add(key)
            future.cancel()
        self.link.send("cancel", key=key)

    def pump(self):
        if self.closed:
            return True
        try:
            self.link.heartbeat()
            if self.pending:
                self.expired = any(time.monotonic() >= pending.deadline for pending in self.pending.values())
                require(not self.expired and self.current())
            for _ in range(64):
                packet = self.link.poll()
                if packet is None:
                    break
                kind, body = packet
                if kind == "ping" and not body:
                    continue
                if kind == "stop" and not body:
                    self.closed = True
                    break
                require(kind == "decision" and set(body) == {"key", "decision"})
                key, decision = body["key"], body["decision"]
                require(isinstance(key, str) and decision in ("allow_once", "allow_permissions", "deny"))
                if key in self.withdrawn:
                    self.withdrawn.remove(key)  # a decision crossed the native withdrawal
                    continue
                pending = self.pending.get(key)
                require(pending and not pending.future.done() and decision in pending.allowed)
                pending.future.set_result(decision)
        except (EOFError, OSError, ValueError, TypeError, RecursionError):
            self.closed = True
        return self.closed

    def close(self, status):
        self.closed = True
        for pending in self.pending.values():
            pending.future.cancel()


class CodexResult:
    """Only send display events and the validated final response, never raw RPC frames."""
    completed = activity = need_sep = False
    error = session_id = model = None
    text = handoff_text = ""

    def __init__(self, link):
        self.link = link

    def text_delta(self, delta):
        if delta:
            self.link.send("codex_text", delta=delta, separate=self.need_sep)
            self.text = delta  # Channel only checks whether text was already emitted.
            self.need_sep = False

    def tool(self, name, detail="", error=False):
        self.link.send("codex_tool", name=name, error=error)
        self.need_sep = True


def run(req, argv, env, cwd, base, max_prompt):
    """Bind the SDK subprocess to this one SSH connection and directory inode."""
    channel = req.get("channel")
    require(isinstance(channel, str) and re.fullmatch("[0-9a-f]{32}", channel))
    info = capability(base)
    require(req.get("capability") == info and req.get("cwd") == cwd)
    folder = os.stat(cwd)

    def current():
        return (capability(base) == info and project_dir(cwd) == cwd
                and os.path.samestat(folder, os.stat(cwd)))

    link = Link(0, 1, req["run_id"], channel)
    inbox = RemoteInbox(link, current, cwd)

    def terminate(*_):
        inbox.closed = True

    for sig in (signal.SIGHUP, signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, terminate)
    link.send("hello", agent=req["agent"], capability=info, cwd=cwd)
    packet = None
    while not packet and not inbox.closed:
        link.heartbeat()
        packet = link.poll(0.2)
    require(packet and packet[0] == "start" and set(packet[1]) == {"prompt"})
    prompt = packet[1]["prompt"]
    require(isinstance(prompt, str) and len(prompt.encode()) <= max_prompt and current() and not inbox.closed)

    class Result:
        error = None

    def forward(event, _):
        # Raw CLI output is always data, even if it resembles a control frame.
        link.send("output", event=event)

    proc = subprocess.Popen(argv, cwd=cwd, env=env, start_new_session=True,
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    pidfile = Path(base) / "runs" / (req["run_id"] + ".pid")
    result = Result()
    try:
        pidfile.write_text(str(proc.pid))
        if req["agent"] == "codex":
            result = CodexResult(link)
            codex_stdio.run(proc, prompt, inbox, result, None, 120, inbox.pump, [], None,
                            session=req["session"], model=req["model"], effort=req.get("effort"))
            if not result.completed:
                result.error = result.error or "interrupted"
        else:
            claude_stdio.run(proc, prompt, inbox, result, forward, 120, inbox.pump, [], None)
        if proc.returncode or result.error or inbox.pending or not current():
            link.send("error", reason="timeout" if inbox.expired else "interrupted")
            return 1
        if req["agent"] == "codex":
            link.send("codex_done", thread=result.session_id, model=result.model, answer=result.handoff_text)
        link.send("end")
        return 0
    finally:
        if proc.poll() is None:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            proc.wait()
        pidfile.unlink(missing_ok=True)
