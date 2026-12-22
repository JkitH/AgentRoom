"""Executed by the selected Hermes Python. It serves one AgentRoom turn over stdio.

Newer Hermes runs every turn in the profile's shared gateway, which numbers each
approval and confirms exactly the one it settled. `Attached` connects to it and
submits, answers and cancels only this turn. Older Hermes runs inside this process:

Hermes 0.18.2's approval.respond pops the oldest request, even if the request
the user saw already timed out. Bind each decision to the actual waiting entry.
Never fall back to responding by queue position on an incompatible version.
"""
import asyncio
import importlib.util
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import uuid

RUN_GATEWAY = "runpy.run_module('tui_gateway.entry', run_name='__main__', alter_sys=True)"


def native_pythons(binary):
    executable = Path(binary).resolve()
    return [executable.with_name("python"), executable.parent.parent / ".venv/bin/python",
            executable.parent.parent / "venv/bin/python"]


def interpreter(binary, env):
    """Hermes' own Python as (path, code that must run first), or None."""
    for python in native_pythons(binary):
        if python.is_file() and os.access(python, os.X_OK):
            return str(python), ""
    # Newer installations have no venv next to the command. Ask the launcher.
    try:
        result = subprocess.run([str(binary), "--print-runtime-command", "--module", "tui_gateway.entry"],
                                env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, timeout=12)
        argv = json.loads(result.stdout) if result.returncode == 0 else None
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None
    if (not isinstance(argv, list) or len(argv) != 4 or not all(isinstance(v, str) for v in argv)
            or argv[1:3] != ["-I", "-c"] or not os.path.isabs(argv[0]) or not os.access(argv[0], os.X_OK)
            or not argv[3].endswith("; " + RUN_GATEWAY)):
        return None
    return argv[0], argv[3][:-len(RUN_GATEWAY)]


def command(runtime, source):
    python, boot = runtime
    return [python, "-I", "-B", "-c", boot + "exec(" + repr(source) + ")" if boot else source]


def runs_in_process(runtime, env):
    """Whether Hermes does its own tool work, so confining its process confines the turn.

    Newer Hermes hands the turn to a gateway outside any sandbox around the command.
    Anything that cannot be checked counts as unconfined.
    """
    if not runtime:
        return False
    check = ("import importlib.util as u,sys;"
             "sys.exit(0 if u.find_spec('hermes_cli') and not u.find_spec('hermes_cli.gateway_chat') else 3)")
    try:
        return subprocess.run(command(runtime, check), env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL, timeout=12).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def install(server, approval):
    original = getattr(approval, "_await_gateway_decision", None)
    if not (callable(original) and hasattr(approval, "_gateway_queues")
            and hasattr(approval, "_lock") and hasattr(server, "_sessions")
            and all(callable(getattr(server, name, None)) for name in ("method", "_emit", "_ok"))):
        return  # Plain chat still works. Untagged requests fail closed in the driver.

    pending = {}

    def wait(session_key, notify_cb, approval_data, **kwargs):
        token = uuid.uuid4().hex
        sid = None

        def notify(data):
            nonlocal sid
            # One session per gateway. Preserve the native notification path,
            # including redaction and the gateway's choice restrictions.
            matches = [key for key, session in list(server._sessions.items())
                       if session.get("session_key") == session_key]
            if len(matches) != 1 or data is not approval_data:
                raise ValueError("Unknown Hermes approval session")
            sid = matches[0]
            with approval._lock:
                pending[token] = (sid, session_key, data)
            notify_cb(dict(data, agentroom_id=token))

        try:
            return original(session_key, notify, approval_data, **kwargs)
        finally:
            with approval._lock:
                expired = pending.pop(token, None)
            if expired:
                server._emit("agentroom.approval.expired", sid, {"agentroom_id": token})

    @server.method("agentroom.approval.respond")
    def respond(rid, params):
        token, choice = params.get("agentroom_id"), params.get("choice")
        resolved = 0
        with approval._lock:
            bound = pending.get(token)
            if bound and bound[0] == params.get("session_id") and choice in ("once", "deny"):
                sid, key, data = bound
                queue = approval._gateway_queues.get(key, [])
                # Same lock and wakeup as resolve_gateway_approval, but remove
                # only the matching object, including when commands are identical.
                for index, entry in enumerate(queue):
                    if entry.data is data and not entry.event.is_set() and entry.result is None:
                        queue.pop(index)
                        if not queue:
                            approval._gateway_queues.pop(key, None)
                        del pending[token]
                        entry.result = choice
                        entry.event.set()
                        resolved = 1
                        break
        return server._ok(rid, {"resolved": resolved, "agentroom_id": token})

    approval._await_gateway_decision = wait
    return True


class Refused(Exception):
    """A reason to stop that is safe to show to the user."""


class Attached:
    """One turn in the running gateway, spoken to AgentRoom as the older stdio protocol."""

    def __init__(self, client, emit, home):
        self.client, self.emit, self.home = client, emit, home
        self.sid = self.admission = self.generation = None
        self.submitted = self.finished = False
        self.settled = asyncio.Event()
        self.held = []
        self.open = {}  # AgentRoom token -> (Hermes prompt id, generation)

    def event(self, kind, payload):
        self.emit({"jsonrpc": "2.0", "method": "event",
                   "params": {"type": kind, "session_id": self.sid, "payload": payload}})

    async def start(self, method, params):
        described = await self.client.rpc("runtime.describe")
        if os.path.realpath(described["profile_id"]) != os.path.realpath(self.home):
            raise Refused("連到的 Hermes 身分與選擇的不同，已停止。")
        if (await self.client.rpc("config.get", key="approvals.mode")).get("value") in (None, "", "off", False):
            raise Refused("這個 Hermes 身分設定為不詢問就執行（approvals.mode: off），無法逐項核准。")
        cwd = params["cwd"]
        if method == "session.resume":
            for _ in range(16):  # A turn stopped a moment ago may still be settling.
                opened = await self.client.rpc(method, session_id=params["session_id"], omit_messages=True)
                if any(row.get("status") == "unknown" for row in opened.get("pending") or []):
                    raise LookupError  # A gateway restart cut its turn. Hermes holds it until someone drops that.
                busy = opened.get("running") or opened.get("pending") or opened.get("prompts")
                if not busy:
                    break
                await asyncio.sleep(.5)
            if busy:
                raise Refused("這段 Hermes 對話正在別處執行，請等它結束再試。")
        else:
            contract = described["session_create"]
            chosen = {k: params[k] for k in ("model", "provider") if params.get(k)}
            if "tool" not in contract["sources"] or not {"cwd", *chosen} <= set(contract["parameters"]):
                raise Refused("這個 Hermes 版本無法指定專案資料夾，請更新 Hermes。")
            opened = await self.client.rpc(method, request_id=uuid.uuid4().hex, source="tool", cwd=cwd, **chosen)
        info = opened["info"]
        if info.get("yolo") is not False:
            raise Refused("這段 Hermes 對話已開啟自動核准（yolo），無法逐項核准。")
        if not info.get("cwd") or os.path.realpath(info["cwd"]) != os.path.realpath(cwd):
            if method == "session.resume":
                raise LookupError  # Another folder's conversation. AgentRoom starts a new one.
            raise Refused("Hermes 沒有使用指定的專案資料夾，已停止。")
        self.sid = opened["session_id"]
        return {"session_id": self.sid, "stored_session_id": opened["stored_session_id"],
                "info": {"model": info.get("model")}}

    async def submit(self, params):
        if self.submitted or not self.sid or params["session_id"] != self.sid:
            raise Refused("Hermes 工作階段識別錯誤")
        self.submitted = True
        receipt = await self.client.rpc("prompt.submit", session_id=self.sid, input_id=uuid.uuid4().hex,
                                        text=params["text"])
        self.admission = receipt["admission_id"]
        # The owner can publish before the receipt arrives.
        held, self.held = self.held, []
        for params in held:
            self.receive(params)
        return {}

    async def respond(self, params):
        token, choice = params["agentroom_id"], params["choice"]
        if params["session_id"] != self.sid or choice not in ("once", "deny"):
            raise Refused("Hermes 核准回覆格式錯誤")
        resolved = 0
        prompt = self.open.pop(token, None)
        if prompt:
            from hermes_cli.gateway_client import GatewayRPCError
            try:
                result = await self.client.rpc("approval.respond", session_id=self.sid, prompt_id=prompt[0],
                                               execution_generation=prompt[1], choice=choice)
                resolved = int(result.get("status") == "resolved" and result.get("prompt_id") == prompt[0])
            except GatewayRPCError as exc:
                if str(exc) != "stale_generation":
                    raise
        return {"resolved": resolved, "agentroom_id": token}

    def receive(self, params):
        if params.get("session_id") != self.sid or self.finished:
            return
        kind, data = params.get("type"), params.get("payload") or {}
        if kind == "session.replay_gap":
            raise Refused("Hermes 的事件不完整，已停止本輪。")
        if not self.admission:
            if self.submitted:
                self.held.append(params)
            return
        if kind in ("approval.request", "clarify.request", "approval.settled"):
            # Prompts name the execution instead of the admission. Never show another client's.
            if self.generation is None or data.get("execution_generation") != self.generation:
                return
            if kind == "clarify.request":
                self.event(kind, {})
            elif kind == "approval.request":
                if any(prompt == data["prompt_id"] for prompt, _ in self.open.values()):
                    return
                token = uuid.uuid4().hex
                self.open[token] = (data["prompt_id"], self.generation)
                self.event(kind, {"agentroom_id": token, "command": data.get("command"),
                                  "description": data.get("description") or "", "choices": data.get("choices")})
            else:
                for token in [t for t, (prompt, _) in self.open.items() if prompt == data.get("prompt_id")]:
                    del self.open[token]
                    self.event("agentroom.approval.expired", {"agentroom_id": token})
            return
        if (params.get("admission_id") or data.get("admission_id")) != self.admission:
            return
        if self.generation is None:
            self.generation = params.get("execution_generation")
        if kind == "message.complete":
            self.finished = True
            self.settled.set()
            good = data.get("outcome") == "completed"
            self.event(kind, {"status": "complete" if good else "error",
                              "text": data.get("text") or ("" if good else "Hermes 執行中斷")})
        elif kind == "message.delta":
            self.event(kind, {"text": data.get("text") or ""})
        elif kind == "tool.start":
            self.event(kind, {"name": data.get("name") or "tool", "context": data.get("context") or ""})

    async def stop(self):
        """Closing the connection leaves the turn running, so withdraw exactly this admission."""
        if self.admission and not self.finished:
            await self.client.rpc("prompt.cancel", session_id=self.sid, admission_id=self.admission)
            await self.settled.wait()

    async def handle(self, frame):
        rid, method, params = frame["id"], frame["method"], frame["params"]
        try:
            if method in ("session.create", "session.resume"):
                result = await self.start(method, params)
            elif method == "prompt.submit":
                result = await self.submit(params)
            elif method == "agentroom.approval.respond":
                result = await self.respond(params)
            else:
                raise Refused("不支援的 Hermes 操作")
        except (Exception, asyncio.CancelledError) as exc:
            if isinstance(exc, asyncio.CancelledError):
                raise
            missing = method == "session.resume" and (isinstance(exc, LookupError) or str(exc) == "not_found")
            self.emit({"jsonrpc": "2.0", "id": rid, "error":
                       {"code": 4007, "message": "session not found"} if missing else
                       {"code": 5000, "message": str(exc)[:500] or type(exc).__name__}})
            raise
        self.emit({"jsonrpc": "2.0", "id": rid, "result": result})

    async def watch(self):
        while True:
            frame = await self.client.events.get()
            if isinstance(frame, Exception):
                raise frame
            if frame.get("method") == "event":
                self.receive(frame.get("params") or {})

    async def read(self, line, reader):
        while line:
            # In order: a session opens before its prompt, a prompt before its approvals.
            await self.handle(json.loads(line))
            line = await reader.readline()


def attached_home(profile=""):
    """The gateway serves whichever profile's home its client names."""
    from hermes_constants import get_default_hermes_root, get_hermes_home
    if profile:
        root = get_default_hermes_root()
        home = root if profile == "default" else root / "profiles" / profile
        if not home.is_dir():
            raise Refused("找不到 Hermes 身分：" + profile)
        os.environ["HERMES_HOME"] = str(home)
    return get_hermes_home()


def gateway_ready(home):
    """Hermes may start a missing gateway, but AgentRoom must not replace one that is running."""
    from hermes_cli.gateway_runtime import attachable, discover_gateway_endpoint
    found = discover_gateway_endpoint(home)
    if not (attachable(found) or found.state in ("absent", "starting")):
        raise Refused("Hermes gateway 目前無法連線（" + (found.reason_code or found.state) + "），請在 Hermes 檢查。")


async def attach(output):
    from hermes_cli.gateway_client import connect_gateway

    def emit(message):
        output.write((json.dumps(message, ensure_ascii=False) + "\n").encode())
        output.flush()

    loop = asyncio.get_running_loop()
    reader = asyncio.StreamReader(limit=64 * 1024 * 1024)
    await loop.connect_read_pipe(lambda: asyncio.StreamReaderProtocol(reader), sys.stdin)
    stopping = asyncio.Event()
    for number in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        loop.add_signal_handler(number, stopping.set)
    turn = None
    try:
        first = await reader.readline()
        if not first:
            return 0
        home = attached_home(json.loads(first)["params"].get("profile"))
        await asyncio.to_thread(gateway_ready, home)
        async with connect_gateway() as client:
            turn = Attached(client, emit, home)
            tasks = [asyncio.create_task(work) for work in (turn.read(first, reader), turn.watch(), stopping.wait())]
            try:
                done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            finally:
                try:
                    if turn.submitted and not turn.admission and tasks[0] not in done:
                        await asyncio.wait(tasks[:1], timeout=.5)  # The receipt names what to cancel.
                    await asyncio.wait_for(turn.stop(), 1.2)
                except asyncio.TimeoutError:
                    pass
                finally:
                    for task in tasks:
                        task.cancel()
                    await asyncio.gather(*tasks, return_exceptions=True)
            for task in done:
                task.result()
    except Exception as exc:
        message = str(exc)[:500] or type(exc).__name__
        if turn and turn.sid:
            turn.event("error", {"message": message})
        else:
            emit({"jsonrpc": "2.0", "id": 1, "error": {"code": 5000, "message": message}})
        return 1
    return 0


if __name__ == "__main__":
    os.environ.pop("HERMES_YOLO_MODE", None)
    checked = sys.argv[1:] in (["--probe"], ["--require-approval"])
    probing = checked and sys.argv.pop() == "--probe"
    if importlib.util.find_spec("hermes_cli") and importlib.util.find_spec("hermes_cli.gateway_chat"):
        stdout, sys.stdout = sys.stdout, sys.stderr  # Only protocol frames belong on stdout.
        if probing:
            from hermes_cli.gateway_client import GatewayRPCError, connect_gateway  # noqa: F401
            try:
                gateway_ready(attached_home())
            except Refused as exc:
                sys.exit(str(exc))
            print("agentroom-approvals-v1", file=stdout)
            sys.exit(0)
        sys.exit(asyncio.run(attach(stdout.buffer)))
    from tui_gateway import entry
    from tools import approval
    ready = install(entry.server, approval)
    if checked and not ready:
        sys.exit("Incompatible Hermes approval gateway")
    if probing:
        print("agentroom-approvals-v1", file=sys.__stdout__)
        sys.exit(0)
    entry.main()
