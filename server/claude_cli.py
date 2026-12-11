"""Claude Code's read-only SDK handshake and per-turn reasoning flags."""
import json
import re
import subprocess


def analysis_flags():
    return ["--tools", "Read,Glob,Grep", "--allowedTools", "Read,Glob,Grep", "--permission-mode", "dontAsk",
            "--strict-mcp-config", "--mcp-config", '{"mcpServers":{}}', "--disable-slash-commands",
            "--setting-sources", "", "--settings", '{"disableAllHooks":true}', "--no-session-persistence"]


def catalog(binary, env):
    request = {"type": "control_request", "request_id": "catalog", "request": {"subtype": "initialize"}}
    try:
        result = subprocess.run([binary, "-p", "--input-format", "stream-json", "--output-format", "stream-json",
                                 "--verbose", "--no-session-persistence", "--strict-mcp-config", "--mcp-config",
                                 '{"mcpServers":{}}', "--settings", '{"disableAllHooks":true}'],
                                env=env, cwd=env.get("HOME"), input=json.dumps(request) + "\n",
                                capture_output=True, text=True, check=True, timeout=8)
        for line in result.stdout.splitlines():
            reply = json.loads(line).get("response", {})
            if reply.get("request_id") == "catalog":
                return catalog_fields(reply.get("response") or {})
    except (ValueError, OSError, subprocess.SubprocessError):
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
