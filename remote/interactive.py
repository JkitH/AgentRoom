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
try:
    import hermes_approval_scope
    import hermes_gateway
    import hermes_stdio
except (ImportError, SyntaxError):
    hermes_stdio = None
try:
    import antigravity_acp
except (ImportError, SyntaxError):
    antigravity_acp = None  # older v2 installations can still serve Claude and Codex
from project_folders import project_dir
from ssh_protocol import DECISION_SECONDS, Link, VERSION, require


def capability(base):
    stamp = (Path(base) / "approval-id").read_text().strip()
    require(re.fullmatch("[0-9a-f]{32}", stamp))
    return {"version": VERSION, "binding": stamp, "account": pwd.getpwuid(os.geteuid()).pw_name}


def hermes_command(binary, env, *, probe):
    """Only use the host installation's interpreter and the gate's own adapter."""
    if not hermes_stdio or not os.access(binary, os.X_OK):
        return None
    runtime = hermes_approval_scope.interpreter(binary, env)
    if not runtime:
        return None
    argv = hermes_approval_scope.command(runtime, Path(hermes_approval_scope.__file__).read_text(encoding="utf-8"))
    if not probe:
        return argv + ["--require-approval"]
    try:
        result = subprocess.run(argv + ["--probe"], env=env, cwd=env["HOME"], stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=12)
        if result.returncode == 0 and result.stdout.strip() == b"agentroom-approvals-v1":
            return argv + ["--require-approval"]
    except (OSError, subprocess.TimeoutExpired):
        pass
    return None


def hermes_isolation(binary, env):
    return hermes_approval_scope.isolation(hermes_approval_scope.interpreter(binary, env), env) if hermes_stdio else ""


def hermes_files_only(binary, env, request, *, write):
    """One unattended turn in a session that has only file tools. Its input is the prompt."""
    argv = hermes_approval_scope.files_only_command(hermes_approval_scope.interpreter(binary, env), write=write)
    return hermes_gateway.command(dict(request, argv=argv, files_only=True))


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

    def offer(self, op, permitted, **fields):
        require(self.current() and len(self.pending) < 64)
        key = uuid.uuid4().hex
        future = Future()
        allowed = set(permitted or ("deny", "allow_once")) - {"allow_run"}
        self.pending[key] = Pending(future, time.monotonic() + DECISION_SECONDS, op, allowed)
        self.link.send("request", key=key, **fields)
        return key, future

    def request(self, name, op, args, description, *, decisions=None, scope=None, native=None,
                require_confirmation=False):
        options = {}
        if native:
            options.update(decisions=decisions, scope=scope, native=native, revised=require_confirmation)
        return self.offer(op, decisions, name=name, operation=op, args=args, description=description, **options)

    def acp_request(self, tool, native, allow_once):
        # Only forward preview fields. Provider option IDs stay with the ACP process.
        preview = {k: tool[k] for k in antigravity_acp.TOOL_FIELDS if k in tool}
        op, fields, choices = antigravity_acp.approval(preview, allow_once)
        cwd = self.context["cwd"]
        path = fields.get("file_path", cwd)
        in_project = (op in ("bash", "write", "edit") and fields.get("cwd", cwd) == cwd
                      and os.path.isabs(path) and os.path.commonpath([cwd, os.path.realpath(path)]) == cwd)
        return self.offer(op, choices, tool=preview, native=native, allow_once=allow_once, in_project=in_project)

    def hermes_request(self, data, choices):
        # Only forward the redacted gateway preview. Hermes token and session stay here.
        preview = {k: data[k] for k in ("command", "description", "choices", "smart_denied") if k in data}
        if data.get("pattern_key") == "mcp_elicitation":
            preview["pattern_key"] = "mcp_elicitation"
        return self.offer("hermes", choices, permission=preview)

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


class RpcResult:
    """Only send display events and the validated final response, never raw RPC frames."""
    completed = activity = need_sep = False
    error = session_id = model = None
    text = handoff_text = ""

    def __init__(self, link, protocol):
        self.link, self.protocol = link, protocol

    def text_delta(self, delta):
        if delta:
            self.link.send(self.protocol + "_text", delta=delta, separate=self.need_sep)
            self.text = delta  # Channel only checks whether text was already emitted.
            self.need_sep = False

    def tool(self, name, detail="", error=False):
        self.link.send(self.protocol + "_tool", name=name, error=error)
        self.need_sep = True


def run(req, argv, env, cwd, base, max_prompt, *, profile_current=None, log=lambda _: None):
    """Bind the SDK subprocess to this one SSH connection and directory inode."""
    channel = req.get("channel")
    require(isinstance(channel, str) and re.fullmatch("[0-9a-f]{32}", channel))
    info = capability(base)
    require(req.get("capability") == info and req.get("cwd") == cwd)
    folder = os.stat(cwd)

    def current():
        valid_folder = os.path.realpath(cwd) == cwd if req.get("scratch_id") else project_dir(cwd) == cwd
        return (capability(base) == info and valid_folder and (not profile_current or profile_current())
                and os.path.samestat(folder, os.stat(cwd)))

    link = Link(0, 1, req["run_id"], channel)
    inbox = RemoteInbox(link, current, cwd)

    def terminate(*_):
        inbox.closed = True

    for sig in (signal.SIGHUP, signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, terminate)
    identity = {"profile": req["profile"]} if req["agent"] == "hermes" else {}
    link.send("hello", agent=req["agent"], capability=info, cwd=cwd, **identity)
    packet = None
    while not packet and not inbox.closed:
        link.heartbeat()
        packet = link.poll(0.2)
    require(packet and packet[0] == "start" and set(packet[1]) == {"prompt"})
    prompt = packet[1]["prompt"]
    require(isinstance(prompt, str) and len(prompt.encode()) <= max_prompt and current() and not inbox.closed)

    class Result:
        error = None
        session_missing = False

    def forward(event, _):
        # Raw CLI output is always data, even if it resembles a control frame.
        link.send("output", event=event)

    proc = subprocess.Popen(argv, cwd=cwd, env=env, start_new_session=True,
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    pidfile = Path(base) / "runs" / (req["run_id"] + ".pid")
    result = Result()
    name = req["agent"] + " run=" + req["run_id"]
    log("start " + name)
    try:
        pidfile.write_text(str(proc.pid))
        if req["agent"] in ("codex", "gemini"):
            acp = req["agent"] == "gemini"
            result = RpcResult(link, "acp" if acp else "codex")
            driver = antigravity_acp.run if acp else codex_stdio.run
            options = {"ask": RemoteInbox.acp_request} if acp else {}
            driver(proc, prompt, inbox, result, None, 120, inbox.pump, [], None,
                   session=req["session"], model=req["model"], effort=req.get("effort"), **options)
            if acp and req["session"] and result.error == "Antigravity session not found" and current():
                link.send("error", reason="acp_session_missing")
                return 1
            if not result.completed:
                result.error = result.error or "interrupted"
        elif req["agent"] == "hermes":
            gateway = dict(cwd=cwd, session=req["session"], profile=req["profile"], prompt=prompt)
            hermes_stdio.run(proc, prompt, inbox, result, forward, 120, inbox.pump, [], None,
                             request=gateway, forward_approval=inbox.hermes_request)
            if result.session_missing and current():
                link.send("error", reason="hermes_session_missing")
                return 1
        else:
            claude_stdio.run(proc, prompt, inbox, result, forward, 120, inbox.pump, [], None)
        if proc.returncode or result.error or inbox.pending or not current():
            if inbox.expired:
                link.send("error", reason="timeout")
                return 1
            why = "".join(c if c.isprintable() else " " for c in str(result.error or ""))[:300]
            log(f"failed {name} exit={proc.returncode} current={current()}")  # The chat gets the reason.
            link.send("error", reason="interrupted", detail="" if why == "interrupted" else why)
            return 1
        if isinstance(result, RpcResult):
            link.send(result.protocol + "_done", thread=result.session_id, model=result.model, answer=result.handoff_text)
        link.send("end")
        log("done " + name)
        return 0
    finally:
        if proc.poll() is None:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            proc.wait()
        pidfile.unlink(missing_ok=True)
