"""Codex CLI invocation shared by the laptop and the restricted SSH gate."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys


def executable(name="codex", path=None):
    if path is None:
        path = os.pathsep.join([str(Path.home() / ".local/bin"), "/opt/homebrew/bin", "/usr/local/bin",
                                *os.get_exec_path()])
    found = shutil.which(name, path=path)
    if found or name != "codex":
        return found
    # Finder apps and SSH sessions need not have the desktop app's CLI on PATH.
    for root in (Path("/Applications"), Path.home() / "Applications"):
        for resource in ("ChatGPT.app/Contents/Resources/codex-cli/CodexCLI.app/Contents/MacOS/codex",
                         "Codex.app/Contents/Resources/codex"):
            candidate = root / resource
            if candidate.is_file() and os.access(candidate, os.X_OK):
                return str(candidate)
    return None


def model_list(binary, env):
    """Ask this installation for its catalog. Older CLIs also store the catalog locally."""
    try:
        result = subprocess.run([binary, "debug", "models"], env=env, cwd=env.get("HOME"),
                                stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=8,
                                check=True)
        catalog = json.loads(result.stdout)
    except (OSError, ValueError, subprocess.SubprocessError):
        home = Path(env.get("CODEX_HOME") or Path(env.get("HOME") or Path.home()) / ".codex")
        try:
            catalog = json.loads((home / "models_cache.json").read_text("utf-8"))
        except (OSError, ValueError):
            return {}
    models = catalog.get("models") if isinstance(catalog, dict) else None
    if not isinstance(models, list):
        return {}
    choices, levels = {}, {}
    for model in models:
        if not isinstance(model, dict) or model.get("visibility") != "list":
            continue
        slug = model.get("slug")
        if isinstance(slug, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/@-]{0,119}", slug):
            label = model.get("display_name")
            choices.setdefault(slug, label if isinstance(label, str) and label.strip() else slug)
            levels[slug] = [v["effort"] for v in model.get("supported_reasoning_levels") or []
                            if isinstance(v, dict) and isinstance(v.get("effort"), str)]
    if levels:
        # The CLI may choose its default from config or the account catalog.
        levels[""] = [effort for effort in next(iter(levels.values())) if all(effort in ls for ls in levels.values())]
    return {"model_list": list(choices.items()), "effort_levels": levels}


def status(binary, env, *, models=True):
    if not binary:
        return {"state": "missing", "hint": "請在專案所在的 Mac 安裝 Codex CLI"}
    try:
        result = subprocess.run([binary, "login", "status"], env=env, capture_output=True,
                                stdin=subprocess.DEVNULL, text=True, timeout=12)
    except (OSError, subprocess.TimeoutExpired):
        return {"state": "error", "hint": "無法檢查 Codex CLI 登入狀態"}
    if result.returncode == 0:
        return {"state": "ok", **(model_list(binary, env) if models else {})}
    if "not logged in" in (result.stdout + result.stderr).lower():
        return {"state": "login", "hint": f"請在終端機執行 {shlex.quote(binary)} login"}
    return {"state": "error", "hint": "請用 codex login status 檢查 CLI 狀態"}


def command(binary, session, model, effort=None, analysis=False, worktree=False):
    if analysis:
        return [sys.executable, "-B", str(Path(__file__).with_name("codex_analysis.py")), binary, model or "", effort or "", "write" if worktree else "read"]
    args = [binary, "exec", "--sandbox", "workspace-write", "--json", "--skip-git-repo-check"]
    if session:
        args.append("resume")
    if model:
        args.extend(["--model", model])
    if effort:
        args.extend(["-c", "model_reasoning_effort=" + json.dumps(effort)])
    if session:
        args.extend(["--", session])
    return args + ["-"]


if __name__ == "__main__":
    if sys.argv[1:] == ["--device-auth"]:
        binary = executable()
        args = ["--device-auth"]
    else:
        # The local Terminal button must use the same configured executable as the service.
        from agentroom import child_env, load_config
        binary = executable(load_config()["agents"]["codex"].get("bin") or "codex", child_env()["PATH"])
        args = []
    if not binary:
        sys.exit("找不到 Codex CLI")
    os.execv(binary, [binary, "login", *args])
