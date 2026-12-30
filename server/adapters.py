"""How AgentRoom talks to each agent's command-line tool.

Each adapter turns (prompt, previous session id) into a command line, and turns the
tool's JSON event stream back into three things the room cares about:
streamed text, tool activity, and the final answer plus the session id to resume.
"""
from __future__ import annotations

import antigravity_acp
import antigravity_cli
import claude_cli
import claude_stdio
import codex_cli
import codex_stdio
import handoff
import hermes_stdio
import quota
from checked import Checked
from review_evidence import passed_count, test_runner

import base64
import json
import os
import re
import time

from agent_capabilities import AGENTS, ORDER

# How hard Claude and Antigravity think (low|medium|high|xhigh|max). The CLIs' headless default is lighter
# than their own apps, which made AgentRoom answers quick but shallow. Override per agent: config "effort".
DEFAULT_EFFORT = "high"
EFFORTS = ("low", "medium", "high", "xhigh", "max")
# How AgentRoom wants every agent to work. Claude gets it as part of its system prompt on every turn
# (--append-system-prompt); Antigravity and Hermes have no such switch, so the room's prompt carries it
# in full on a fresh session and as TURN_REMINDER on every later turn.
# Keep WORK_STANDARD identical to the one in remote/host_gate.py.
WORK_STANDARD = ("你在 AgentRoom 裡替使用者做正式工作，不是快問快答。用你在自己 App 裡的標準做事："
                 "先看懂相關檔案與脈絡再動手；需要時用你的 skills、子代理、搜尋與工具；"
                 "改完要實際執行、測試或截圖驗證，確認做完才回報；做不到或沒驗證的部分直接說明。"
                 "不要因為在背景（非互動）模式就縮短思考或省略步驟。")
TURN_REMINDER = "（提醒：照你在自己 App 裡的標準完整做完——看懂、動手、驗證後再回報，不要因為在背景模式就縮短。）"
# Model choices shown in the app ("" = the CLI's own default). Antigravity's list comes from `agy models`.
CLAUDE_MODELS = [["", "預設"], ["opus", "Opus"], ["sonnet", "Sonnet"], ["haiku", "Haiku"]]


def summarize_input(inp) -> str:
    if isinstance(inp, dict):
        low = {str(k).lower(): v for k, v in inp.items()}
        for k in ("command", "commandline", "file_path", "path", "absolutepath", "targetfile", "pattern",
                  "url", "query", "description", "prompt", "name"):
            v = low.get(k)
            if v:
                return str(v).replace("\n", " ")[:160]
        return json.dumps(inp, ensure_ascii=False)[:160]
    return str(inp or "")[:160]


def _looks_blocked(text: str) -> bool:
    t = (text or "").lower()
    return any(s in t for s in ("blocked", "permission", "not allowed", "denied", "requires approval"))


class Acc:
    """Accumulates one run's results while events stream in."""

    def __init__(self, emit_text, emit_tool, mark_thought=None):
        self._emit_text = emit_text
        self._emit_tool = emit_tool
        self._mark_thought = mark_thought  # tells the live view where the newest words start
        self.session_id = None
        self.final = None
        self.whole = None   # final repeats everything it said (True) or holds only its last words (False), when known
        self.handoff_text = None  # A phase-aware adapter can restrict nickname dispatch to a terminal answer.
        self.completed = False
        self.handoff_requests = {}
        self.test_runs = []
        self.test_tools = {}
        self.test_snapshot = None
        self.test_revision = 0
        self.checked = Checked()
        self.handoff_rejected = False
        self.delegation = None
        self.error = None
        self.quota_error = None
        self.rate_error = None
        self.resets_at = None  # when a used-up subscription works again, if its provider said so
        self.text = ""
        self.streamed = False
        self.need_sep = False
        self.raw = []
        self.fatal = False  # stop the process now (e.g. waiting for a login that will never come)
        self.activity = False
        self.unsent = False  # the link to the other computer ended before the prompt left this one
        self.help = None    # which way out the chat offers beside the error: retry, check, pair or folder
        self.model = None   # the model that actually answered, when the CLI says
        self.denied = []    # commands refused because nobody can approve them

    def files_changed(self):
        # Keep the execution history, but never credit a later edit with an earlier pass.
        self.test_revision += 1
        for run in self.test_runs:
            run["stale"] = True

    def test_start(self, tid, name, params):
        self.checked.start(tid, name, params)
        shell = name in ("Bash", "terminal", "run_command", "run_shell_command", "command")
        runner = test_runner(params.get("command") or params.get("CommandLine")) if shell and isinstance(params, dict) else None
        # Local worktrees also compare Git trees, so a later status command is harmless.
        if not runner and not (shell and self.test_snapshot) and name not in (
                "Read", "Glob", "Grep", "read_file", "list_directory", "search_file_content"):
            self.files_changed()
        if isinstance(tid, str) and tid:
            self.test_tools.pop(tid, None)
            if runner:
                self.test_tools[tid] = (runner, self.test_revision)

    def test_end(self, tid, result):
        self.checked.end(tid, result)
        pending = self.test_tools.pop(tid, None) if isinstance(tid, str) else None
        if not pending or not isinstance(result, dict) or result.get("interrupted"):
            return
        runner, revision = pending
        code = result.get("exit_code", result.get("exitCode"))
        if result.get("status") not in (None, "completed", "success", "failed", "error"):
            return
        if code == 0 and (result.get("is_error") or result.get("error") or result.get("status") in ("error", "failed")):
            return
        output = result.get("output") or result.get("stdout") or result.get("stderr")
        self.record_test(runner, code, passed_count(runner, output), revision)

    def record_test(self, runner, code, passed, revision=None):
        if runner and type(code) is int:
            run = {"runner": runner, "exit_code": code}
            if code == 0 and type(passed) is int and 0 < passed < 10**9:
                run["passed"] = passed
            if revision is not None and revision != self.test_revision:
                run["stale"] = True
            elif self.test_snapshot:
                run["tree"] = self.test_snapshot()
            self.test_runs.append(run)

    def provider_failure(self, agent, message, error):
        # Only the local accumulator classifies provider failures. The paired
        # host keeps its existing protocol and never forwards raw RPC frames.
        self.quota_error = (agent, message) if quota.is_limit(agent, error) else None
        self.rate_error = (agent, message) if not self.quota_error and quota.is_rate_limit(error) else None
        if self.quota_error and self.resets_at is None:
            # Read it now: the message that is kept may be only a code.
            self.resets_at = quota.stated_reset(error, time.time())

    def account_limits(self, limits):
        # Updates are sparse. One without a used-up window says nothing about the last one.
        self.resets_at = quota.codex_reset(limits) or self.resets_at

    def text_delta(self, s: str):
        if not s:
            return
        if self.need_sep and self.text:
            if self._mark_thought:  # a new message after a tool or an earlier message: what came before was on the way
                self._mark_thought()
            ends = len(self.text) - len(self.text.rstrip("\n"))
            if ends < 2:  # one blank line between messages, counting the line break it already ended with
                s = "\n" * (2 - ends) + s.lstrip("\n")
        self.need_sep = False
        self.text += s
        self.activity = True
        self._emit_text(s)

    def tool(self, name: str, detail: str = "", error: bool = False):
        self.need_sep = True
        self.activity = True
        self._emit_tool({"name": name, "detail": detail, "error": error})


# ---------------------------------------------------------------- Claude Code

def claude_cmd(cfg: dict, prompt: str, session: str | None, cwd: str):
    argv = [cfg.get("bin") or "claude", "-p",
            "--output-format", "stream-json", "--verbose", "--include-partial-messages"]
    if cfg.get("analysis"):
        argv += claude_cli.analysis_flags(cwd if cfg.get("worktree") else None)
    else:
        argv += ["--permission-mode", "default", "--input-format", "stream-json", "--permission-prompt-tool", "stdio"]
        argv += handoff.flags(WORK_STANDARD, cfg.get("allow_handoff", False))
    argv += claude_cli.reasoning_flags(cfg.get("effort", DEFAULT_EFFORT), cfg.get("ultracode"))
    if cfg.get("model"):
        argv += ["--model", cfg["model"]]
    if session:
        argv += ["--resume", session]
    return argv, prompt  # prompt goes in on stdin


def claude_parse(ev: dict, acc: Acc):
    t = ev.get("type")
    if t == "system" and ev.get("subtype") == "init":
        acc.session_id = ev.get("session_id") or acc.session_id
        acc.model = ev.get("model") or acc.model
    elif t == "stream_event":
        e = ev.get("event") or {}
        if e.get("type") == "content_block_delta" and (e.get("delta") or {}).get("type") == "text_delta":
            acc.streamed = True
            acc.text_delta(e["delta"].get("text", ""))
    elif t == "assistant":
        for b in (ev.get("message") or {}).get("content") or []:
            if b.get("type") == "tool_use":
                if b.get("name") == handoff.TOOL and not ev.get("parent_tool_use_id"):
                    task = (b.get("input") or {}).get("task")
                    if b.get("id") and handoff.valid_task(task):
                        acc.handoff_requests[b["id"]] = task.strip()
                    acc.tool("委派給 Codex", str(task or "")[:160])
                else:
                    if not ev.get("parent_tool_use_id"):
                        acc.test_start(b.get("id"), b.get("name"), b.get("input"))
                    elif b.get("name") in ("Edit", "Write", "MultiEdit", "NotebookEdit", "Bash"):
                        acc.checked.elsewhere()
                    acc.tool(b.get("name", "tool"), summarize_input(b.get("input")))
            elif b.get("type") == "text" and not acc.streamed:
                acc.text_delta(b.get("text", ""))
    elif t == "user":
        for b in (ev.get("message") or {}).get("content") or []:
            if isinstance(b, dict) and b.get("type") == "tool_result" and not ev.get("parent_tool_use_id"):
                result = ev.get("tool_use_result")
                acc.test_end(b.get("tool_use_id"), {**result, "is_error": result.get("is_error") or b.get("is_error")} if isinstance(result, dict) else b)
                task = acc.handoff_requests.pop(b.get("tool_use_id"), None)
                if task:
                    if b.get("is_error"):
                        acc.handoff_rejected = True
                    elif acc.delegation is None:
                        acc.delegation = task
            if isinstance(b, dict) and b.get("type") == "tool_result" and b.get("is_error"):
                c = b.get("content")
                txt = c if isinstance(c, str) else json.dumps(c, ensure_ascii=False)
                if _looks_blocked(txt):
                    acc.tool("被擋下", txt[:200], error=True)
    elif t == "rate_limit_event":
        acc.resets_at = quota.claude_reset(ev.get("rate_limit_info"))
    elif t == "result":
        acc.session_id = ev.get("session_id") or acc.session_id
        res = ev.get("result")
        if ev.get("is_error"):
            acc.error = res or ev.get("subtype") or "Claude 執行失敗"
            if ev.get("is_error") is True and not ev.get("parent_tool_use_id"):
                acc.provider_failure("claude", acc.error, ev.get("error") or res)
            if res and acc.text.strip() == res.strip():  # the error echoed as a fake reply
                acc.text = ""
                acc.activity = False
            if res and "Not logged in" in res:
                acc.error = "Claude 還沒登入：請在終端機執行 claude，輸入 /login 用訂閱帳號登入。"
        else:
            acc.final, acc.whole = res or "", False  # the result is its last message only
            acc.completed = True


# ---------------------------------------------------------------- Hermes Agent

def hermes_cmd(cfg: dict, prompt: str, session: str | None, cwd: str):
    argv = [cfg.get("bin") or "hermes"]
    if cfg.get("profile"):
        argv += ["--profile", cfg["profile"]]
    argv += ["chat", "--query-file", "-", "--oneshot", "--format", "stream-json",
             "--in", cwd, "--source", "tool"]
    if session:
        argv += ["--resume", session]
    return argv, prompt


def known_hosts_option(data_dir) -> str:
    # OpenSSH parses this option again, including whitespace inside Application Support.
    path = str(data_dir / "known_hosts").replace("\\", "\\\\").replace('"', '\\"')
    return f'UserKnownHostsFile="{path}"'


def ssh_base(cfg: dict, data_dir, *, strict=False) -> list:
    """ssh to the host with the dedicated AgentRoom key (the host forces its gate script for this key)."""
    key = os.path.expanduser(cfg.get("ssh_key") or "~/.ssh/agentroom_host")
    return [os.environ.get("AGENTROOM_SSH", "ssh"), "-i", key, "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes", "-o", "ConnectTimeout=10",
            "-o", "ControlPath=none", "-o", "ServerAliveInterval=20", "-o", "ServerAliveCountMax=3",
            "-o", "StrictHostKeyChecking=" + ("yes" if strict else "accept-new"), "-o", known_hosts_option(data_dir),
            "-T", cfg["remote"]]


def b64(obj) -> str:
    return base64.urlsafe_b64encode(json.dumps(obj, ensure_ascii=False).encode("utf-8")).decode()


def hermes_parse(ev: dict, acc: Acc):
    t = ev.get("type")
    if t == "system" and ev.get("subtype") == "init":
        acc.model = ev.get("model") or acc.model
    elif t == "text":
        acc.text_delta(ev.get("text", ""))
    elif t == "tool_use":
        acc.test_start(ev.get("id") or ev.get("tool_call_id"), ev.get("name"), ev.get("input"))
        acc.tool(ev.get("name", "tool"), summarize_input(ev.get("input")))
    elif t == "tool_result":
        result = ev.get("output")
        if isinstance(result, str) and result.startswith("{"):
            try:
                result = json.loads(result)
            except (ValueError, RecursionError):
                result = None
        acc.test_end(ev.get("tool_use_id") or ev.get("tool_call_id") or ev.get("id"),
                     {**result, **ev, "output": result.get("output")} if isinstance(result, dict) else ev)
        out = str(ev.get("output") or "")
        if "BLOCKED" in out[:400]:
            m = re.search(r"BLOCKED:[^\"\\]{0,180}", out)
            acc.tool("被擋下", m.group(0) if m else out[:180], error=True)
    elif t == "result":
        acc.session_id = ev.get("session_id") or acc.session_id
        if ev.get("exit_code", 0) != 0 or ev.get("error"):
            err = ev.get("error")
            acc.error = (err.get("message") if isinstance(err, dict) else err) or "Hermes 執行失敗"
            acc.provider_failure("hermes", acc.error, err)
            if ev.get("text"):
                acc.final = ev["text"]
        else:
            acc.final = ev.get("text") or ""
            acc.completed = True


# ---------------------------------------------------------------- Antigravity CLI

def gemini_cmd(cfg: dict, prompt: str, session: str | None, cwd: str):
    if not cfg.get("analysis") and not cfg.get("worktree"):
        return [cfg.get("bin") or "agy", "acp", "--stdio"], ""
    argv = [cfg.get("bin") or "agy", "--output-format", "stream-json"]
    argv += antigravity_cli.permission_flags(cfg.get("analysis"), cfg.get("worktree"))
    if not re.search(r"-(low|medium|high|xhigh|max)$", cfg.get("model") or ""):
        argv += ["--effort", cfg.get("effort") or DEFAULT_EFFORT]  # a model like gemini-4-x-high already says it
    if cfg.get("model"):
        argv += ["--model", cfg["model"]]
    if session:
        argv += ["--conversation", session]
    argv += antigravity_cli.prompt_args(prompt, cwd, readonly=not cfg.get("worktree"))
    return argv, None


_SID_KEYS = ("session_id", "sessionId", "conversation_id", "conversationId", "cascade_id", "cascadeId")


def gemini_parse(ev: dict, acc: Acc):
    for k in _SID_KEYS:
        if ev.get(k):
            acc.session_id = ev[k]
    kind = ev.get("event")
    if kind:  # Antigravity CLI: {"event": X, X: {...}}
        body = ev.get(kind) if isinstance(ev.get(kind), dict) else {}
        for k in _SID_KEYS:
            if body.get(k):
                acc.session_id = body[k]
        if kind == "step_update":
            step = body.get("step_type")
            if step == "agent_response" and body.get("text_delta"):
                # Each response step is its own message, like the progress notes before the answer.
                index = body.get("step_index")
                if index is not None and acc.__dict__.get("response_step", index) != index:
                    acc.need_sep = True
                acc.response_step = index
                acc.text_delta(body["text_delta"])
            elif step == "tool":
                seen = acc.__dict__.setdefault("steps", set())
                idx = body.get("step_index")
                info = body.get("tool_info") or {}
                what = summarize_input(info.get("parameters"))
                if idx not in seen:
                    seen.add(idx)
                    acc.tool(body.get("tool_name") or info.get("name") or "tool", what)
                if body.get("state") in ("ERROR", "FAILED", "CANCELED", "DENIED"):
                    err = info.get("error") or body.get("error") or {}
                    msg = str(err.get("message") if isinstance(err, dict) else err)
                    if "denied" in msg.lower() or "permission" in msg.lower():
                        acc.denied.append(what)
                        acc.tool("被擋下", what, error=True)
                    else:
                        acc.tool("出錯", (msg or body.get("state"))[:200], error=True)
        elif kind == "result":
            status = str(body.get("status") or "SUCCESS").upper()
            resp = body.get("response")
            if not resp and body.get("denied_actions"):
                cmds = "、".join(f"「{c}」" for c in acc.denied[:3]) or "需要先問你的動作"
                acc.error = (f"Antigravity 想執行 {cmds}，但它現在沒辦法先問你，所以停在這裡。"
                             "可以請它換個不用執行指令的做法，或改請 Claude、Hermes 處理。")
            elif status != "SUCCESS":
                err = body.get("error")
                acc.error = (err.get("message") if isinstance(err, dict) else err) or resp or f"Antigravity 結束狀態 {status}"
                if status not in ("CANCELED", "CANCELLED", "DENIED"):
                    acc.provider_failure("gemini", acc.error, err)
                if resp:
                    acc.final, acc.whole = resp, True
            else:
                acc.completed = True
                if resp is not None:  # every response step again, one line apart
                    acc.final, acc.whole = resp, True
        elif kind == "error":
            acc.error = body.get("message") or json.dumps(body, ensure_ascii=False)[:400]
        return
    t = ev.get("type")
    # The CLI's event names follow Claude Code's; accept Gemini CLI's names as well.
    if t in ("system", "assistant", "user", "stream_event"):
        claude_parse(ev, acc)
        return
    if t == "message" and ev.get("role", "assistant") == "assistant":
        acc.text_delta(ev.get("content") or ev.get("text") or "")
    elif t == "text":
        acc.text_delta(ev.get("text", ""))
    elif t == "tool_use":
        acc.test_start(ev.get("tool_id") or ev.get("id"), ev.get("tool_name") or ev.get("name"),
                       ev.get("parameters") or ev.get("input"))
        acc.tool(ev.get("tool_name") or ev.get("name") or "tool",
                 summarize_input(ev.get("parameters") or ev.get("input")))
    elif t == "tool_result":
        acc.test_end(ev.get("tool_id") or ev.get("tool_use_id"), ev)
        if ev.get("status") == "error" or ev.get("is_error"):
            msg = str(ev.get("error") or ev.get("output") or "")
            if _looks_blocked(msg):
                acc.tool("被擋下", msg[:200], error=True)
    elif t == "result":
        res = ev.get("result") or ev.get("response") or ev.get("text")
        if ev.get("is_error") or ev.get("status") == "error" or (ev.get("error") and not res):
            err = ev.get("error")
            acc.error = (err.get("message") if isinstance(err, dict) else err) or res or "Antigravity 執行失敗"
            acc.provider_failure("gemini", acc.error, err)
        else:
            acc.completed = True
            acc.final = res if res is not None else acc.final


def gemini_raw(line: str, acc: Acc):
    low = line.lower()
    if ("authentication required" in low or "please sign in" in low
            or "authentication failed" in low or "authentication timed out" in low):
        acc.error = "Antigravity 還沒登入：請在終端機執行 agy，用你的 Google 帳號登入一次。"
        acc.fatal = True


AGY_LOG = os.path.expanduser("~/.gemini/antigravity-cli/cli.log")
AGY_MODEL_LINE = re.compile(r'selected model override to backend: label="([^"]+)"')


def gemini_model_from_log(started_s: float) -> str:
    """agy's stream doesn't say which model answered, but its own log does. cli.log points at the
    newest run's log; only trust it if that run started after this turn did and was a prompt run."""
    try:
        if os.path.getmtime(AGY_LOG) < started_s - 1:
            return ""
        with open(AGY_LOG, encoding="utf-8", errors="replace") as f:
            blob = f.read()
    except OSError:
        return ""
    if "Print mode: starting" not in blob:
        return ""
    found = AGY_MODEL_LINE.findall(blob)
    return found[-1] if found else ""


def codex_cmd(cfg: dict, prompt: str, session: str | None, cwd: str):
    name = cfg.get("bin") or "codex"
    binary = codex_cli.executable(name) or name
    if not cfg.get("analysis"):
        return [binary, "app-server"], prompt
    return codex_cli.command(binary, session, cfg.get("model"), cfg.get("effort"), cfg.get("analysis"), cfg.get("worktree")), prompt


def codex_parse(ev: dict, acc: Acc):
    kind = ev.get("type")
    if kind == "agent_message.delta":
        acc.text_delta(ev["text"])
    elif kind == "thread.started":
        acc.session_id = ev.get("thread_id")
    elif kind == "turn.failed":
        acc.error = (ev.get("error") or {}).get("message") or "Codex 執行失敗"
        acc.provider_failure("codex", acc.error, ev.get("error"))
    elif kind == "error":
        # The CLI also emits error events for recoverable retries. A completed turn clears them.
        acc.error = ev.get("message") or "Codex 執行失敗"
    elif kind == "turn.completed":
        if isinstance(ev.get("answer"), str):
            acc.handoff_text = ev["answer"]
        acc.completed = True
        acc.error = None
    elif kind in ("item.started", "item.completed"):
        item = ev.get("item") or {}
        item_type = item.get("type")
        if kind == "item.completed" and item_type == "agent_message":
            text = item.get("text") or ""
            acc.need_sep = bool(acc.text)
            acc.text_delta(text)
        elif item_type == "command_execution":
            runner = test_runner(item.get("command"))
            tid = item.get("id") or item.get("command")
            if kind == "item.started":
                acc.test_start(tid, "command", item)
                acc.tool("執行指令", item.get("command", "")[:160])
            else:
                pending = acc.test_tools.pop(tid, None) if isinstance(tid, str) else None
                if not runner and not acc.test_snapshot:
                    acc.files_changed()
                code = item.get("exit_code")
                acc.checked.open.pop(tid, None)
                acc.checked.ran(item.get("command"), code, item.get("aggregated_output"))
                if runner and type(code) is int and item.get("status") in ("completed", "failed"):
                    if code != 0 or item["status"] == "completed":
                        acc.record_test(runner, code, item.get("passed") or
                                        passed_count(runner, item.get("aggregated_output")),
                                        pending[1] if pending else None)
                if code not in (0, None):
                    acc.tool("指令失敗", item.get("command", "")[:160], error=True)
        elif kind == "item.completed" and item_type == "file_change":
            if item.get("status") not in ("declined", "cancelled"):
                acc.files_changed()
            for change in item.get("changes") or []:
                if item.get("status") not in ("declined", "cancelled", "failed"):
                    acc.checked.edited(change.get("path", ""))
                acc.tool("修改檔案", change.get("path", ""))
        elif kind == "item.started" and item_type == "mcp_tool_call":
            acc.files_changed()
            acc.checked.elsewhere()
            acc.tool(item.get("tool") or "MCP", item.get("server") or "")


def raw_default(line: str, acc: Acc):
    pass


APPROVAL_DRIVERS = {"claude": claude_stdio.run, "codex": codex_stdio.run,
                    "hermes": hermes_stdio.run, "gemini": antigravity_acp.run}

ADAPTERS = {
    "claude": (claude_cmd, claude_parse, raw_default),
    "hermes": (hermes_cmd, hermes_parse, raw_default),
    "gemini": (gemini_cmd, gemini_parse, gemini_raw),
    "codex": (codex_cmd, codex_parse, raw_default),
}

RESUME_ERROR = re.compile(r"(no (conversation|session)|session.*not found|conversation.*not found|thread.*not found|"
                          r"could not (find|resume)|unknown (session|conversation)|invalid (session|conversation))",
                          re.I)
