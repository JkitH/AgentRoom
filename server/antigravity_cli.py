"""Identify Antigravity's desktop installation and the CLI AgentRoom runs."""
import json
from pathlib import Path
import subprocess


def unavailable():
    for root in (Path("/Applications"), Path.home() / "Applications"):
        if any((root / app / "Contents/Info.plist").is_file() for app in ("Antigravity.app", "Antigravity IDE.app")):
            return {"state": "cli_missing", "hint": "已安裝桌面版。AgentRoom 需要 Antigravity CLI（agy）才能送出訊息。"}
    return {"state": "missing", "hint": "找不到 Antigravity CLI（agy）。請在專案所在的 Mac 安裝 CLI。"}


def status(binary, env):
    if not binary:
        return unavailable()
    try:
        result = subprocess.run([binary, "models"], capture_output=True, text=True, timeout=25,
                                env=env, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired):
        return {"state": "error", "hint": "無法讀取模型，請用 agy models 檢查 CLI 連線。"}
    response = (result.stdout + result.stderr).lower()
    if any(message in response for message in ("sign in", "not logged in", "authentication required", "agy login")):
        return {"state": "login", "hint": "請用 agy login 登入 Google 帳號。", "cmd": "agy"}
    if result.returncode:
        return {"state": "error", "hint": "讀取模型失敗，請用 agy models 檢查 CLI 連線。"}
    models = []
    for line in result.stdout.splitlines():
        mid, _, label = line.strip().partition("\t")
        if mid and not mid.startswith("claude") and " " not in mid:
            models.append([mid, label.strip() or mid])
    return {"state": "ok", "model_list": models[:40]}


def permission_flags(analysis, worktree, allow):
    if not analysis and not worktree:
        flags = ["--mode", "accept-edits", "--dangerously-skip-permissions"]
        if allow:
            flags += ["--settings", json.dumps({"permissions": {"allow": allow}})]
        return flags

    denied = ["command(*)", "mcp(*)", "download_url(*)", "execute_url(*)"]
    if worktree:
        # accept-edits grants edits only in the active workspace.
        settings = {"allowNonWorkspaceAccess": False, "permissions": {"allow": [], "deny": denied}}
        flags = ["--mode", "accept-edits", "--sandbox"]
    else:
        settings = {"permissions": {"allow": ["read_file(*)"], "deny": ["write_file(*)", *denied]}}
        flags = ["--mode", "plan"]
    return [*flags, "--disable-slash-commands", "--settings", json.dumps(settings)]
