"""Executed by the selected Hermes Python. It serves one AgentRoom turn over stdio.

Newer Hermes runs every turn in the profile's shared gateway, which numbers each
approval and confirms exactly the one it settled. `Attached` connects to it and
submits, answers and cancels only this turn. `FilesOnly` does the same for a turn
among several agents, where no person answers. Older Hermes runs inside this process:

Hermes 0.18.2's approval.respond pops the oldest request, even if the request
the user saw already timed out. Bind each decision to the actual waiting entry.
Never fall back to responding by queue position on an incompatible version.
"""
import asyncio
import importlib.util
import json
import os
from pathlib import Path
import re
import signal
import stat
import subprocess
import sys
import tempfile
import unicodedata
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


def isolation(runtime, env):
    """What keeps an unattended turn of this Hermes to one folder, or "" when nothing can.

    "process": it does its own tool work, so a sandbox around the command holds.
    "session": it hands the turn to a gateway outside any such sandbox, but can open a
    session that has only file tools and asks before each change (`FilesOnly`).
    """
    if not runtime:
        return ""
    check = ("import importlib.util as u,sys;"
             "sys.exit(3 if not u.find_spec('hermes_cli') else 4 if not u.find_spec('hermes_cli.gateway_chat')"
             " else 5 if u.find_spec('gateway.session_local_editor') and u.find_spec('terminal_backends') else 3)")
    try:
        code = subprocess.run(command(runtime, check), env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL, timeout=12).returncode
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return {4: "process", 5: "session"}.get(code, "")


def files_only_command(runtime, *, write):
    """The bridge for a turn kept to one folder by its session."""
    source = Path(__file__).read_text(encoding="utf-8")
    return command(runtime, source) + ["--edit-files" if write else "--read-files"]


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

    patience = 1.2  # Seconds a withdrawn turn gets to settle before this process leaves it.
    gap = "和 Hermes 的連線漏了一段內容，已停止本輪。請再試一次。"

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

    async def describe(self):
        described = await self.client.rpc("runtime.describe")
        if os.path.realpath(described["profile_id"]) != os.path.realpath(self.home):
            raise Refused("連到的 Hermes 身分與選擇的不同，已停止。")
        return described

    async def start(self, method, params):
        described = await self.describe()
        if (await self.client.rpc("config.get", key="approvals.mode")).get("value") in (None, "", "off", False):
            raise Refused("這個 Hermes 設定成不詢問就直接執行，AgentRoom 沒辦法先讓你決定。"
                          "請在 Hermes 把 approvals.mode 改成 manual，再試一次。")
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
            raise Refused("這段 Hermes 對話開了自動核准（yolo），AgentRoom 沒辦法先讓你決定。請按「新對話」再試一次。")
        if not info.get("cwd") or os.path.realpath(info["cwd"]) != os.path.realpath(cwd):
            if method == "session.resume":
                raise LookupError  # Another folder's conversation. AgentRoom starts a new one.
            raise Refused("Hermes 沒有使用指定的專案資料夾，已停止。")
        return self.opened(opened)

    def opened(self, reply):
        self.sid = reply["session_id"]
        return {"session_id": self.sid, "stored_session_id": reply["stored_session_id"],
                "info": {"model": reply["info"].get("model")}}

    async def submit(self, params):
        if self.submitted or not self.sid or params["session_id"] != self.sid:
            raise Refused("Hermes 工作階段識別錯誤")
        self.submitted = True
        text = params["text"]
        if not text.startswith("【"):
            # Without a heading, Hermes runs a message that starts with "/" as its own command.
            # Some of those turn approvals off, and none reports back here.
            text = "【使用者現在對你說】\n" + text
        receipt = await self.client.rpc("prompt.submit", session_id=self.sid, input_id=uuid.uuid4().hex, text=text)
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
        prompt = self.open.pop(token, None)
        return {"resolved": int(bool(prompt) and await self.decide(prompt, choice)), "agentroom_id": token}

    async def decide(self, prompt, choice):
        from hermes_cli.gateway_client import GatewayRPCError
        try:
            result = await self.client.rpc("approval.respond", session_id=self.sid, prompt_id=prompt[0],
                                           execution_generation=prompt[1], choice=choice)
        except GatewayRPCError as exc:
            if str(exc) != "stale_generation":
                raise
            return False
        return result.get("status") == "resolved" and result.get("prompt_id") == prompt[0]

    def ask(self, data):
        if any(prompt == data["prompt_id"] for prompt, _ in self.open.values()):
            return
        token = uuid.uuid4().hex
        self.open[token] = (data["prompt_id"], self.generation)
        self.event("approval.request", {"agentroom_id": token, "command": data.get("command"),
                                        "description": data.get("description") or "", "choices": data.get("choices")})

    def receive(self, params):
        if params.get("session_id") != self.sid or self.finished:
            return
        kind, data = params.get("type"), params.get("payload") or {}
        if kind == "session.replay_gap":
            raise Refused(self.gap)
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
                self.ask(data)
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
        elif kind in ("tool.start", "tool.complete"):
            self.tool(data, kind == "tool.start")

    def tool(self, data, started):
        if started:
            self.event("tool.start", {"name": data.get("name") or "tool", "context": data.get("context") or ""})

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


HEADER = re.compile(r"\*\*\* (?:(?:Begin|End) Patch|(?:Add|Update|Delete) File: (.+)"
                    r"|Move File: ((?:(?!->).)+) -> (.+))")

# Hermes acts on these in a prompt before the model sees it, for example by fetching an address.
REFERENCE = re.compile(r"(?<![\w/])@(?=(?:diff|staged)\b|[A-Za-z][\w-]*:)")


def named_files(tool, args):
    """Every file an edit changes, as the agent wrote it. None unless all of the call is understood."""
    known = {"write_file": {"path", "content"},
             "patch": {"path", "old_string", "new_string", "replace_all", "mode", "patch"}}.get(tool)
    if not known or not isinstance(args, dict) or set(args) - known:
        return None
    patch = args.get("patch")
    if not patch:
        return [args.get("path")]
    if not isinstance(patch, str) or args.get("path") or args.get("old_string"):
        return None
    names = []
    for line in patch.split("\n"):
        # Hermes reads looser headers than this, and its own summary can miss one. Accept only the exact form.
        if line.startswith("*"):
            header = HEADER.fullmatch(line)
            if not header:
                return None
            names += filter(None, header.groups())
    return names


def unsuited(home, provider, write):
    """Why this profile's settings rule out a files-only turn, or None."""
    from hermes_cli.auth import get_active_provider
    from hermes_cli.config import load_config
    from hermes_cli.runtime_provider_backends import _is_external_process_provider
    from terminal_backends.terminal_scope import build_profile_terminal_scope

    if (build_profile_terminal_scope(home).get("TERMINAL_ENV") or "local").strip().lower() != "local":
        return ELSEWHERE
    config = load_config()
    if "file" in (config.get("mcp_servers") or {}):  # Its tools join Hermes' own, even while it is offline now.
        return EXTRA_TOOLS.format("file")
    try:
        if write and int((config.get("approvals") or {}).get("timeout", 300)) <= 0:
            return NO_WAIT  # Every edit would be denied before it could be allowed, without a word.
    except (TypeError, ValueError):
        pass  # Hermes then waits its usual time.
    model = config.get("model")
    main = provider or (model.get("provider") if isinstance(model, dict) else None) or "auto"
    providers = {get_active_provider() if main == "auto" else main}
    # A fallback or helper model counts as well. Delegation needs a tool that this session lacks.
    todo = [value for key, value in config.items() if key != "delegation"]
    while todo:
        value = todo.pop()
        if isinstance(value, dict):
            if isinstance(value.get("provider"), str):
                providers.add(value["provider"])
            todo += value.values()
        elif isinstance(value, list):
            todo += value
        elif isinstance(value, str) and value.strip().lower() == "codex_app_server":
            return OWN_TOOLS.format("Codex")
    for name in filter(None, providers):
        if _is_external_process_provider(name):
            return OWN_TOOLS.format(name)
    return None


class FilesOnly(Attached):
    """A turn among several agents, where nobody answers each step.

    Its session has only Hermes' file tools, and they ask before every change. The answer
    is yes for files inside the assigned checkout, and no for anything else.
    """

    patience = 9  # The checkout may be reviewed as soon as this process has gone.
    tools = {"read_file", "search_files", "write_file", "patch"}
    gap = "和 Hermes 的連線漏了一段內容，已停止本輪。可能是一次改的內容太大（超過大約 2 MB），請把工作拆小一點再試。"
    lookup = {"tool_search", "tool_describe", "tool_call"}  # These reach only the session's own tools.

    def __init__(self, client, emit, home, write):
        super().__init__(client, emit, home)
        self.write, self.root = write, None
        self.asked, self.seen, self.repeat, self.editing = asyncio.Queue(), set(), [], set()
        # Hermes runs helpers in the session's folder while reading, and a checkout's own build tools
        # after a change. From an empty folder neither can start code that comes with the project.
        self.empty = tempfile.TemporaryDirectory(prefix="agentroom-")

    async def start(self, method, params):
        described = await self.describe()
        contract = described["session_create"]
        chosen = {k: params[k] for k in ("model", "provider") if params.get(k)}
        if (method != "session.create" or "acp" not in contract["sources"]
                or not {"cwd", "toolsets", *chosen} <= set(contract["parameters"])
                or "acp-editor-policy-v1" not in described.get("capabilities", ())):
            raise Refused(OUTDATED)
        try:
            problem = await asyncio.to_thread(unsuited, self.home, params.get("provider"), self.write)
        except ImportError as exc:
            raise Refused(OUTDATED) from exc
        except Exception as exc:
            raise Refused(UNCLEAR.format(type(exc).__name__)) from exc
        if problem:
            raise Refused(problem)
        cwd = os.path.realpath(self.empty.name)
        try:
            reply = await self.client.rpc(method, request_id=uuid.uuid4().hex, source="acp", toolsets=["file"],
                                          cwd=cwd, hidden=True, **chosen)
        except Exception as exc:
            if (getattr(exc, "data", None) or {}).get("field") == "toolsets":
                raise Refused(NO_FILE_TOOLS) from exc
            raise
        info = reply["info"]
        tools = {name for names in (info.get("tools") or {}).values() for name in names}
        extra = {*tools, *(info.get("enabled_toolsets") or [])} - self.tools - {"file"}
        if extra:
            raise Refused(EXTRA_TOOLS.format(await self.listed(reply["session_id"], extra)))
        if not {"read_file", "write_file"} <= tools:
            raise Refused(NO_FILE_TOOLS)
        if (info.get("source") != "acp" or info.get("enabled_toolsets") != ["file"]
                or info.get("edit_approval_policy") != "ask" or info.get("yolo") is not False
                or not info.get("cwd") or os.path.realpath(info["cwd"]) != cwd):
            raise Refused(OUTDATED)
        self.root = Path(os.path.realpath(params["cwd"]))
        return self.opened(reply)

    async def listed(self, sid, extra):
        """Names a person can look for in Hermes. A long tool list is first given only as a way to search it."""
        try:
            shown = await self.client.rpc("tools.show", session_id=sid)
            extra = extra | {tool["name"] for section in shown["sections"] for tool in section["tools"]} - self.tools
        except Exception:
            pass
        names = sorted(extra - self.lookup or extra)
        return "、".join(names[:3]) + (f" 等 {len(names)} 個" if len(names) > 3 else "")

    async def submit(self, params):
        note = ("【本輪的工作方式】" + ("你可以讀檔、搜尋和改檔" if self.write else "你可以讀檔和搜尋，不能改檔")
                + f"，不能執行指令。專案在 {self.root}，下文說的工作目錄就是這裡。檔案和搜尋的路徑都寫成以它開頭的完整路徑"
                + ("；改其他位置的檔案，或經過符號連結去改，都會被拒絕。沒跑過的測試要直接說明。" if self.write else "。"))
        rules = next((name for name in ("AGENTS.md", "CLAUDE.md") if (self.root / name).is_file()), None)
        if rules:
            note += f"先讀 {self.root / rules}，那是這個專案的規則。"
        # The note also keeps a message that starts with "/" from being run as a Hermes command.
        return await super().submit(dict(params, text=note + "\n\n" + REFERENCE.sub("＠", params["text"])))

    def tool(self, data, started):
        super().tool(data, started)
        if data.get("name") not in self.tools | self.lookup:
            raise Refused(EXTRA_TOOLS.format(data.get("name")))
        if data["name"] in ("write_file", "patch"):
            (self.editing.add if started else self.editing.discard)(data.get("tool_id"))

    def ask(self, data):
        if data["prompt_id"] not in self.seen:
            self.seen.add(data["prompt_id"])
            self.asked.put_nowait((data["prompt_id"], self.generation, data))

    async def answer(self):
        while True:
            prompt, generation, data = await self.asked.get()
            allowed = self.permits(data)
            if not allowed:
                edit = data.get("edit") or {}
                names = named_files(edit.get("tool_name"), edit.get("arguments")) or [data.get("command")]
                self.event("agentroom.blocked", {"text": ("只能改專案裡的檔案" if self.write else "這一輪只看不改")
                                                 + "：" + "、".join(map(str, names))})
            if not await self.decide((prompt, generation), "once" if allowed else "deny"):
                raise Refused(OVERRULED)

    def permits(self, data):
        if not self.write:
            return False
        edit = data.get("edit")
        if edit is None:
            # Hermes asks once more, by name only, about an allowed change to files like AGENTS.md.
            asked = re.fullmatch("<write to (.+)>", data.get("command") or "")
            known = next((files for files in self.repeat if asked and files.issuperset(asked[1].split(", "))), None)
            if known:
                self.repeat.remove(known)
            return bool(known)
        if not isinstance(edit, dict):
            return False
        files = [self.inside(name) for name in named_files(edit.get("tool_name"), edit.get("arguments")) or [None]]
        if not all(files) or set(files) != set(edit.get("paths") or [edit.get("path")]):
            return False
        self.repeat.append({*files, *map(os.path.basename, files)})
        return True

    def inside(self, name):
        """The regular file, existing or new, that this full path names below `root`, or None."""
        if (not isinstance(name, str) or not os.path.isabs(name) or name != name.strip() or ".." in Path(name).parts
                or any(unicodedata.category(c) in ("Cc", "Cf", "Cs", "Zl", "Zp") for c in name)):
            return None
        file = Path(name)
        # No links, even to a place inside. Hermes looks the name up again after the answer, partly from
        # its own rewritten text, and an odd link leads it somewhere else by then.
        if not file.is_relative_to(self.root) or os.path.realpath(file) != str(file):
            return None
        # AgentRoom runs Git here afterwards, so the agent must not choose Git's settings.
        if ".git" in (part.casefold() for part in file.relative_to(self.root).parts):
            return None
        try:
            return str(file) if stat.S_ISREG(os.lstat(file).st_mode) else None
        except FileNotFoundError:
            return str(file)
        except OSError:
            return None

    async def stop(self):
        self.write = False
        # Hermes gives up on a slow edit after a few seconds, and it can still reach the disk
        # when the withdrawn turn has already settled. So let edits that were allowed finish first.
        for _ in range(120):
            if not self.editing:
                break
            await asyncio.sleep(.05)
        await asyncio.wait_for(super().stop(), 2.5)


SILENT = "Hermes 現在沒有回應（{}）。請重新啟動 Hermes，再試一次。"
OUTDATED = "這個版本的 Hermes 還不能和其他夥伴一起工作。請更新 Hermes，或單獨和它對話。"
ELSEWHERE = "這個 Hermes 設定成在別的環境裡讀寫檔案，看不到這台電腦上的專案，不能和其他夥伴一起工作。請單獨和它對話。"
OWN_TOOLS = ("這個 Hermes 設定的模型裡，有一個交給別的程式執行（{}），AgentRoom 無法確保它只改自己的副本。"
             "請在 Hermes 換掉那個模型，或單獨和它對話。")
EXTRA_TOOLS = ("這個 Hermes 多裝了會自己動作的工具（{}），AgentRoom 無法確保它只改自己的副本。"
               "請在 Hermes 關掉那個工具，或單獨和它對話。")
UNCLEAR = ("AgentRoom 看不懂這個 Hermes 的設定（{}），無法確保它只改自己的副本，所以沒有讓它參加。"
           "請單獨和它對話，或更新 AgentRoom 再試。")
NO_WAIT = "這個 Hermes 設定成不等回答就拒絕（approvals.timeout 是 0），沒辦法改檔。請在 Hermes 把它改成 300，再試一次。"
OVERRULED = ("這個 Hermes 沒有等 AgentRoom 回答，就自己決定了能不能改檔，所以這一輪已停止。"
             "請檢查 Hermes 的 approvals.timeout 設定，並確認沒有別的程式在操作這段對話。")
NO_FILE_TOOLS = "這個 Hermes 關掉了讀寫檔案的工具，不能和其他夥伴一起工作。請在 Hermes 打開檔案工具（file），或單獨和它對話。"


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
        raise Refused(SILENT.format(found.reason_code or found.state))


async def attach(output, write=None):
    """Serve one turn. `write` is None when a person answers, else whether an unattended turn may edit."""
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
        async with asyncio.timeout(90) as limit, connect_gateway() as client:
            limit.reschedule(None)
            turn = Attached(client, emit, home) if write is None else FilesOnly(client, emit, home, write)
            work = [turn.read(first, reader), turn.watch(), stopping.wait()]
            if write is not None:
                work.append(turn.answer())
            tasks = [asyncio.create_task(job) for job in work]
            try:
                done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            finally:
                try:
                    if turn.submitted and not turn.admission and tasks[0] not in done:
                        await asyncio.wait(tasks[:1], timeout=.5)  # The receipt names what to cancel.
                    await asyncio.wait_for(turn.stop(), turn.patience)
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
            if not turn and not isinstance(exc, Refused):
                message = SILENT.format(message.split("\n")[0][:160])
            emit({"jsonrpc": "2.0", "id": 1, "error": {"code": 5000, "message": message}})
        return 1
    return 0


if __name__ == "__main__":
    os.environ.pop("HERMES_YOLO_MODE", None)
    write = {"--read-files": False, "--edit-files": True}.get(sys.argv[-1])
    if write is not None:
        os.environ.pop("HERMES_TUI_GATEWAY_URL", None)  # That gateway could be on another computer.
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
        sys.exit(asyncio.run(attach(stdout.buffer, write)))
    if write is not None:
        sys.exit("This Hermes has no sessions limited to file tools")
    from tui_gateway import entry
    from tools import approval
    ready = install(entry.server, approval)
    if checked and not ready:
        sys.exit("Incompatible Hermes approval gateway")
    if probing:
        print("agentroom-approvals-v1", file=sys.__stdout__)
        sys.exit(0)
    entry.main()
