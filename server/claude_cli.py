"""Claude Code's read-only SDK handshake and per-turn reasoning flags."""
import json
import re
import subprocess
import sys
from pathlib import Path


def analysis_flags(worktree=None):
    servers = {}
    allow = "Read,Glob,Grep"
    if worktree:
        servers["worktree"] = {"command": sys.executable, "args": ["-IB", str(Path(__file__).with_name("worktree_editor.py")), worktree]}
        allow += ",mcp__worktree__edit_file"
    return ["--tools", "Read,Glob,Grep", "--allowedTools", allow, "--permission-mode", "dontAsk",
            "--strict-mcp-config", "--mcp-config", json.dumps({"mcpServers": servers}), "--disable-slash-commands",
            "--setting-sources", "", "--settings", '{"disableAllHooks":true}', "--no-session-persistence"]


def catalog(binary, env, *, probe_approval=False):
    request = {"type": "control_request", "request_id": "catalog", "request": {"subtype": "initialize"}}
    flags = ["--permission-mode", "default", "--permission-prompt-tool", "stdio"] if probe_approval else []
    try:
        result = subprocess.run([binary, "-p", "--input-format", "stream-json", "--output-format", "stream-json",
                                 "--verbose", "--no-session-persistence", "--strict-mcp-config", "--mcp-config",
                                 '{"mcpServers":{}}', "--settings", '{"disableAllHooks":true}', *flags],
                                env=env, cwd=env.get("HOME"), input=json.dumps(request) + "\n",
                                capture_output=True, text=True, check=True, timeout=8)
        for line in result.stdout.splitlines():
            event = json.loads(line)
            reply = event.get("response", {})
            if reply.get("request_id") == "catalog":
                if probe_approval:
                    return ({"stdio": True} if event.get("type") == "control_response"
                            and reply.get("subtype") == "success" and isinstance(reply.get("response"), dict) else {})
                return catalog_fields(reply.get("response") or {})
    except (ValueError, OSError, TypeError, AttributeError, subprocess.SubprocessError):
        pass
    return {}


def catalog_fields(data):
    models, levels = [], {}
    for item in data.get("models") or []:
        mid = item.get("value")
        if not isinstance(mid, str) or not re.fullmatch(r"[A-Za-z0-9._:/@-]{1,120}(?:\[1m\])?", mid):
            continue
        label = item.get("displayName") or mid
        # The SDK returns a short alias and the model/version in the description.
        versioned = re.match(r"(Opus|Sonnet|Haiku|Fable) \d+(?:\.\d+)*\b", item.get("description") or "")
        if versioned and label == versioned.group(1):
            label = versioned.group()
        if mid == "default":
            mid, label = "", "使用 CLI 預設"
        models.append([mid, label])
        levels[mid] = item.get("supportedEffortLevels") or []
    if not models:
        return {}
    version = re.match(r"(\d+)\.(\d+)\.(\d+)", data.get("claude_code_version") or "")
    return {"model_list": models, "effort_levels": levels,
            "supports_ultracode": bool(version and tuple(map(int, version.groups())) >= (2, 1, 284))}


def reasoning_flags(effort, ultracode):
    args = ["--effort", effort] if effort else []
    if isinstance(ultracode, bool):
        args += ["--settings", json.dumps({"ultracode": ultracode})]
    return args
