#!/usr/bin/env python3
"""CoMons service: one shared conversation per project folder; Claude, Hermes or
Antigravity can take any turn. When the user switches agents, the new agent is handed what
was said since it last spoke, so nobody starts from zero.

Runs on the laptop inside CoMons.app, 127.0.0.1:8790 only.
Claude and Antigravity run on the laptop; Hermes runs on the host over SSH with a dedicated
key (see remote/). Projects inside ~/Documents/GitHub are Resilio-synced between the two
machines, so Hermes works on the host's copy; each Hermes turn waits for the sync both ways.
Projects can also be folders on the host itself (project "host": "host"): then all three agents run on the host
through the same gate, on the host's own Claude / Antigravity logins, and nothing waits for a sync.
Data: ~/Library/Application Support/AgentRoom/
"""
from __future__ import annotations

import fcntl
import hashlib
import json
import mimetypes
import os
import queue
import re
import secrets
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unicodedata
import uuid
from concurrent.futures import CancelledError
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, quote, unquote, urlparse

sys.path.insert(0, str(Path(__file__).resolve().parent))
from adapters import (ADAPTERS, APPROVAL_DRIVERS, AGENTS, CLAUDE_MODELS, DEFAULT_EFFORT, ORDER, RESUME_ERROR, Acc, b64,  # noqa: E402
                      TURN_REMINDER, WORK_STANDARD, gemini_model_from_log, known_hosts_option, ssh_base)
from syncstate import fingerprint  # noqa: E402
from agent_capabilities import AUTO_OPERATIONS, GATE_FLAGS, GATE_VERSION, LAUNCH_APPROVALS, SSH_APPROVAL_AGENTS, approval_capabilities, supports
from approvals import DecisionError, RunApprovals, summary as approval_summary
import attachments as att  # noqa: E402
import antigravity_cli
import ssh_approvals
import claude_cli
import custom_agents
import faces
import worktree_reviews as wt
import codex_cli
import hermes_instances
import hermes_worktree
import handoff
import live_plan
import folder_notes
import next_prompt
import past_chats
import quota
import team_room
import reminders
import team_files
import pairing
import project_folders as folders
import skillpack as sp  # noqa: E402
import urllib.error  # noqa: E402
import urllib.request  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "web"
DATA = Path(os.environ.get("AGENTROOM_DATA", Path.home() / "Library" / "Application Support" / "AgentRoom"))
HOST = os.environ.get("AGENTROOM_HOST", "127.0.0.1")
PORT = int(os.environ.get("AGENTROOM_PORT", "8790"))

DEFAULT_CONFIG = {
    "agents": {
        "claude": {"enabled": True, "bin": "claude", "model": ""},
        # remote = "user@host": run Hermes on that machine through its CoMons gate
        "hermes": {"enabled": True, "bin": "hermes", "profile": "", "model": "",
                   "remote": "", "ssh_key": "~/.ssh/agentroom_host"},
        "gemini": {"enabled": True, "bin": "agy", "model": ""},
        "codex": {"enabled": True, "bin": "codex", "model": ""},
    },
    "custom_agents": [],
    "faces": {},                  # agent id -> character (see faces.py); missing ones get a default
    "onboarded": False,           # the first-run guide was finished or skipped
    # [local prefix, remote prefix] pairs for folders that Resilio keeps identical on both machines
    "path_map": [],
    "sync_wait_seconds": 90,
    "first_output_seconds": 120,  # an agent that prints nothing at all for this long is stuck; stop it
    "handoff_limit": 3,
    "context_chars": 24000,       # how much earlier conversation a joining agent gets
    "per_message_chars": 6000,    # cap for any single earlier message in that hand-over
    "suggest_next": True,         # grey text in an empty message box: what the person may say next
    "extra_hosts": [],            # e.g. a Tailscale name, for the iPhone app later
    "debug_raw": False,
    # what the app calls the two machines (shown everywhere in the page; renamable in the app)
    "names": {"laptop": "這台 Mac", "host": "另一台電腦"},
}

EXTRA_PATH = [str(Path.home() / ".local/bin"), "/opt/homebrew/bin", "/usr/local/bin"]
# Give agent subprocesses the bundled tools before macOS's developer-tool
# stubs, while honoring user-installed CLIs. Reviews always use wt.GIT.
if wt.BUNDLED:
    EXTRA_PATH.extend([str(ROOT.parent / "Python/bin"), str(ROOT.parent / "Git/bin")])
EXTRA_PATH.extend(["/usr/bin", "/bin", "/usr/sbin", "/sbin"])

LOCK = threading.RLock()


def now_ms() -> int:
    return int(time.time() * 1000)


def log(*a):
    print(time.strftime("%Y-%m-%d %H:%M:%S"), *a, flush=True)


def read_json(p: Path, default):
    try:
        return json.loads(p.read_text("utf-8"))
    except Exception:
        return default


def write_json(p: Path, obj):
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2), "utf-8")
    os.replace(tmp, p)


class ConfigError(Exception):
    pass


def read_user_config(path: Path) -> dict:
    try:
        user = json.loads(path.read_text("utf-8"))
    except FileNotFoundError:
        return {}
    except json.JSONDecodeError as exc:
        raise ConfigError(f"config.json 第 {exc.lineno} 行，第 {exc.colno} 欄：{exc.msg}") from exc
    except (OSError, ValueError, RecursionError) as exc:
        raise ConfigError(f"無法讀取 config.json：{exc}") from exc
    if not isinstance(user, dict):
        raise ConfigError("config.json 的最外層必須是 JSON 物件。")
    return user


def load_config(errors=None) -> dict:
    cfg = json.loads(json.dumps(DEFAULT_CONFIG))
    try:
        user = read_user_config(DATA / "config.json")
    except ConfigError as exc:
        if errors is not None:
            errors.append(str(exc))
        # Keep the UI available without launching agents using unintended defaults.
        for agent in cfg["agents"].values():
            agent["enabled"] = False
        return cfg
    for k, v in user.items():
        if k == "agents" and isinstance(v, dict):
            for a, av in v.items():
                cfg["agents"].setdefault(a, {}).update(av or {})
        else:
            cfg[k] = v
    return cfg


def machine_name(which: str) -> str:
    n = (load_config().get("names") or {}).get(which)
    return str(n).strip()[:20] if n and str(n).strip() else DEFAULT_CONFIG["names"][which]


def HN() -> str:
    """The name the user gave the host (the machine that runs the remote agents)."""
    return machine_name("host")


def LN() -> str:
    """The name the user gave the laptop (the machine this service runs on)."""
    return machine_name("laptop")


def save_names(b: dict) -> dict:
    with LOCK:
        p = DATA / "config.json"
        user = read_user_config(p)
        names = dict(user.get("names") or {})
        for k in ("laptop", "host"):
            v = str(b.get(k) or "").strip()[:20]
            if v:
                names[k] = v
        user["names"] = names
        write_json(p, user)
    return {"laptop": LN(), "host": HN()}


def save_agent_setting(agent: str, key: str, value):
    """Change one agent setting in config.json, keeping everything else the user wrote."""
    with LOCK:
        p = DATA / "config.json"
        user = read_user_config(p)
        ac = user.setdefault("agents", {}).setdefault(agent, {})
        if agent in ("claude", "codex") and key == "model":
            # Older configs shared one model across machines. Keep that host selection.
            ac.setdefault("host_model", ac.get("model", ""))
        ac[key] = value
        write_json(p, user)


def face_owners(cfg: dict) -> list:
    """Everyone who can have a character: the built-in agents, custom ones, then extra local Hermes."""
    return [*ORDER, *custom_agents.registry(cfg["custom_agents"])[0], *("hermes:" + k for k in LOCAL_HERMES)]


INT_BOUNDS = {
    "handoff_limit": (0, 20, "自動交接上限需介於 0 到 20 次之間"),
    "first_output_seconds": (10, 3600, "久無輸出自動逾時需介於 10 到 3600 秒之間"),
    "sync_wait_seconds": (0, 3600, "同步等待上限需介於 0 到 3600 秒之間"),
    "context_chars": (1000, 200000, "交接上下文上限需介於 1000 到 200000 字元之間"),
    "per_message_chars": (500, 100000, "單則交接訊息上限需介於 500 到 100000 字元之間"),
}


def settings_payload(can_edit_cli: bool) -> dict:
    cfg = load_config()
    agents = {}
    for a in ORDER:
        ac = cfg["agents"].get(a, {})
        default_bin = DEFAULT_CONFIG["agents"].get(a, {}).get("bin", a)
        agents[a] = {
            "enabled": bool(ac.get("enabled", True)),
            "bin": ac.get("bin") or default_bin,
            "default_bin": default_bin,
            "model": ac.get("model") or "",
        }
        if a in ("claude", "codex"):
            agents[a]["host_model"] = ac.get("host_model", ac.get("model") or "")
        if a == "hermes":
            agents[a]["profile"] = ac.get("profile") or ""
            agents[a]["remote"] = ac.get("remote") or ""
    return {
        "agents": agents,
        "can_edit_cli": can_edit_cli,
        "onboarded": bool(cfg.get("onboarded")),
        "names": {"laptop": LN(), "host": HN()},
        "general": {
            "first_output_seconds": int(cfg.get("first_output_seconds", 120)),
            "sync_wait_seconds": int(cfg.get("sync_wait_seconds", 90)),
            "handoff_limit": cfg["handoff_limit"],
            "context_chars": int(cfg.get("context_chars", 24000)),
            "per_message_chars": int(cfg.get("per_message_chars", 6000)),
            "debug_raw": bool(cfg.get("debug_raw", False)),
            "suggest_next": cfg.get("suggest_next") is not False,
            "path_map": [list(pair) for pair in (cfg.get("path_map") or [])
                         if isinstance(pair, (list, tuple)) and len(pair) == 2],
            "extra_hosts": [str(h) for h in (cfg.get("extra_hosts") or []) if isinstance(h, str) and h.strip()],
        },
    }


def save_settings(b: dict, project, *, can_edit_cli: bool) -> dict:
    if not isinstance(b, dict):
        raise ValueError("設定格式錯誤")
    refresh_claude = False
    refresh_all = False
    with LOCK:
        p = DATA / "config.json"
        cfg = load_config()
        user = read_user_config(p)
        if "names" in b:
            names_in = b["names"]
            if not isinstance(names_in, dict):
                raise ValueError("機器名稱格式錯誤")
            names = dict(user.get("names") or {})
            for k in ("laptop", "host"):
                if k in names_in:
                    v = str(names_in.get(k) or "").strip()[:20]
                    if v:
                        names[k] = v
            user["names"] = names
        if "onboarded" in b:
            if not isinstance(b["onboarded"], bool):
                raise ValueError("新手教學狀態必須是布林值")
            user["onboarded"] = b["onboarded"]
        if "faces" in b:
            user["faces"] = faces.assign(face_owners(cfg), cfg.get("faces"), b["faces"])
        if "agents" in b:
            agents_in = b["agents"]
            if not isinstance(agents_in, dict):
                raise ValueError("Agent 設定格式錯誤")
            u_agents = user.setdefault("agents", {})
            for a, av in agents_in.items():
                if a not in ORDER or not isinstance(av, dict):
                    raise ValueError("不認識這個 agent 或設定格式錯誤")
                ac = u_agents.setdefault(a, {})
                prev_enabled = bool(cfg["agents"].get(a, {}).get("enabled", True))
                prev_bin = cfg["agents"].get(a, {}).get("bin") or DEFAULT_CONFIG["agents"].get(a, {}).get("bin", a)
                if "enabled" in av:
                    if not isinstance(av["enabled"], bool):
                        raise ValueError("開關值必須是布林值")
                    ac["enabled"] = av["enabled"]
                    if not av["enabled"]:
                        off = {"state": "off", "hint": "已在設定中關閉"}
                        host_st = STATUS.get(a, {}).get("host")
                        STATUS[a] = {**off, **({"host": host_st} if host_st else {})}
                        if a == "hermes" and hermes_remote(cfg):
                            REMOTE_HERMES.update(off)
                        if a == "hermes":
                            LOCAL_HERMES.clear()
                    elif not prev_enabled:
                        STATUS[a].update(state="checking", hint="")
                        if a == "hermes" and hermes_remote(cfg):
                            REMOTE_HERMES["state"] = "checking"
                        if a == "claude":
                            refresh_claude = True
                        else:
                            refresh_all = True
                if "bin" in av:
                    if not isinstance(av["bin"], str) or any(ch in av["bin"] for ch in "\r\n\0") or len(av["bin"]) > 300:
                        raise ValueError("CLI 指令路徑格式不正確")
                    default_bin = DEFAULT_CONFIG["agents"].get(a, {}).get("bin", a)
                    cleaned = av["bin"].strip() or default_bin
                    ac["bin"] = cleaned
                    if cleaned != prev_bin and ac.get("enabled", prev_enabled):
                        STATUS[a].update(state="checking", hint="")
                        if a == "claude":
                            refresh_claude = True
                        else:
                            refresh_all = True
                if a == "hermes" and "profile" in av:
                    want = str(av["profile"] or "").strip()
                    known = [c["id"] for c in profile_choices()]
                    if want and known and want not in known:
                        raise ValueError("找不到這個 Hermes profile")
                    ac["profile"] = want
        if "general" in b:
            gen = b["general"]
            if not isinstance(gen, dict):
                raise ValueError("一般設定格式錯誤")
            for k, (lo, hi, msg) in INT_BOUNDS.items():
                if k in gen:
                    v = gen[k]
                    if isinstance(v, bool) or not isinstance(v, int) or v < lo or v > hi:
                        raise ValueError(msg)
                    user[k] = v
            if "debug_raw" in gen:
                if not isinstance(gen["debug_raw"], bool):
                    raise ValueError("除錯開關必須是布林值")
                user["debug_raw"] = gen["debug_raw"]
            if "suggest_next" in gen:
                if not isinstance(gen["suggest_next"], bool):
                    raise ValueError("「猜下一句」只能開或關")
                user["suggest_next"] = gen["suggest_next"]
            if "path_map" in gen:
                pm = gen["path_map"]
                if not isinstance(pm, list):
                    raise ValueError("同步資料夾對照格式錯誤")
                cleaned_pm = []
                for pair in pm:
                    if not isinstance(pair, (list, tuple)) or len(pair) != 2:
                        raise ValueError("同步資料夾對照每筆需要兩個路徑")
                    lp, rp = str(pair[0] or "").strip(), str(pair[1] or "").strip()
                    if not lp or not rp or any(ch in lp + rp for ch in "\r\n\0") or len(lp) > 500 or len(rp) > 500:
                        raise ValueError("同步資料夾路徑不可為空或包含不合法字元")
                    cleaned_pm.append([lp, rp])
                user["path_map"] = cleaned_pm
            if "extra_hosts" in gen:
                eh = gen["extra_hosts"]
                if not isinstance(eh, list):
                    raise ValueError("額外主機清單格式錯誤")
                cleaned_eh = []
                for item in eh:
                    s = str(item or "").strip()
                    if not s:
                        continue
                    if len(s) > 120 or any(c.isspace() or c in "/\\?" for c in s):
                        raise ValueError("額外主機名稱不可含空白或斜線")
                    cleaned_eh.append(s)
                user["extra_hosts"] = cleaned_eh
        write_json(p, user)
    if refresh_all:
        threading.Thread(target=check_agents, daemon=True).start()
    elif refresh_claude:
        threading.Thread(target=refresh_local_claude, daemon=True).start()
    return {"settings": settings_payload(can_edit_cli), "agents": agents_payload(project)}


def agent_status_at(agent, host):
    st = STATUS.get(agent, {})
    return st.get("host", {}) if host else st


def reasoning_controls(agent, ac, host):
    st = agent_status_at(agent, host)
    prefix = "host_" if host else ""
    model = ac.get(prefix + "model", ac.get("model")) or ""
    levels = st.get("effort_levels", {}).get(model, [])
    default = ac.get("effort", DEFAULT_EFFORT if agent == "claude" else "")
    effort = (ac.get(prefix + "model_efforts") or {}).get(model, default)
    if "effort_levels" in st and effort not in levels:
        effort = ""
    ultra = bool(st.get("supports_ultracode") and "xhigh" in levels)
    return {"model": model, "efforts": levels, "effort": effort, "supports_ultracode": ultra,
            "ultracode": ac.get(prefix + "ultracode") if ultra else None}


def model_choices(agent: str, host: bool = False) -> list:
    if agent == "claude":
        return agent_status_at(agent, host).get("model_list") or CLAUDE_MODELS
    if agent == "gemini":
        return [["", "預設"]] + STATUS.get("gemini", {}).get("model_list", [])
    if agent == "codex":
        return [["", "使用 CLI 預設"]] + agent_status_at(agent, host).get("model_list", [])
    return []


def model_label(agent: str, model: str, host: bool = False) -> str:
    for mid, label in model_choices(agent, host):
        if mid == model:
            return label
    return model


def profile_choices() -> list:
    """Hermes profiles a project can pick ("" = whichever one the host's Hermes uses by default). Each profile
    is its own agent: its own memories, persona (SOUL.md), skills and sessions. Profiles Hermes keeps for
    itself (internal sandboxes) are left out."""
    st = REMOTE_HERMES
    profs = st.get("profiles") or []
    if not profs:
        return []
    active = st.get("active_profile") or "default"
    by = {x["name"]: x for x in profs}
    def item(pid, x, label):
        return {"id": pid, "label": label, "description": x.get("description", ""),
                "model": x.get("model", ""), "name": x["name"]}
    a = by.get(active) or {"name": active}
    out = [item("", a, f"{a.get('display') or active}（預設）")]
    for x in profs:
        if x["name"] != active and not x.get("internal"):
            out.append(item(x["name"], x, x.get("display") or x["name"]))
    return out


def native_hermes_project(pr):
    return is_local(pr) and not pr.get("hermes_ssh_target")


def hermes_profile_field(pr):
    # Keep the laptop CLI's profile intact when switching to the paired Mac.
    return "remote_hermes_profile" if is_local(pr) and pr.get("hermes_ssh_target") else "hermes_profile"


def hermes_profile(pr: dict | None, cfg: dict) -> str:
    """The Hermes profile this project works with ("" = the host's default one)."""
    if native_hermes_project(pr):
        return (pr.get("hermes_profile") or "").strip()  # otherwise use the local CLI's active profile
    want = (pr or {}).get(hermes_profile_field(pr))
    if want is None:  # never chosen here. "" is a choice too: the host's default one
        want = cfg["agents"].get("hermes", {}).get("profile") or ""
    want = want.strip()
    known = profile_choices()
    available = [p["id"] for p in known if remote_hermes_key(cfg, p["name"]) not in unbound_hermes(cfg)]
    if known and want not in available:
        return available[0] if available else ""
    return want


def profile_info(profile: str) -> dict:
    return next((c for c in profile_choices() if c["id"] == profile), {})


def remote_hermes_key(cfg, profile=""):
    name = profile or REMOTE_HERMES.get("active_profile") or "default"
    return f"host:{cfg['agents']['hermes'].get('remote', '')}/{name}"


def unbound_hermes(cfg):
    # Labels are restorable bindings. A null label permanently excludes this identity from discovery.
    return cfg["agents"]["hermes"].get("unbound") or {}


def hermes_targets(cfg, project, include_unbound=False):
    """Stable, project-visible destinations. Never route a host project to the laptop."""
    targets = {}
    if hermes_remote(cfg, project):
        for p in profile_choices():
            targets[remote_hermes_key(cfg, p["name"])] = (None, p["name"])
        targets.setdefault(remote_hermes_key(cfg), (None, REMOTE_HERMES.get("active_profile") or "default"))
    elif not is_host(project) and not project.get("ssh_target") and not project.get("hermes_ssh_target"):
        targets["native"] = (None, "")
    if not is_host(project):
        targets.update({"instance:" + key: (item, "") for key, item in LOCAL_HERMES.items()})
    return targets if include_unbound else {k: v for k, v in targets.items() if k not in unbound_hermes(cfg)}


def set_hermes_binding(key, bound):
    if not isinstance(key, str) or not isinstance(bound, bool):
        raise ValueError("請選擇要變更綁定的 Hermes。")
    with LOCK:
        cfg = load_config()
        removed = dict(unbound_hermes(cfg))
        if key in removed and removed[key] is None:
            raise ValueError("這個 Hermes 已從 CoMons 永久刪除。")
        if bound:
            removed.pop(key, None)
        else:
            known = hermes_targets(cfg, {"host": "local"}, True) | hermes_targets(cfg, {"host": "host"}, True)
            if key not in known:
                if key in removed:
                    return
                raise ValueError("找不到這個 Hermes，請重新檢查。")
            for turn in RUNNING.values():
                if turn.nickname_key == key or (turn.caller and turn.caller.nickname_key == key):
                    raise ValueError("這個 Hermes 正在工作，請等它完成或先停止執行。")
            item, profile = known[key]
            label = (item.get("name") or item["id"]) if item else (profile or "原生")
            removed[key] = cfg["agents"]["hermes"].get("nicknames", {}).get(key) or "Hermes · " + label
        save_agent_setting("hermes", "unbound", removed)


def delete_hermes_binding(key):
    with LOCK:
        path = DATA / "config.json"
        user = read_user_config(path)
        settings = user.get("agents", {}).get("hermes", {})
        removed = settings.get("unbound") or {}
        if not isinstance(key, str) or key not in removed:
            raise ValueError("請先解除這個 Hermes 的綁定，再永久刪除。")
        if removed[key] is None:
            return
        removed[key] = None
        (settings.get("nicknames") or {}).pop(key, None)
        write_json(path, user)


def set_hermes_nickname(key, raw):
    if not isinstance(key, str) or not isinstance(raw, str):
        raise ValueError("請輸入暱稱。")
    name = unicodedata.normalize("NFKC", raw).strip()
    if name and (len(name) > 32 or not re.fullmatch(r"[\w.-]+(?: [\w.-]+)*", name)):
        raise ValueError("暱稱可用 1 到 32 個中文字、英數字、空格、底線、句點或連字號。")
    with LOCK:
        cfg = load_config()
        keys = hermes_targets(cfg, {"host": "local"}) | hermes_targets(cfg, {"host": "host"})
        if key not in keys:
            raise ValueError("找不到這個 Hermes，請重新檢查。")
        names = dict(cfg["agents"]["hermes"].get("nicknames") or {})
        reserved = set(AGENTS) | {a["name"].casefold() for a in AGENTS.values()} | {n.casefold() for k, n in names.items() if k != key}
        if name and name.casefold() in reserved:
            raise ValueError("這個名稱已有人使用，請換一個暱稱。")
        if name:
            names[key] = name
        else:
            names.pop(key, None)
        save_agent_setting("hermes", "nicknames", names)


def hermes_names(cfg, project):
    saved = cfg["agents"]["hermes"].get("nicknames") or {}
    return {saved[k]: (k, item, profile) for k, (item, profile) in hermes_targets(cfg, project).items() if saved.get(k)}


def addressed(text, targets):
    """An explicit leading @name followed by a delimiter. Prefer the longest nickname."""
    for name in sorted(targets, key=len, reverse=True):
        match = re.match(r"@" + re.escape(name) + r"(?=$|[\s,:：，])[\s,:：，]*", text, re.I)
        if match:
            return targets[name], text[match.end():].strip()
    return None, text


OPERATION_NAMES = {"analysis": "大家一起看", "worktree": "各做一版", "direct": "直接改檔"}


def participant_type(key):
    if isinstance(key, str) and key.startswith("hermes:") and key[7:]:
        return "hermes"
    return key


def container_operation_error(item, project, operation):
    path = project.get("path")
    if operation == "analysis":
        if not item.get("readonly_tools"):
            return "這個 Hermes 容器未提供唯讀分析工具。"
        if item.get("container"):
            if not path:
                return "請先選擇專案。"
            try:
                hermes_instances.mounted_cwd(item.get("mounts", []), path, readonly=True)
            except ValueError as exc:
                return str(exc)
        return None
    if not item.get("container"):
        return None
    if not item.get("scoped_writes"):
        return "這個 Hermes 容器未提供可限制寫入目錄的 Hermes 檔案工具。"
    if not path:
        return "請先選擇專案。"
    try:
        tree_parent = wt.container_tree_dir(path)
    except (OSError, wt.ReviewError):
        tree_parent = Path(path) / ".git" / "agentroom-checkouts"
    try:
        mapped = hermes_instances.mounted_cwd(item.get("mounts", []), tree_parent)
        if ":" in mapped:
            return "Hermes 的容器工作目錄路徑不可包含冒號。"
    except ValueError as exc:
        return str(exc)
    return None


def hermes_sandbox_error(status, home, project, operation):
    if status.get("isolation") == "session":
        return None  # Its session has only file tools, so there is no process to confine.
    if not hermes_worktree.available():
        return hermes_instances.UNCONFINED
    if operation == "analysis" and project.get("path"):
        return hermes_worktree.readonly_error(project["path"], home)
    return None


def operation_error(cfg, project, key, operation, profile=None):
    agent = participant_type(key)
    name = AGENTS[agent]["name"]
    if not cfg["agents"][agent].get("enabled", True):
        return f"{name} 已在設定中關閉，請先到設定開啟。"
    if not supports(agent, operation):
        return f"{name} 不支援「{OPERATION_NAMES[operation]}」。"
    host = is_host(project)
    if host and not hermes_remote(cfg, project):
        return "還沒連上這個資料夾所在的電腦。請按「重新連線」。"
    status = agent_status_at(agent, host)
    if agent == "hermes":
        if key != agent:
            ident = key[7:]
            item = LOCAL_HERMES.get(ident)
            if host or not item or "instance:" + ident in unbound_hermes(cfg):
                return "這個 Hermes 不在這個資料夾所在的電腦上，請選別的夥伴。"
            status = item
            if item.get("unconfined"):
                return hermes_instances.UNCONFINED
            if item.get("python"):
                error = hermes_sandbox_error(item, item.get("home"), project, operation)
                if error:
                    return error
            if item.get("kind") == "Docker" and item.get("state") == "ok":
                error = container_operation_error(item, project, operation)
                if error:
                    return error
        else:
            if not host and (hermes_remote(cfg, project) or project.get("hermes_ssh_target")):
                return "這個 Hermes 在另一台電腦上，碰不到這個資料夾。請打開那台電腦上的資料夾再選它，或單獨和它對話。"
            if not host:
                runtime = cfg["agents"]["hermes"].get("native_gateway") or NATIVE_GATEWAY
                error = hermes_sandbox_error(status, runtime.get("home"), project, operation)
                if error:
                    return error
            if host and REMOTE_HERMES.get("state") != "ok":
                return "Hermes 在這個資料夾所在的電腦上尚未就緒。" + (REMOTE_HERMES.get("hint") or "")
            binding = remote_hermes_key(cfg, profile or hermes_profile(project, cfg)) if host else "native"
            if binding not in hermes_targets(cfg, project):
                return "這個 Hermes 已經從夥伴裡移除，請到「設定」加回來。"
    if status.get("state") != "ok":
        return f"{name} 在這個資料夾所在的電腦上尚未就緒。" + (status.get("hint") or "請按「再檢查一次」。")
    if agent == "hermes" and status.get("unconfined"):
        return hermes_instances.UNCONFINED
    if host and (status.get(GATE_FLAGS[operation]) is not True or not status.get("group_approval")):
        return f"另一台電腦還不能讓 {name} 做「{OPERATION_NAMES[operation]}」。請按「重新連線」更新那台電腦，再試一次。"
    return None


def ssh_group_info(project, cfg):
    """Bind the draft to the pairing, including the available Hermes identities."""
    target = (hermes_remote(cfg, project) or {}).get("remote")
    info = next((s["group_approval"] for a in ORDER
                 if (s := STATUS.get(a, {}).get("host")) and s.get("group_approval")), None)
    route = dict(selected=hermes_profile(project, cfg), active=REMOTE_HERMES.get("active_profile"),
                 names={k: v for k, v in (cfg["agents"]["hermes"].get("nicknames") or {}).items() if k.startswith("host:")},
                 profiles=sorted(k for k in hermes_targets(cfg, project) if k.startswith("host:")))
    revision = ssh_approvals.revision("group", project, target, info, HOST_GENERATION, route=route)
    return dict(target=target, capability=info, remote_revision=revision)


def ssh_probe(project, agent, route=None):
    # Call outside LOCK. Never allow another transport to take over after failure.
    req = {"agent": agent}
    if route:
        req.update(profile=route["profile"], use_default=route["use_default"])
    verb = "group-probe" if agent == "group" else "approval-probe"
    for last in (False, True):  # A sleeping laptop's first connection often fails. Asking again is harmless.
        try:
            info = json.loads(gate_call(verb, req, timeout=25, project=project))
            break
        except (GateError, ValueError, OSError):
            if last:
                return None
            time.sleep(.5)
    return info if ssh_approvals.supported(info) else None


def ssh_capability(agent, project, host, enabled=True, *, route=None):
    status = STATUS.get(agent, {}).get("host") or {}
    info = status.get("ssh_approval") if status.get("state") == "ok" else None
    target = host.get("remote") if host else None
    revision = ssh_approvals.revision(agent, project, target, info, HOST_GENERATION, route=route)
    cap = approval_capabilities(agent, remote=True, enabled=enabled, ssh_interactive=bool(revision))
    if not revision:
        cap["mode"] = "ssh_unavailable"
    return dict(cap, remote_revision=revision, target=target, capability=info)


def hermes_ssh_capability(project, cfg, profile, enabled=True):
    host = hermes_remote(cfg, project)
    name = profile or REMOTE_HERMES.get("active_profile") or "default"
    key = remote_hermes_key(cfg, name)
    cwd = project["path"] if is_host(project) else map_path(project["path"], cfg)
    scratch_id = "" if cwd else project["id"]
    if scratch_id:
        root = (STATUS.get("hermes", {}).get("host") or {}).get("scratch_root")
        cwd = os.path.join(root, scratch_id) if root else ""
    route = dict(profile=name, use_default=not profile, key=key, selected=hermes_profile(project, cfg),
                 nickname=(cfg["agents"]["hermes"].get("nicknames") or {}).get(key, ""),
                 cwd=cwd, scratch_id=scratch_id, mixed=not is_host(project))
    if not cwd or key not in hermes_targets(cfg, project):
        host = None
    return dict(ssh_capability("hermes", project, host, enabled, route=route), route=route)


def agents_payload(project=None, *, include_operations=True) -> dict:
    errors = []
    cfg = load_config(errors)
    removed = unbound_hermes(cfg)
    out = {}
    h = hermes_remote(cfg)
    nicknames = cfg["agents"]["hermes"].get("nicknames") or {}
    def identity(key):
        return {"nickname_key": key, "nickname": nicknames.get(key, "")}

    for a in ORDER:
        status = REMOTE_HERMES if a == "hermes" and h else STATUS.get(a, {})
        st = {k: v for k, v in status.items() if k not in ("model_list", "profiles", "effort_levels")}
        chosen = cfg["agents"].get(a, {}).get("model") or ""
        enabled = bool(cfg["agents"].get(a, {}).get("enabled", True))
        out[a] = {**AGENTS[a], **st, "enabled": enabled, "model": chosen, "models": model_choices(a)}
        if not enabled:
            out[a].update(state="off", hint="已在設定中關閉")
        if a in ("claude", "codex"):
            ac = cfg["agents"][a]
            out[a].update(reasoning_controls(a, ac, False))
            if "host" in st:
                out[a]["host"] = {k: v for k, v in st["host"].items() if k not in ("model_list", "effort_levels")}
                out[a]["host"].update(reasoning_controls(a, ac, True), models=model_choices(a, True))
        if a == "hermes":
            local = {**AGENTS[a], **STATUS[a], **identity("native"), "where": LN(), "profiles": [],
                     "enabled": enabled, "model": LOCAL_ROUTES.get("native", {}).get("model", "")}
            profs = [{**p, **identity(remote_hermes_key(cfg, p["name"]))} for p in profile_choices()
                     if remote_hermes_key(cfg, p["name"]) not in unbound_hermes(cfg)] if h else []
            out[a].update(identity(remote_hermes_key(cfg, profs[0]["name"] if profs else "")) if h else identity("native"))
            out[a].update(profiles=profs, local=local, model=(profs[0]["model"] if profs and profs[0]["model"]
                          else REMOTE_HERMES.get("default_model", "")) if h else local["model"])
            if h:
                # The settings page lists both machines even when a local project is open.
                status = STATUS.get(a, {}).get("host") or {}
                ok = status.get("state") == "ok" and ssh_approvals.supported(status.get("ssh_approval"))
                out[a]["host_approval"] = dict(mode="ssh_interactive" if ok else "ssh_unavailable",
                                               target=h["remote"])
    candidates = [*ORDER, *("hermes:" + key for key in LOCAL_HERMES)]
    blocked = {op: {a: why for a in candidates if (why := operation_error(cfg, project or {}, a, op))}
               for op in GATE_FLAGS} if include_operations else {}
    operations = {op: [a for a in candidates if a not in blocked[op]] for op in blocked}
    custom, invalid = custom_agents.registry(cfg["custom_agents"])
    if is_local(project):
        for key, item in custom.items():
            if item.get("enabled", True):
                out[key] = {"name": item["name"], "custom": True, "color": "#709DCF", "capabilities": []}
    native = cfg["agents"]["hermes"].get("native_gateway") or NATIVE_GATEWAY
    out["hermes"]["local"]["approval"] = approval_capabilities(
        "hermes", enabled=out["hermes"]["enabled"], hermes_gateway=bool(native))
    for key, item in out.items():
        remote = is_host(project or {}) or (key == "hermes" and bool(hermes_remote(cfg, project)))
        item["approval"] = approval_capabilities(key, remote=remote, enabled=item.get("enabled", True),
                                                 hermes_gateway=bool(native) and not remote)
        if key == "hermes" and is_local(project) and project.get("hermes_ssh_target") and not remote:
            # The paired Mac changed. Never present native auto-approval for a pinned SSH recipient.
            item["approval"] = ssh_capability(key, project, None, False)
        elif key == "hermes" and remote and project:
            item["approval"] = hermes_ssh_capability(project, cfg, hermes_profile(project, cfg), item["enabled"])
            for profile in item["profiles"]:
                profile["approval"] = hermes_ssh_capability(project, cfg, profile["id"], item["enabled"])
        elif key in SSH_APPROVAL_AGENTS and remote and project:
            item["approval"] = ssh_capability(key, project, hermes_remote(cfg, project), item.get("enabled", True))
    return {"order": list(out), "agents": out, "custom_agent_errors": errors + invalid,
            "policy": project_policy(project, cfg) if project else None,
            "hermes_ssh_target": (project or {}).get("hermes_ssh_target", ""),
            "hermes_profile": hermes_profile(project, cfg),
            "group_revision": ssh_group_info(project, cfg)["remote_revision"] if is_host(project or {}) else None,
            "operations": operations, "blocked": blocked, "project_id": (project or {}).get("id"),
            "hermes_instances": [{**item, **identity("instance:" + item["id"]),
            "approval": approval_capabilities("hermes", hermes_gateway=True, remote=is_host(project or {}),
                                              enabled=out["hermes"]["enabled"] and item["state"] == "ok"),
            "model": LOCAL_ROUTES.get("instance:" + item["id"], {}).get("model", "")} for item in hermes_instances.public(LOCAL_HERMES)
            if "instance:" + item["id"] not in removed],
            "unbound_hermes": {key: label for key, label in removed.items() if label is not None},
            "faces": faces.resolve(face_owners(cfg), cfg.get("faces")),
            "deleted_hermes": [key for key, label in removed.items() if label is None],
            "host": h["remote"] if h else "", "host_updating": gate_updating(), "names": {"laptop": LN(), "host": HN()}}


def is_local(pr: dict | None) -> bool:
    # Unmarked projects keep the original mixed laptop/remote Hermes behavior and history.
    return bool(pr and pr.get("host") == "local")


def hermes_remote(cfg: dict, pr: dict | None = None) -> dict | None:
    h = cfg["agents"].get("hermes", {})
    if pr and any(pr.get(key) and h.get("remote") != pr[key] for key in ("ssh_target", "hermes_ssh_target")):
        return None
    return h if h.get("remote") and not native_hermes_project(pr) else None


def map_path(path: str, cfg: dict) -> str | None:
    """Same folder on the remote machine, if it lives inside a synced folder."""
    for local, remote in cfg.get("path_map", []):
        local = os.path.realpath(os.path.expanduser(local))
        if path == local or path.startswith(local + os.sep):
            return remote + path[len(local):]
    return None


def to_remote(text: str, cfg: dict) -> str:
    for local, remote in cfg.get("path_map", []):
        text = text.replace(os.path.realpath(os.path.expanduser(local)), remote)
    return text


def to_local(text: str, cfg: dict) -> str:
    for local, remote in cfg.get("path_map", []):
        text = text.replace(remote, os.path.realpath(os.path.expanduser(local)))
    return text


def remote_fingerprint(cfg: dict, remote_path: str):
    h = hermes_remote(cfg)
    try:
        out = subprocess.run(ssh_base(h, DATA) + ["fingerprint " + b64({"path": remote_path})],
                             capture_output=True, text=True, timeout=90, env=child_env(),
                             stdin=subprocess.DEVNULL)
        if out.returncode == 0:
            return json.loads(out.stdout.strip().splitlines()[-1])
        if "folder not in the synced GitHub folder" in out.stderr:
            return {"missing": True}  # a new folder Resilio hasn't created on the host yet
        log("remote fingerprint failed", out.stderr[-300:])
    except Exception as e:
        log("remote fingerprint error", e)
    return None


class GateError(Exception):
    pass


GATE_ERRORS = {
    "folder not allowed": "這個資料夾不能當專案，或已經不在了",
    "bad folder name": "資料夾名稱不行（不能有 /，也不能用 . 開頭）",
    "folder exists": "已經有同名的資料夾",
    "bad code": "授權碼格式不對，請整串複製網頁上顯示的授權碼",
    "no new folders here": "這裡不能建專案資料夾（家目錄裡的隱藏資料夾和系統資料夾都不行）",
    "not found": "找不到這個檔案",
    "file empty or too big": "檔案是空的，或超過 40 MB",
}


def gate_call(cmd: str, req=None, data: bytes | None = None, timeout: int = 30, *, project=None) -> bytes:
    """One request to the host's CoMons gate (remote/host_gate.py) over the dedicated key."""
    h = hermes_remote(load_config(), project)
    if not h:
        raise GateError("請先在「加入專案資料夾」配對這個專案的遠端主機。")
    return gate_request(h, cmd, req, data, timeout)


def gate_request(h: dict, cmd: str, req=None, data: bytes | None = None, timeout: int = 30) -> bytes:
    arg = cmd + (" " + b64(req) if req is not None else "")
    try:
        strict = cmd in ("approval-probe", "group-probe", "worktree-review")
        r = subprocess.run(ssh_base(h, DATA, strict=strict) + [arg], input=data or b"", capture_output=True,
                           timeout=timeout, env=child_env())
    except subprocess.TimeoutExpired:
        raise GateError(f"{HN()} 沒有回應（逾時）")
    if r.returncode != 0:
        err = r.stderr.decode("utf-8", "replace").strip()
        last = (err.splitlines() or [""])[-1]
        if last.startswith("agentroom-gate: "):
            msg = last[len("agentroom-gate: "):]
            raise GateError(GATE_ERRORS.get(msg, msg))
        log("gate", cmd, "failed", err[-300:])
        raise GateError(f"連不到 {HN()}" + (f"：{last[:120]}" if last else ""))
    return r.stdout


def setup_public_key() -> str:
    """Return the public part of the laptop's dedicated gate key."""
    key = Path(load_config()["agents"]["hermes"].get("ssh_key") or "~/.ssh/agentroom_host").expanduser()
    with LOCK:
        key.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        if not key.exists():
            subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "agentroom", "-f", str(key)],
                           check=True, capture_output=True, stdin=subprocess.DEVNULL, timeout=15)
        pub = Path(str(key) + ".pub")
        if pub.is_file():
            line = pub.read_text().strip()
        else:
            line = subprocess.run(["ssh-keygen", "-y", "-P", "", "-f", str(key)], check=True, capture_output=True,
                                  text=True, stdin=subprocess.DEVNULL, timeout=15).stdout.strip()
    fields = line.split()
    if len(fields) < 2 or fields[0] != "ssh-ed25519" or not re.fullmatch(r"[A-Za-z0-9+/]+=*", fields[1]):
        raise GateError("CoMons 的公鑰格式有誤，請確認 SSH 金鑰設定")
    return " ".join(fields[:2])


def host_candidate(target: str) -> dict:
    if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,63}@[A-Za-z0-9][A-Za-z0-9.:-]{0,252}", target):
        raise GateError("請填寫遠端帳號@主機位址")
    cfg = load_config()
    current = hermes_remote(cfg)
    if current and current["remote"] != target:
        raise GateError("已有另一台 SSH 主機，請使用原本的連線")
    return {**cfg["agents"]["hermes"], "remote": target}


def connect_host(target: str) -> None:
    generation = HOST_GENERATION
    candidate = host_candidate(target)
    listing = json.loads(gate_request(candidate, "browse", {"path": "~"}))
    if not isinstance(listing, dict) or not isinstance(listing.get("dirs"), list) or not listing.get("path"):
        raise GateError("另一台電腦沒有回傳資料夾清單，請按「重新連線」。")
    with LOCK:
        if generation != HOST_GENERATION:
            raise GateError("連到的電腦已變更，請重新連線。")
        current = hermes_remote(load_config())
        if current and current["remote"] != target:
            raise GateError("已有另一台 SSH 主機，請使用原本的連線")
        if not current:
            # Before this first connection, every unmarked laptop room ran Hermes locally.
            # Pin that behavior before enabling SSH; IDs and session files stay in place.
            ps = projects()
            unmarked = [pr for pr in ps if not pr.get("host") and not pr.get("ssh_target")]
            if unmarked:
                for pr in unmarked:
                    pr["host"] = "local"
                    if candidate.get("profile") and not pr.get("hermes_profile"):
                        pr["hermes_profile"] = candidate["profile"]
                save_projects(ps)
            save_agent_setting("hermes", "remote", target)


PAIR_STATE: dict = {}
HOST_GENERATION = 0


def disconnect_host(target):
    global HOST_GENERATION
    with LOCK:
        cfg = load_config()
        current = hermes_remote(cfg)
        if not target or not current or current["remote"] != target:
            raise GateError("主機綁定已變更，請重新開啟設定。")
        if PAIR_STATE.get("state") == "working" or any(t.remote for t in RUNNING.values()):
            raise GateError("主機正在配對或執行工作，請等候完成，或先停止執行。")
        ps = projects()
        for pr in ps:
            if not is_local(pr):
                pr.setdefault("ssh_target", target)
        save_projects(ps)
        if not current.get("first_remote"):
            save_agent_setting("hermes", "first_remote", target)
        save_agent_setting("hermes", "remote", "")
        HOST_GENERATION += 1
        PAIR_STATE.clear()
        REMOTE_HERMES.clear()
        REMOTE_HERMES["state"] = "checking"
        for st in STATUS.values():
            st.pop("host", None)
        SKILL_CACHE.clear()
        IMG_CACHE.clear()


GATE_REPAIRS: set = set()  # hosts whose broken gate was reinstalled since launch
GATE_UPDATES: set = set()  # hosts tried since launch: after one failure, SSH needs the user


def gate_updating() -> bool:
    return PAIR_STATE.get("state") == "working" and bool(PAIR_STATE.get("silent"))


def find_connection_problem(host, generation):
    """Reconnecting did not help. Find out why, and start the repair that needs nobody."""
    try:
        r = subprocess.run(ssh_base(host, DATA, strict=True) + ["group-probe " + b64({"agent": "group"})],
                           stdin=subprocess.DEVNULL, capture_output=True, timeout=25, env=child_env())
    except (OSError, subprocess.TimeoutExpired):
        return ssh_approvals.OFFLINE, "retry"
    if r.returncode == 0:
        return ssh_approvals.UNSENT, "retry"
    stderr = r.stderr.decode("utf-8", "replace")
    log("connection check", r.returncode, stderr.strip()[-300:])
    problem = ssh_approvals.connection_problem(r.returncode, stderr)
    if problem[0] == ssh_approvals.REPAIRING:
        with LOCK:
            if host["remote"] in GATE_REPAIRS:
                return ssh_approvals.LOGIN, "pair"  # Reinstalling once did not help.
            GATE_REPAIRS.add(host["remote"])

        def repair():
            for _ in range(120):  # Installing waits for every remote turn, including the one that failed.
                with LOCK:
                    busy = any(t.host or t.remote or t.mixed_routes for t in RUNNING.values())
                    if not busy:
                        GATE_UPDATES.discard(host["remote"])
                if not busy:
                    return update_old_gate(host["remote"], generation)
                time.sleep(.5)
        threading.Thread(target=repair, daemon=True).start()
    return problem


def update_old_gate(target: str, generation: int) -> None:
    """The app was updated but the host's gate was not. Fix that without asking when SSH allows it."""
    with LOCK:
        if (generation != HOST_GENERATION or target in GATE_UPDATES or PAIR_STATE.get("state") == "working"
                or any(t.host or t.remote or t.mixed_routes for t in RUNNING.values())):
            return
        GATE_UPDATES.add(target)
        begin_pairing(target, silent=True)
    agents_changed()


def begin_pairing(target: str, silent: bool = False) -> dict:
    host_candidate(target)
    with LOCK:
        if PAIR_STATE.get("state") == "working":
            if PAIR_STATE["target"] == target:
                return dict(PAIR_STATE)
            raise GateError("另一台主機正在配對，請先完成或取消該次 SSH 登入")
        PAIR_STATE.update(id=uuid.uuid4().hex, target=target, state="working", error="", silent=silent)

        def worker():
            try:
                pub = setup_public_key()
                if silent:
                    failed = pairing.update_gate(ROOT, target, pub, known_hosts_option(DATA))
                    if failed:
                        log("gate update failed", target, failed)
                        raise GateError("遠端電腦需要更新，請按「連線並設定」登入一次。")
                else:
                    pairing.install_gate(ROOT, target, pub, known_hosts_option(DATA))
                # Verify with the restricted key before making this host available to projects.
                connect_host(target)
            except Exception as e:
                log("pairing failed", target, e)
                with LOCK:
                    PAIR_STATE.update(state="error", error=str(e))
                if silent:
                    agents_changed()
                return
            with LOCK:
                PAIR_STATE.update(state="ready")
            if silent:
                log("gate updated", target)
                agents_changed()
            check_agents()

        threading.Thread(target=worker, daemon=True).start()
        return dict(PAIR_STATE)


def is_host(pr: dict) -> bool:
    return pr.get("host") == "host"


def host_local(pr: dict, cfg: dict) -> str:
    """The laptop's synced copy of a host project folder, if Resilio keeps one."""
    if not hermes_remote(cfg, pr):
        return ""
    loc = to_local(pr["path"], cfg)
    return loc if loc != pr["path"] and os.path.isdir(loc) else ""


HOST_LOGIN = {  # "{host}" = the host's name, filled in when shown
    "codex": "請在 {host} 上執行 codex login 完成登入，回到 CoMons 按「重新檢查」。",
    "claude": "{host} 上的 Claude 還沒登入。點左下角 Claude 那一行的「{host} 登入」：在打開的網頁用訂閱帳號登入，"
              "把網頁顯示的授權碼貼回 CoMons 的登入視窗。好了再送一次。",
    "gemini": "{host} 上的 Antigravity 還沒登入。點左下角 Antigravity 那一行的「{host} 登入」：在打開的網頁用 Google 帳號登入，"
              "把網頁顯示的授權碼貼回 CoMons 的登入視窗。好了再送一次。",
}


def agents_changed() -> None:
    for pid in list(SUBS):
        publish(pid, {"type": "agents_changed"})


def host_status(force: bool = False) -> dict:
    """Are the host CLIs installed and logged in (cached in STATUS[a]["host"])."""
    generation = HOST_GENERATION
    host = hermes_remote(load_config())
    if not host:
        return {}
    if not force and all(STATUS.get(a, {}).get("host") for a in ORDER):
        return {a: STATUS[a]["host"] for a in ORDER}
    try:
        j = json.loads(gate_request(host, "status", timeout=70))
    except Exception as e:
        log("host status failed", e)
        j = {}  # the gate is unreachable; publish the current state for each agent
    version = j.get("gate_version")
    current = type(version) is int and version >= GATE_VERSION
    out = {}
    for a in ORDER:
        v = j.get(a) or {"state": "error"}
        if a == "codex" and j and a not in j:
            v = {"state": "error", "hint": "另一台電腦需要更新，請按「重新連線」。"}
        out[a] = {"state": v.get("state", "error"), "hint": v.get("hint", "")}
        out[a].update({flag: v.get(flag) is True for flag in GATE_FLAGS.values()})
        if ssh_approvals.supported(v.get("group_approval")):
            out[a]["group_approval"] = v["group_approval"]
        if a == "claude":
            out[a]["can_delegate"] = v.get("can_delegate") is True
        if a == "hermes" and v.get("unconfined") is True and current:  # An older gate knew fewer ways.
            out[a]["unconfined"] = True
        if a in SSH_APPROVAL_AGENTS and ssh_approvals.supported(v.get("ssh_approval")):
            out[a]["ssh_approval"] = v["ssh_approval"]
            if a == "hermes" and isinstance(v.get("scratch_root"), str) and os.path.isabs(v["scratch_root"]):
                out[a]["scratch_root"] = v["scratch_root"]
        if a in ("claude", "codex"):
            out[a].update({k: v[k] for k in ("model_list", "effort_levels", "supports_ultracode") if k in v})
            if a == "codex" and v.get("state") == "ok" and "model_list" not in v:
                out[a]["hint"] = "另一台電腦需要更新才能列出模型，請按「重新連線」。"
    with LOCK:
        if generation != HOST_GENERATION:
            return {}
        changed = any(STATUS.get(a, {}).get("host") != value for a, value in out.items())
        for a in out:
            STATUS.setdefault(a, {})["host"] = out[a]
        if changed:
            # A folder can open before the first SSH status probe finishes.
            agents_changed()
    # No group capability also means an interrupted install.
    if j and (not current or not any(v.get("group_approval") for v in out.values())):
        update_old_gate(host["remote"], generation)
    return out


IMG_CACHE: dict = {}  # (pid, path) -> (time, bytes, type): images the page shows from host projects


def host_image(pr: dict, p: str):
    if not hermes_remote(load_config(), pr):
        return None, None
    ext = os.path.splitext(p.split("?")[0])[1].lower()
    ctype = att.IMAGE_TYPES.get(ext)
    if not ctype:
        return None, None
    key = (pr["id"], p)
    hit = IMG_CACHE.get(key)
    keep = 86400 if p.lstrip("./").startswith(att.DIR) or att.DIR in p else 20  # attachments never change
    if hit and time.time() - hit[0] < keep:
        return hit[1], ctype
    try:
        data = gate_call("get", {"cwd": pr["path"], "path": p}, timeout=60, project=pr)
    except GateError:
        return None, None
    if sum(len(v[1]) for v in IMG_CACHE.values()) > 80 * 1024 * 1024:
        IMG_CACHE.clear()
    IMG_CACHE[key] = (time.time(), data, ctype)
    return data, ctype


# ------------------------------------------------------------------ skills
# Install a skill (a folder with SKILL.md) for Claude / Antigravity on this laptop, and for Hermes / Claude /
# Antigravity on the host through the gate. Reading a source "stages" its files here for half an hour, so the
# page can show what is inside before anything is written. See server/skillpack.py.

SKILL_HOME = os.path.expanduser(os.environ.get("AGENTROOM_SKILLS_HOME", "~"))  # tests point this elsewhere
SKILL_BACKUPS = DATA / "skill-backups"
SKILL_STAGE: dict = {}  # id -> {"files", "skills", "source", "t"}
GITHUB_RE = re.compile(r"^(?:https?://)?(?:www\.)?github\.com/([\w.-]+)/([\w.-]+?)(?:\.git)?"
                       r"(?:/(tree|blob)/(.+?))?/?(?:[?#].*)?$")
AGENT_PLACES = [("laptop", "claude"), ("laptop", "gemini"), ("laptop", "hermes"), ("host", "hermes"), ("host", "claude"), ("host", "gemini"), ("laptop", "codex"), ("host", "codex")]
GATE_OLD = "{host} 需要更新才能安裝技能，請按「重新連線」。"


def http_get(url: str, limit: int = sp.MAX_TOTAL) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "CoMons-skills"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            data = r.read(limit + 1)
    except urllib.error.HTTPError as e:
        raise sp.SkillError(f"下載失敗（HTTP {e.code}）")
    except Exception as e:
        raise sp.SkillError(f"下載失敗：{str(e)[:120]}")
    if len(data) > limit:
        raise sp.SkillError(f"檔案超過 {limit // 1024 // 1024} MB")
    return data


def github_files(m) -> tuple:
    """A GitHub repo / folder / SKILL.md link -> (files of that folder, a short label)."""
    owner, repo, kind, rest = m.group(1), m.group(2), m.group(3), m.group(4) or ""
    segs = [s for s in rest.split("/") if s]
    if kind == "blob" and segs and segs[-1] == "SKILL.md":
        segs = segs[:-1]
    # a branch name may contain "/": try the shortest ref first
    tries = [(segs[:i], segs[i:]) for i in range(1, min(len(segs), 3) + 1)] if segs else [(["HEAD"], [])]
    last = None
    for ref, path in tries:
        url = f"https://github.com/{owner}/{repo}/archive/{quote('/'.join(ref), safe='/')}.tar.gz"
        try:
            files = sp.strip_top(sp.read_archive(http_get(url)))
        except sp.SkillError as e:
            last = e
            continue
        sub = sp.subset(files, "/".join(path))
        if not sub:
            raise sp.SkillError("這個 repo 裡沒有這個資料夾：" + "/".join(path))
        label = f"github.com/{owner}/{repo}" + ("/" + "/".join(path) if path else "")
        return sub, label, (path[-1] if path else repo)
    if last and "404" in str(last):
        raise sp.SkillError("GitHub 上找不到（repo 不存在、是私人的，或分支名稱不對）")
    raise last or sp.SkillError("下載失敗")


def skill_source(src: str, pr: dict | None) -> tuple:
    """(files, source label, fallback name) for what the user typed: a link, or a folder / zip on this laptop
    (relative paths are inside the current project)."""
    src = src.strip()
    m = GITHUB_RE.match(src)
    if m:
        return github_files(m)
    if re.match(r"^https?://", src):
        name = os.path.splitext(os.path.basename(urlparse(src).path))[0]
        return sp.read_archive(http_get(src)), src, name
    path = os.path.expanduser(src)
    if not os.path.isabs(path):
        root = preview_root(pr) if pr else None
        if not root:
            raise sp.SkillError(f"相對路徑要先打開一個專案（只在 {HN()} 上的專案請給網址或上傳 zip）")
        path = os.path.join(root, path)
    path = os.path.realpath(path)
    if os.path.isdir(path):
        return sp.read_folder(path), tilde_path(path), os.path.basename(path)
    if os.path.isfile(path):
        with open(path, "rb") as f:
            return sp.read_archive(f.read(sp.MAX_TOTAL + 1)), tilde_path(path), \
                os.path.splitext(os.path.basename(path))[0]
    raise sp.SkillError("找不到這個資料夾或檔案：" + tilde_path(path))


def tilde_path(p: str) -> str:
    home = str(Path.home())
    return "~" + p[len(home):] if p == home or p.startswith(home + "/") else p


def stage_skills(files: dict, source: str, fallback: str) -> dict:
    found = sp.find_skills(files, fallback)
    if not found:
        raise sp.SkillError("裡面找不到 SKILL.md，這不是 skill")
    now = time.time()
    for k in [k for k, v in SKILL_STAGE.items() if now - v["t"] > 1800]:
        SKILL_STAGE.pop(k, None)
    sid = secrets.token_hex(8)
    SKILL_STAGE[sid] = {"files": files, "skills": found, "source": source, "t": now}
    return {"id": sid, "source": source, "skills": found, "hermes_limit": sp.HERMES_SKILL_LIMIT}


def skill_places() -> list:
    """Where skills can go: Claude / Antigravity on this laptop, and Hermes / Claude / Antigravity on the host."""
    cfg = load_config()
    host = bool(hermes_remote(cfg))
    out = []
    for where, a in AGENT_PLACES:
        if where == "host" and not host:
            continue
        if a == "hermes" and ("native" if where == "laptop" else remote_hermes_key(cfg)) in unbound_hermes(cfg):
            continue
        out.append({"id": f"{where}:{a}", "agent": a, "where": "host" if where == "host" else "laptop",
                    "label": f"{AGENTS[a]['name']} · {HN() if where == 'host' else LN()}"})
    return out


def gate_skill_call(cmd: str, req=None, data: bytes | None = None, timeout: int = 60) -> dict:
    try:
        return json.loads(gate_call(cmd, req, data=data, timeout=timeout))
    except GateError as e:
        if "command not allowed" in str(e) or "skillpack missing" in str(e):
            raise GateError(GATE_OLD.format(host=HN()))
        raise


SKILL_CACHE: dict = {}  # place id -> (time, listing with full paths on that machine)
SKILL_CACHE_SECONDS = 120


def place_listing(place_id: str, force: bool = False) -> dict:
    """The skills installed at one place ("laptop:claude", "host:hermes" …), cached for a short while
    (a host listing is a round trip through the gate; one call answers for all three agents there)."""
    hit = SKILL_CACHE.get(place_id)
    if hit and not force and time.time() - hit[0] < SKILL_CACHE_SECONDS:
        return hit[1]
    where, agent = place_id.split(":", 1)
    if where == "laptop":
        SKILL_CACHE[place_id] = (time.time(), sp.list_installed(agent, SKILL_HOME))
        return SKILL_CACHE[place_id][1]
    try:
        host = gate_skill_call("skills", timeout=40)
    except GateError as e:
        return {"skills": [], "categories": [], "error": str(e)}  # not cached: try again next time
    t = time.time()
    for a in ORDER:
        SKILL_CACHE[f"host:{a}"] = (t, host.get(a) or {"skills": [], "categories": []})
    for prof, listing in (host.get("hermes_profiles") or {}).items():  # each Hermes profile's own skills
        SKILL_CACHE[f"host:hermes@{prof}"] = (t, listing)
    return (SKILL_CACHE.get(place_id) or SKILL_CACHE["host:hermes"])[1]  # an older gate: default profile's


def skills_installed(pr=None) -> dict:
    remote = hermes_remote(load_config(), pr)
    places = [p for p in skill_places() if remote or p["where"] == "laptop"]
    fresh = set()
    for p in places:
        listing = place_listing(p["id"], force=p["where"] not in fresh)
        fresh.add(p["where"])  # one fresh read per machine
        p.update(listing)
        p["dir"] = tilde_path(p.get("dir") or "") if p["where"] == "laptop" else p.get("dir", "")
    return {"places": places}


# where each agent looks for skills inside a project folder (they win over the personal ones)
PROJECT_SKILL_DIRS = {"codex": (".agents", "skills"), "claude": (".claude", "skills"), "gemini": (".agents", "skills")}


def skill_place_for(agent: str, pr: dict | None) -> str:
    """The place whose skills this agent sees when it works on this project."""
    cfg = load_config()
    host = bool(hermes_remote(cfg, pr))
    if agent == "hermes":
        prof = hermes_profile(pr, cfg) if host else ""
        return f"host:hermes@{prof}" if prof and prof != "default" else "host:hermes" if host else "laptop:hermes"
    return f"host:{agent}" if pr and is_host(pr) and host else f"laptop:{agent}"


def skill_menu(agent: str, pr: dict | None) -> dict:
    """The skills one agent can use in one project, for the composer's "/" menu."""
    if pr and is_host(pr) and not hermes_remote(load_config(), pr):
        return {"agent": agent, "place": "", "skills": [], "error": "還沒連上這個資料夾所在的電腦。請按「重新連線」。"}
    place = skill_place_for(agent, pr)
    listing = place_listing(place)
    items = {}
    for x in listing.get("skills", []):
        rel = x.get("rel") or (f"{x['category']}/{x['name']}" if x.get("category") else x["name"])  # older host gates
        if x["name"].lower() in items:
            continue
        items[x["name"].lower()] = {"name": x["name"], "description": x.get("description", ""),
                                    "category": x.get("category", ""),
                                    "path": os.path.join(listing["dir"], *rel.split("/"), "SKILL.md"),
                                    "scope": "Claude App" if x.get("synced") else
                                    f"{HN()} · {place.split('@', 1)[1]}" if "@" in place else
                                    HN() if place.startswith("host:") else "個人"}
    root = preview_root(pr) if pr and agent in PROJECT_SKILL_DIRS and not is_host(pr) else None
    if root:
        proj = sp.list_dir(os.path.join(root, *PROJECT_SKILL_DIRS[agent]))
        for x in proj["skills"]:
            items[x["name"].lower()] = {"name": x["name"], "description": x.get("description", ""), "category": "",
                                        "path": os.path.join(proj["dir"], x["name"], "SKILL.md"), "scope": "專案"}
    rank = {"專案": 0, "Claude App": 2}
    out = sorted(items.values(), key=lambda x: (rank.get(x["scope"], 1), x["name"].lower()))
    return {"agent": agent, "place": place, "skills": out, "error": listing.get("error", "")}


SLASH_SKILL = re.compile(r"^/([A-Za-z0-9][A-Za-z0-9._-]{0,63})(?=\s|$)")


def skill_directive(agent: str, pr: dict, text: str) -> str:
    """A message that starts with /<skill> tells the agent plainly to load that skill. (The agents' own
    slash commands can't be relied on: the message usually sits inside CoMons's hand-over prompt.)"""
    m = SLASH_SKILL.match(text or "")
    if not m:
        return text
    try:
        menu = skill_menu(agent, pr)["skills"]
    except Exception as e:
        log("skill menu failed", e)
        return text
    hit = next((x for x in menu if x["name"].lower() == m.group(1).lower()), None)
    if not hit:
        return text  # maybe one of the CLI's own commands: pass it on untouched
    rest = text[m.end():].strip()
    how = "用 Skill 工具載入它，或直接讀" if agent == "claude" else "先讀"
    note = (f"【使用者指定 skill：{hit['name']}】這一輪請使用「{hit['name']}」這個 skill："
            f"{how} {hit['path']}，照裡面的說明做。")
    return note + "\n\n" + (rest or "（使用者只指定了 skill，沒有寫要做什麼：請載入後簡短說明這個 skill 能做什麼，再問要處理什麼。）")


def skills_install(b: dict) -> dict:
    st = SKILL_STAGE.get(str(b.get("id") or ""))
    if not st:
        raise sp.SkillError("讀取的內容已經過期了，請重新讀取一次")
    places = {p["id"]: p for p in skill_places()}
    targets = [t for t in (b.get("targets") or []) if t in places]
    picks = [i for i in (b.get("skills") or []) if isinstance(i, int) and 0 <= i < len(st["skills"])]
    if not targets or not picks:
        raise sp.SkillError("請選要裝的 skill 和要裝給誰")
    category = str(b.get("category") or "").strip()
    results = []
    for i in picks:
        sk = st["skills"][i]
        files = sp.subset(st["files"], sk["root"])
        cat = category or sk.get("category") or sp.CATEGORY
        for t in targets:
            p = places[t]
            row = {"skill": sk["name"], "target": t, "label": p["label"]}
            try:
                if not sk["name"]:
                    raise sp.SkillError("這個 skill 沒有可用的名稱")
                if p["where"] == "laptop":
                    r = sp.install(files, p["agent"], SKILL_HOME, sk["name"], cat, str(SKILL_BACKUPS), st["source"])
                    r["path"] = tilde_path(r["path"])
                else:
                    r = gate_skill_call("skill-install", {"agent": p["agent"], "name": sk["name"], "category": cat,
                                                          "source": st["source"][:500]},
                                        data=sp.pack(files), timeout=120)
                row.update(ok=True, path=r.get("path", ""), replaced=bool(r.get("replaced")))
                log(f"skill {sk['name']} -> {t} {r.get('path', '')}")
            except (sp.SkillError, GateError, OSError) as e:
                row.update(ok=False, error=str(e))
                log(f"skill {sk['name']} -> {t} failed: {e}")
            results.append(row)
    SKILL_CACHE.clear()
    return {"results": results}


def skills_remove(b: dict) -> dict:
    places = {p["id"]: p for p in skill_places()}
    p = places.get(str(b.get("target") or ""))
    if not p:
        raise sp.SkillError("不認識這個位置")
    name, cat = str(b.get("name") or ""), str(b.get("category") or "")
    if p["where"] == "laptop":
        r = sp.remove(p["agent"], SKILL_HOME, name, cat, str(SKILL_BACKUPS))
        r["backup"] = tilde_path(r["backup"])
    else:
        r = gate_skill_call("skill-remove", {"agent": p["agent"], "name": name, "category": cat})
    SKILL_CACHE.clear()
    log(f"skill removed {name} from {p['id']} (backup {r.get('backup', '')})")
    return {"ok": True, **r}


def token() -> str:
    p = DATA / "token"
    if not p.exists():
        DATA.mkdir(parents=True, exist_ok=True)
        p.write_text(secrets.token_urlsafe(24))
        os.chmod(p, 0o600)
    return p.read_text().strip()


# ------------------------------------------------------------------ storage

def projects() -> list:
    # Do not turn a read failure into an empty list on the next write.
    try:
        rows = json.loads((DATA / "projects.json").read_text("utf-8"))
    except FileNotFoundError:
        return []
    except (ValueError, OSError) as exc:
        raise ConfigError("無法讀取專案清單，請檢查 projects.json。") from exc
    if not isinstance(rows, list) or not all(isinstance(p, dict) and isinstance(p.get("id"), str) for p in rows):
        raise ConfigError("專案清單格式錯誤，請檢查 projects.json。")
    return rows


def save_projects(ps: list):
    write_json(DATA / "projects.json", ps)


def find_project(pid: str):
    for p in projects():
        if p["id"] == pid:
            return p
    return None


POLICY_CHANGED = "「要不要先問你」剛剛改過，看一下旁邊的提示再送出。"
# manual: ask about everything. auto: everyday actions go ahead. allow: everything a companion asks goes ahead.
POLICY_MODES = ("manual", "auto", "allow")


def squash(text):
    """Only the words: some final texts space the messages differently from the stream."""
    return "".join((text or "").split())


def thought_end(text, thought):
    """Where the reply starts in text, right after the words of thought. 0 when no reply is left after them.

    Counts characters the way Python does, one per code point; the page converts before it cuts."""
    words, i = squash(thought), 0
    if not words:
        return 0
    for n, ch in enumerate(text or ""):
        if ch.isspace():
            continue
        if ch != words[i]:
            return 0
        i += 1
        if i == len(words):
            return n + 1 if text[n + 1:].strip() else 0
    return 0


def fold_thought(text, thought, said, whole=None):
    """What a finished reply keeps of the words it said on the way. said is everything it streamed.

    whole says whether the final text repeats all of that or holds only its last words (Claude), when the
    adapter knows. A whole text starts with the thought: {"thought_end": n}. A reply alone stays whole, even
    when it begins with the same words, and the thought is kept apart: {"thought": words}. Otherwise a text
    that repeats the stream counts as whole, and one that repeats the thought anywhere is left as it is."""
    thought = (thought or "").strip()
    if not thought:
        return {}
    if whole is None and squash(text).startswith(squash(said)):
        whole = True
    if whole:
        end = thought_end(text, thought)
        return {"thought_end": end} if end else {}
    if whole is None and squash(thought) in squash(text):
        return {}
    return {"thought": thought} if squash(text) != squash(thought) else {}


def policy_local(project):
    # Older laptop projects have no host field. Remote Hermes has its own setting.
    return project.get("host", "local") == "local" and not project.get("ssh_target")


def remote_policy_scope(project, cfg):
    """Only a verified SSH destination can restore a saved remote choice."""
    host = hermes_remote(cfg, project)
    if not host:
        return None
    if is_host(project):
        caps = [s["ssh_approval"] for a in SSH_APPROVAL_AGENTS
                if (s := STATUS.get(a, {}).get("host")) and s.get("state") == "ok" and s.get("ssh_approval")]
        if not caps or any(c != caps[0] for c in caps):
            return None
        info, cwd = caps[0], project["path"]
    elif policy_local(project):
        cap = hermes_ssh_capability(project, cfg, hermes_profile(project, cfg))
        info, cwd = cap["capability"], cap["route"]["cwd"]
        if not cap["enabled"] or not cap["remote_revision"]:
            return None
    else:
        return None
    if ssh_approvals.supported(info):
        return dict(target=host["remote"], account=info["account"], binding=info["binding"], cwd=cwd)


def stored_policy(project):
    raw = project.get("approval_policy")
    if (isinstance(raw, dict) and raw.get("mode") in POLICY_MODES
            and isinstance(raw.get("revision"), str) and re.fullmatch("[0-9a-f]{32}", raw["revision"])):
        return raw
    return {"mode": "manual", "revision": "default-" + project["id"]}


def project_policy(project, cfg=None):
    raw = stored_policy(project)
    policy = dict(mode=raw["mode"] if policy_local(project) else "manual", revision=raw["revision"])
    if not native_hermes_project(project):
        scope = remote_policy_scope(project, cfg or load_config())
        if scope:
            # A stale confirmation or draft must not authorize a different account, pairing or mapped folder.
            key = json.dumps([raw["revision"], scope], sort_keys=True)
            policy["revision"] = hashlib.sha256(key.encode()).hexdigest()
            remote = raw.get("ssh_mode") if raw.get("scope") == scope else None
            policy["ssh"] = dict(scope, mode=remote if remote in POLICY_MODES else "manual")
            if is_host(project):
                policy["mode"] = policy["ssh"]["mode"]
    return policy


def policy_details(project, can_edit):
    # Don't probe worktree isolation (including Docker) to inspect chat policies.
    catalog = agents_payload(project, include_operations=False)
    policy = catalog["policy"]
    local = policy_local(project)
    rows = []

    def add(key, agent, name, item):
        info = item["approval"]
        state = item.get("state", "unknown")
        if not item.get("enabled", True) or (agent == "hermes" and not catalog["agents"]["hermes"]["enabled"]):
            state = "off"
        elif is_host(project) and agent != "hermes":
            state = (item.get("host") or {}).get("state", "unknown")
        eligible = (state == "ok" and info["enabled"] and
                    ((local and info["mode"] == "interactive") or ("ssh" in policy and info["mode"] == "ssh_interactive")))
        rows.append(dict(id=key, agent=agent, name=name, kind=item.get("kind"), mode=info["mode"],
                         protocol=info["protocol"], state=state, target=info.get("target") or "",
                         operations=AUTO_OPERATIONS.get(agent, ()) if eligible else ()))

    for key, item in catalog["agents"].items():
        if item.get("custom"):
            continue
        if key == "hermes" and native_hermes_project(project):
            if "native" in catalog["unbound_hermes"] or "native" in catalog["deleted_hermes"]:
                continue
            item = item["local"]
        label = item.get("nickname") or item["name"]
        if key == "hermes" and item["approval"].get("route"):
            route = item["approval"]["route"]
            label = (route["nickname"] or "Hermes") + " · Profile " + route["profile"]
        add(key, key, label, item)
    if local:
        for item in catalog["hermes_instances"]:
            add("hermes:" + item["id"], "hermes", item.get("nickname") or item.get("name") or item["id"], item)
    if is_local(project):
        custom, _ = custom_agents.registry(load_config()["custom_agents"])
        for key, item in custom.items():
            available = custom_agents.executable(item["command"], child_env()["PATH"])["available"]
            add(key, key, item["name"], dict(approval=approval_capabilities(key),
                                           enabled=item.get("enabled", True), state="ok" if available else "cli_missing"))
    return dict(project_id=project["id"], local=local, editable=can_edit and (local or "ssh" in policy),
                **policy, agents=rows)


def room(pid: str) -> Path:
    return DATA / "rooms" / pid


def messages(pid: str) -> list:
    f = room(pid) / "chat.jsonl"
    out = []
    if f.exists():
        with f.open(encoding="utf-8", newline="\n") as history:
            for line in history:
                try:
                    out.append(json.loads(line))
                except (ValueError, RecursionError):
                    continue
    return out


def append_message(pid: str, msg: dict):
    room(pid).mkdir(parents=True, exist_ok=True)
    with open(room(pid) / "chat.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps(msg, ensure_ascii=False) + "\n")


def state(pid: str) -> dict:
    st = read_json(room(pid) / "state.json", {})
    st.setdefault("sessions", {})
    st.setdefault("seen", {})
    return st


def save_state(pid: str, st: dict):
    write_json(room(pid) / "state.json", st)


def touch_project(pid: str):
    with LOCK:
        ps = projects()
        for p in ps:
            if p["id"] == pid:
                p["updated"] = now_ms()
        save_projects(ps)


# ------------------------------------------------------------------ live events

class EventSubscription(queue.Queue):
    def __init__(self):
        super().__init__(maxsize=5000)
        self.overflowed = threading.Event()


SUBS: dict = {}  # pid -> list[EventSubscription]

# Finished turns, for the Mac app's notifications / Dock badge / menu-bar menu (it polls /api/activity).
ACTIVITY: list = []
ACTIVITY_SEQ = 0
BOOT = secrets.token_hex(4)  # a restarted service starts counting again; the app notices by this


def snippet(text: str, n: int = 140) -> str:
    t = re.sub(r"```.*?```", " ", text or "", flags=re.S)
    t = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", t)
    t = re.sub(r"[*_`#>|]+", "", t)
    t = " ".join(t.split())
    return t[:n] + ("…" if len(t) > n else "")


def record_activity(pid: str, msg: dict):
    global ACTIVITY_SEQ
    pr = find_project(pid) or {}
    with LOCK:
        ACTIVITY_SEQ += 1
        ACTIVITY.append({"seq": ACTIVITY_SEQ, "pid": pid, "project": pr.get("name", ""), "agent": msg.get("agent"),
                         "error": bool(msg.get("error")), "stopped": bool(msg.get("stopped")),
                         "text": snippet(msg.get("text") or msg.get("error") or ""), "ms": msg.get("ms") or 0})
        del ACTIVITY[:-100]


def publish(pid: str, ev: dict):
    with LOCK:
        qs = list(SUBS.get(pid, []))
    for q in qs:
        try:
            q.put_nowait(ev)
        except queue.Full:
            # End just this stream. EventSource will subscribe again and receive
            # a fresh authoritative snapshot, including any outstanding approvals.
            q.overflowed.set()


def subscribe(pid: str) -> EventSubscription:
    q = EventSubscription()
    with LOCK:
        SUBS.setdefault(pid, []).append(q)
    return q


def unsubscribe(pid: str, q):
    with LOCK:
        if q in SUBS.get(pid, []):
            SUBS[pid].remove(q)


# ------------------------------------------------------------------ hand-over prompt

ENGLISH_REPLIES = ("[CoMons] The interface is in English. Use English for progress updates and the final reply "
                   "on this turn, even if the message, history or handoff uses another language. "
                   "Honor explicit requests from the user for another language or a translation.")


def who(m: dict) -> str:
    if m.get("role") == "user":
        if m.get("steps"):
            return "使用者（依序分派給 " + "、".join(x["name"] for x in m["steps"]) + "）"
        if m.get("agents"):
            return "使用者（對 " + "、".join(AGENTS[a]["name"] for a in m["agents"] if a in AGENTS) + " 說）"
        tgt = m.get("instance_name") or AGENTS.get(m.get("agent"), {}).get("name")
        return f"使用者（對 {tgt} 說）" if tgt else "使用者"
    return m.get("instance_name") or AGENTS.get(m.get("agent"), {}).get("name", m.get("agent", "agent"))


def render_history(msgs: list, budget: int, per_msg: int, root: str = "") -> str:
    blocks = []
    used = 0
    for m in reversed(msgs):
        # The plan supplies scoped requirements and inserted jobs explicitly.
        # Preserve the original message offsets used by the session cursor.
        if m.get("scope") == "step" or m.get("action") in ("insert", "stash", "reassign", "auto_takeover", "auto_resume"):
            continue
        text = m.get("text") or ""
        if m.get("error"):
            text = (text + "\n" if text else "") + f"（這一輪出錯：{m['error']}）"
        if m.get("files"):
            text = (text + "\n" if text else "") + att.history_note(m["files"], root)
        if len(text) > per_msg:
            text = text[:per_msg] + "\n…（後面省略）"
        block = f"### {who(m)}\n{text}"
        if used + len(block) > budget and blocks:
            blocks.append("…（更早的對話省略）")
            break
        blocks.append(block)
        used += len(block)
    return "\n\n".join(reversed(blocks))


CARRY_ON = "接續剛才中斷的任務。先確認現有檔案與已完成的操作，避免重做。"


def build_prompt(project: dict, agent: str, msgs: list, st: dict, user_text: str, cfg: dict, fresh: bool,
                 folder_note: str | None = None, automatic: bool = False, instance_key="", instance_name="",
                 analysis=False, worktree=False, direct=False, english_replies=False, notes=()) -> str:
    name = instance_name or AGENTS[agent]["name"]
    others = "、".join(AGENTS[a]["name"] for a in ORDER if a != agent)
    if agent == "hermes" and instance_name:
        others += "、其他 Hermes 實例"
    # The last message is the current request, or the previous agent's output which
    # is supplied explicitly in the work order/review prompt.
    prior = msgs[:-1]
    mine = next((m for m in reversed(prior) if m.get("role") == "agent" and
                 ("hermes:" + m["instance"] if m.get("instance") else m.get("agent")) == (instance_key or agent)), {})
    if mine.get("closed") and not user_text.startswith(CARRY_ON):
        user_text = "（你上一次的工作因為程式關閉而中斷，還沒做完。動手前先確認檔案現況。）\n\n" + user_text
    missed = st.get("unread", {}).get(instance_key or agent) or []
    missed = [m for m in prior if m.get("id") in missed]
    if missed and not analysis:
        user_text = ("（你上次還沒讀到這些補充就停下來了，這次一起處理。）\n"
                     + "\n".join("- " + (m.get("text") or "請看附件。")
                                 + ("\n" + att.history_note(m["files"], project["path"]) if m.get("files") else "")
                                 for m in missed) + "\n\n" + user_text)
    # The interface can change mid-session. Keep the current preference after
    # all history, handoff instructions and reminders, outside the saved message.
    if not fresh and not analysis:
        user_text += "\n\n" + TURN_REMINDER
    user_text += "\n\n" + (ENGLISH_REPLIES if english_replies else "請用使用者的語言回覆。")
    remember = folder_notes.told(notes, None if fresh or analysis else st.get("notes", {}).get(instance_key or agent, ""))
    if analysis:
        history = render_history(prior, cfg["context_chars"], cfg["per_message_chars"], project["path"])
        instruction = ("你是本輪唯一的寫入者，請直接修改這個專案。" if direct else
                       "請在你目前的工作目錄依需求改檔，服務會保存差異供使用者審查。" if worktree
                       else "請在專案資料夾唯讀分析。")
        if worktree:
            instruction += ("若有改檔且使用者沒有指定回覆格式，請在最後回覆開頭用一到三個短句條列實際完成的改動，"
                            "每項用動詞開頭，以使用者看得懂的方式說明效果。測試、限制和後續建議請另外寫。")
        return (f"你是 {name}，{instruction}請獨立作答。\n"
                + (remember + "\n\n" if remember else "")
                + (f"【之前的對話紀錄】\n{history}\n\n" if history else "")
                + "【本次問題】\n" + user_text)
    parts = []
    if fresh:
        folder = folder_note or (
            f"專案資料夾：{project['path']}（你的工作目錄）。可以讀寫這個資料夾裡的檔案；"
            "刪除檔案、安裝套件、對外發送或付費之前，先問使用者。\n")
        parts.append(
            "【CoMons 協作說明】\n"
            f"你正在 CoMons 裡工作。使用者在同一段對話中可以隨時改叫 Claude、Hermes、Antigravity 或 Codex 接手，這一輪輪到你（{name}）。\n"
            + folder +
            f"對話紀錄裡 {others} 說的話與做的事是他們的，不是你的；需要時可直接看專案資料夾裡的實際檔案確認。\n"
            "要給使用者看圖片時，把圖存在專案資料夾裡，用 Markdown 圖片語法 ![說明](圖片完整路徑)，CoMons 會直接顯示。\n"
            + WORK_STANDARD)
    if remember:
        parts.append(remember)
    if fresh:
        history = prior
    else:
        history = prior[st["seen"].get(instance_key or agent, 0):]
    if history:
        if not fresh and instance_name:
            parts.append(f"本輪接手的是「{instance_name}」。以下紀錄會標示每位發言者，其他 Hermes 的回覆屬於各自的實例。")
        title = "【之前的對話紀錄】" if fresh else "【你上次回覆之後，房間裡的新對話】"
        parts.append(title + "\n" + render_history(history, cfg["context_chars"], cfg["per_message_chars"],
                                                    project["path"]))
    if parts:
        parts.append(("【CoMons 自動交接】\n" if automatic else "【使用者現在對你說】\n") + user_text)
        return "\n\n".join(parts)
    return user_text


# ------------------------------------------------------------------ turns

RUNNING: dict = {}  # run_id -> Turn
PAUSED: dict = {}  # explicit pauses, blocked handoffs and work a restart cut off; never restart a writer on service startup
QUITTING = threading.Event()  # what stops from here on was not the person's decision
STOP_GRACE_SECONDS = 3
RESET_MARGIN_SECONDS = 60  # clocks differ, and a quota may come back a moment after the minute it names
QUIT_SECONDS = 3.5  # the Mac app gives the service four seconds
RESUME_RETRY_MS = 5 * 60_000
RESUME_TRIES = 12
FILES_ONLY_GRACE_SECONDS = 12  # Longer than hermes_gateway.py waits for an edit that is being written.


def project_turns(pid):
    with LOCK:
        return sorted((t for t in RUNNING.values() if t.pid == pid), key=lambda t: bool(t.assisting))


def live_state(pid):
    runs = [turn.snapshot() for turn in project_turns(pid)]
    paused = PAUSED.get(pid)
    return {"runs": runs, "running": runs[0] if runs else None, "teams": team_state(pid),
            "paused": paused.snapshot() if paused and not runs else None,
            "next_prompt": None if runs or paused else shown_guess(pid)}


TEAM_WAITS: dict = {}  # pid -> (version of meetings.json, its open decision), so polling does not read every team again


def team_waiting(pid):
    """A team's open decision. Its last reply was already announced, so only the reminders are left to say."""
    try:
        version = (room(pid) / "meetings.json").stat().st_mtime_ns
    except OSError:
        return None
    known = TEAM_WAITS.get(pid)
    if known and known[0] == version:
        return known[1]
    with LOCK:
        task = next(iter(team_state(pid)["tasks"][-1:]), None)
    found = None
    if task and task["status"] == "decision":
        members = task["members"]
        lead = next((k for k in members if members[k]["pm"]), next(iter(members)))
        asked = next((e["ts"] for e in reversed(task["events"]) if e["kind"] == "decision_needed"), now_ms())
        found = {"id": f"{task['id']}-{asked}", "agent": lead.partition(":")[0], "name": members[lead]["name"],
                 "kind": "team", "target": "", "asked": asked, "said": True}
    TEAM_WAITS[pid] = (version, found)
    return found


def waiting_list(pid):
    """Everyone in this folder who waits for the person: a card nobody has pressed, or a team's open decision."""
    found = []
    for turn in project_turns(pid):
        card = turn.approvals.waiting() if turn.approvals else None
        if card:
            found.append({"id": card["approval_id"], "agent": turn.agent,
                          "name": turn.identity.get("instance_name") or AGENTS[turn.agent]["name"],
                          "kind": card["operation_type"], "target": card.get("target", ""),
                          "asked": card["created_at"], "said": False})
    team = team_waiting(pid)
    return found + ([team] if team else [])


def stuck_list(pid):
    """Everyone in this folder who keeps failing at the same thing. They go on by themselves, so nothing is asked."""
    return [{"id": turn.run_id + "-stuck", "name": turn.identity.get("instance_name") or AGENTS[turn.agent]["name"], "kind": "stuck"}
            for turn in project_turns(pid) if turn.agent in AGENTS and turn.acc and turn.acc.checked.stuck]


def waiting_agent(pid):
    return next((w["agent"] for w in waiting_list(pid)), None)


def activity_state(pid):
    turns = project_turns(pid)
    return {"running": turns[0].agent if turns else None, "started": turns[0].started if turns else None,
            "running_agents": [t.agent for t in turns],
            # The Mac app stays awake for these. A question left open must not keep it awake all night.
            "busy": any(not (t.approvals and t.approvals.waiters) for t in turns)}


GUESSES: dict = {}  # pid -> {"guess": the process that is thinking, or None, "after": message id, "text": grey text}


def drop_guess(pid, wait=True):
    """Whatever was guessed for this folder is out of date. Its process may still hold the session for a moment."""
    with LOCK:
        entry = GUESSES.pop(pid, None)
    if entry and entry["guess"]:
        entry["guess"].cancelled.set()
        if wait:
            entry["guess"].gone.wait(next_prompt.LEAVE_SECONDS + 2)


def shown_guess(pid):
    entry = GUESSES.get(pid)
    return {"after": entry["after"], "text": entry["text"]} if entry and entry["text"] else None


def child_env() -> dict:
    env = {k: v for k, v in os.environ.items()
           if not (k.startswith("CLAUDE") or k.startswith("ANTHROPIC_") or k.startswith("AGENTROOM_"))}
    path = env.get("PATH", "").split(":")
    env["PATH"] = ":".join(dict.fromkeys(EXTRA_PATH + [p for p in path if p]))
    env.setdefault("LANG", "en_US.UTF-8")
    env["NO_COLOR"] = "1"
    env["TERM"] = "dumb"
    return env


class Turn:
    def __init__(self, project: dict, agent: str, text: str, files: list | None = None, phase="", assignment="", instance=None, target_profile=None, custom=None):
        self.project = project
        self.worktree = False
        self.checkout = {}
        self.direct_write = False
        self.cwd = project["path"]
        self.lease_fd = None
        self.pid = project["id"]
        self.agent = agent
        self.custom = custom
        self.instance = instance
        self.key = "hermes:" + instance["id"] if instance else agent
        self.identity = {}
        if instance:
            self.identity = {"instance": instance["id"], "instance_name": "Hermes · " + (instance.get("name") or instance["id"])}
        if self.custom:
            self.identity = {"instance_name": self.custom["name"]}
        self.text = text
        self.english_replies = False
        self.files = files or []
        self.phase = phase
        self.handoff_from = ""
        self.assignment = assignment
        self.started = now_ms()
        self.proc = None
        self.stop_worker = None
        self.stop_deadline = None
        self.finished = threading.Event()
        self.approvals = None
        self.auto_revision = None
        self.launch_granted = False
        self.files_only = False
        self.receipt_file = None
        self.live_text = ""
        self.live_thought_end = 0  # live_text[:live_thought_end] is what it said on the way
        self.acc = None  # the accumulator of the attempt that is streaming now
        self.notes = []  # what the person wants remembered here, as this run was told
        self.tools = []
        self.user_msg = None
        self.run_id = uuid.uuid4().hex[:16]
        self.shared_history = None  # shared send-time snapshot for independent, fresh sessions
        self.steps = []  # one message split between several agents, in order (see step_turn)
        self.task = None
        self.assisting = None
        self.replacement = None
        self.correction = None
        self.pause_requested = False
        self.confirmed_stopped = False  # the other computer said that nothing of this run is left
        self.live_message = None
        self.unread = []  # added messages Codex accepted, until it says that the model has them
        self.inputs_read = None  # what it has read so far. Stays None with a version that does not say.
        self.guess = None
        self.step = 0
        self.team_item = None
        self.team_files = None
        self.allow_handoff = False
        self.results = []  # (name, reply) of the steps before this one
        self.folder_missing = False  # the project folder never showed up on the host
        self.cfg = load_config()
        self.host = is_host(project)  # the folder is on the host: every agent runs there
        if agent in ("claude", "codex"):
            ac = self.cfg["agents"][agent]
            ac.update(reasoning_controls(agent, ac, self.host))
        self.remote = hermes_remote(self.cfg, project) if not instance and (agent == "hermes" or self.host) else None
        if self.host and agent in SSH_APPROVAL_AGENTS and agent != "hermes":
            self.ssh_capability = ssh_capability(agent, project, self.remote)
        if agent == "hermes" and not instance and not self.remote and not self.host:
            self.identity = {"instance_name": "Hermes"}
        if self.remote and not self.host:
            self.identity["remote_target"] = self.remote.get("remote", "")  # it works on another computer than the folder
        self.profile = hermes_profile(project, self.cfg) if agent == "hermes" and not instance else ""
        self.gateway = None
        if agent == "hermes" and not self.remote and not self.host:
            native = self.cfg["agents"]["hermes"].get("native_gateway") or NATIVE_GATEWAY
            self.gateway = instance or ({**native, "profile": self.profile} if native else None)
        active_profile = REMOTE_HERMES.get("active_profile") or "default"
        if self.remote and agent == "hermes" and target_profile and target_profile != (self.profile or active_profile):
            self.profile = target_profile
        if self.remote and agent == "hermes" and self.profile == active_profile:
            self.profile = ""
        self.nickname_key = ("instance:" + instance["id"] if instance else remote_hermes_key(self.cfg, self.profile)
                             if self.remote else "native") if agent == "hermes" else ""
        self.calls = hermes_names(self.cfg, self.project)
        # A local step can outlive a disconnect or profile switch. Bind both
        # @Hermes and the named remote profiles when the step starts.
        self.mixed_routes = {}
        if not self.host and hermes_remote(self.cfg, project):
            profiles = {key: name if name != active_profile else "" for key, item, name in self.calls.values() if not item}
            profiles[None] = hermes_profile(project, self.cfg)
            self.mixed_routes = {key: hermes_ssh_capability(project, self.cfg, profile)["remote_revision"]
                                 for key, profile in profiles.items()}
        for name, (key, _, _) in self.calls.items():
            if key == self.nickname_key:
                self.identity["instance_name"] = name
        self.caller = None
        self.hops = 0
        self.limit = self.cfg["handoff_limit"]
        self.configured = {}
        self.session_route = self.profile + "|" if self.profile else ""
        if instance:
            self.session_route = json.dumps([instance.get(k, "") for k in
                                             ("container", "volume", "python", "home", "profile")] + ["", ""])
        if self.host:
            self.remote_path = project["path"]
        else:
            self.remote_path = map_path(project["path"], self.cfg) if self.remote else None
        if agent == "hermes" and (self.host or self.remote):
            self.ssh_capability = hermes_ssh_capability(project, self.cfg, self.profile)
            self.session_route = json.dumps(["ssh", self.nickname_key, self.ssh_capability["route"]["cwd"],
                                             (self.ssh_capability["capability"] or {}).get("binding")])

    @property
    def parallel(self):
        return self.shared_history is not None

    @property
    def stopped(self):
        return self.stop_deadline is not None

    @property
    def controlled(self):
        return (self.host or bool(self.remote)) and self.agent in SSH_APPROVAL_AGENTS

    def can_reconnect(self, acc):
        return (acc.unsent and not self.stopped and not self.worktree and not self.direct_write
                and not (self.approvals and self.approvals.records))

    def ssh_current(self):
        project, cfg = find_project(self.pid), load_config()
        if not project or is_host(project) != self.host or not cfg["agents"][self.agent].get("enabled", True):
            return False
        if self.parallel:
            current = ssh_group_info(project, cfg)
            return current["remote_revision"] == self.ssh_capability["remote_revision"]
        if self.agent == "hermes":
            current = hermes_ssh_capability(project, cfg, self.profile)
        else:
            current = ssh_capability(self.agent, project, hermes_remote(cfg, project))
        return current["enabled"] and current["remote_revision"] == self.approval()["remote_revision"]

    def approval(self):
        if self.controlled:
            return self.ssh_capability
        return approval_capabilities(self.agent, remote=self.host or bool(self.remote), parallel=self.parallel,
                                     hermes_gateway=bool(self.gateway), handoff=bool(self.phase),
                                     writer="worktree" if self.worktree else "direct" if self.direct_write else None)

    def capture_policy(self, policy):
        mode = policy.get("ssh", {}).get("mode", "manual") if self.controlled else policy["mode"]
        if mode != "manual" and not self.parallel:
            self.auto_revision = policy["revision"]

    def active_policy(self):
        # Called under LOCK, immediately before settling each request.
        # Re-read the persisted revision so turning auto off then back on cannot
        # re-enable an old run, even when it hands off to a different agent.
        if not self.auto_revision or self.parallel or self.stopped or self.custom:
            return None
        try:
            if self.controlled and not self.ssh_current():
                return None
            if self.team_item:
                ask = next(iter(team_state(self.pid)["tasks"][-1:]), {}).get("ask", {})
                return ask if ask.get("mode") != "manual" and ask.get("revision") == self.auto_revision else None
            current = find_project(self.pid)
            if not current or current.get("path") != self.project["path"] or is_host(current) != self.host:
                return None
            policy = project_policy(current)
            if policy["revision"] != self.auto_revision:
                return None
            if self.controlled:
                if not policy.get("ssh"):
                    return None
                policy["mode"] = policy["ssh"]["mode"]
            elif not policy_local(current):
                return None
            if policy["mode"] != "manual":
                return policy
        except ConfigError:
            return None

    def new_inbox(self, capability):
        inbox = RunApprovals(self.pid, self.run_id, self.agent, self.key, self.cwd,
                             capability["decisions"], self.approval_event, LOCK,
                             policy=self.active_policy if capability["interactive"] else None)
        inbox.context["request_id"] = self.user_msg["id"]
        if self.controlled:
            info = capability["capability"]
            inbox.context.update(remote_target=capability["target"], remote_name=HN(), remote_account=info["account"],
                                 remote_binding=info["binding"], project_root=self.project["path"])
        if self.phase:
            inbox.context.update(phase=self.phase, hops=self.hops, handoff_from=self.handoff_from)
        if self.agent == "hermes":
            inbox.context.update(instance_name=self.identity.get("instance_name", "Hermes"),
                                 instance_kind="Docker" if self.gateway and not self.gateway.get("python") else "原生")
            if self.controlled:
                route = capability["route"]
                inbox.context.update(cwd=self.cwd if self.worktree else route["cwd"],
                                     project_root=route["cwd"], profile=route["profile"],
                                     instance_kind="SSH", nickname_key=self.nickname_key,
                                     local_project=self.project["path"] if not self.host else "",
                                     scratch=bool(route["scratch_id"]))
        self.approvals = inbox
        if self.task and self.agent == "codex" and not self.controlled and not self.parallel:
            inbox.take_steer = self.take_steer
            inbox.input_read = self.input_read
        if self.guesses_next():
            inbox.linger = self.keep_for_guess
        return inbox

    def guesses_next(self):
        """Only a plain chat with one companion on this computer. A plan already says what comes next."""
        return bool(self.agent in ("claude", "codex") and self.task and not (
            self.controlled or self.parallel or self.steps or self.phase or self.assisting or self.team_item)
            and self.cfg.get("suggest_next") is not False)

    def keep_for_guess(self, proc, rest, thread=None, turn=None):
        """The reply is complete, and this turn ends as if its process had. See next_prompt.py."""
        if self.agent == "codex":
            self.guess = next_prompt.Guess(proc, next_prompt.codex_guess, rest=rest,
                                           ask=next_prompt.codex_frame(thread, turn))
        else:
            self.guess = next_prompt.Guess(proc, next_prompt.claude_guess, rest=rest)
        threading.Thread(target=self.offer_guess, daemon=True).start()

    def offer_guess(self):
        """Runs beside everything else. A guess shows only while the reply it follows is still the last word."""
        text = self.guess.collect()
        self.finished.wait()
        with LOCK:
            entry = GUESSES.get(self.pid)
            if not entry or entry["guess"] is not self.guess:
                return
            last = next(iter(messages(self.pid)[-1:]), {})
            if not text or self.guess.cancelled.is_set() or last.get("id") != entry["after"] or project_turns(self.pid) or self.pid in PAUSED:
                GUESSES.pop(self.pid)
                return
            entry.update(guess=None, text=text)
            publish(self.pid, {"type": "next_prompt", "next_prompt": shown_guess(self.pid)})

    def input_read(self, item_id, client_id, text):
        """Codex reports every message once the model gets it: first the request, then each added one."""
        with LOCK:
            self.inputs_read = self.inputs_read or {}
            if item_id in self.inputs_read:
                return  # started and completed are the same message
            self.inputs_read[item_id] = (client_id, text)
            waiting = len(self.unread)
            self.unread = [update for update in self.unread if not self.has_read(update)]
            if len(self.unread) == waiting and waiting and len(self.inputs_read) > 1 and not client_id:
                self.unread.pop(0)  # A version that words it differently. They are read in the order they were sent.

    def has_read(self, update):
        for item_id, (client_id, text) in (self.inputs_read or {}).items():
            if client_id == update.message["id"] or (not client_id and text == update.prompt):
                self.inputs_read[item_id] = (None, None)  # one report covers one message
                return True
        return False

    def take_steer(self):
        with LOCK:
            update = self.correction
            if not update or update.sent or self.stopped:
                return None
            update.sent = True

            def acknowledged(ok, unsupported=False):
                with LOCK:
                    if self.correction is not update:
                        return
                    if ok and not self.stopped:
                        append_message(self.pid, update.message)
                        self.task.plan.remember(update.message)
                        self.files = self.files + update.message.get("files", [])
                        update.accepted = True
                        if not self.has_read(update):
                            self.unread.append(update)
                    elif unsupported and not self.stopped:
                        # The peer explicitly rejected the method. Never replay
                        # an unacknowledged instruction on a transport error.
                        self.correction = None
                        self.replacement = update.order
                        self.stop(replacing=True)
                        update.accepted = True
                    elif update.from_queue and not self.stopped:
                        self.task.queue = update.from_queue
                    self.correction = None
                    update.done.set()
                    if ok and update.accepted:
                        self.task.update_helpers(update.prompt)
                    task_sync(self.pid)
            return update.message["id"], update.prompt, acknowledged

    def approve_launch(self, capability, execution_cwd):
        """Wait only on this worker, without the room lock or an open CLI."""
        mode = capability["mode"]
        directory = os.stat(self.cwd)
        with LOCK:
            if self.stopped:
                return False
            inbox = self.new_inbox(capability)
            fields = self.launch_preview(execution_cwd)
            aid, future = inbox.request(self.identity.get("instance_name") or AGENTS[self.agent]["name"],
                                        mode, fields, "", scope="turn", require_confirmation=True)
        try:
            decision = future.result()
        except CancelledError:
            return False
        if decision == "allow_run":
            # The user may have moved the folder or switched revisions while the
            # card was open. Do not transfer the decision to a different target.
            if not os.path.samestat(directory, os.stat(self.cwd)):
                raise wt.ReviewError("等你同意的時候，內容換過了，所以先停下來。請再送一次。")
            if self.worktree:
                wt.check_writer(DATA, self.project["path"], self.run_id, self.checkout["base"])
            elif self.direct_write and wt.repository(self.cwd)["committed"]:
                raise wt.ReviewError("等你同意的時候，這個資料夾存過一份了。請改成「各做一版」再送一次。")
        with LOCK:
            if self.stopped or inbox.closed:
                return False
            # Consume the grant here. It can never answer a later tool request.
            inbox.delivered(aid)
            inbox.close()
            return decision == "allow_run"

    def launch_preview(self, execution_cwd=None):
        fields = {"task": self.assignment or self.text, "cwd": execution_cwd or self.cwd}
        if self.files:
            fields["attachments"] = [item["name"] for item in self.files]
        if self.worktree:
            fields.update(base=self.checkout["base"], target=self.checkout["target"])
            if self.checkout.get("source"):
                fields["source_commit"] = self.checkout["source_commit"]
        return fields

    def snapshot(self):
        live = {}
        if self.task:
            live = {"assisting": bool(self.assisting), "recipient": self.nickname_key or self.agent,
                    "live": self.task.snapshot(), "switching": bool(self.replacement or self.correction or self.stopped),
                    "stopping": self.stopped}
        return {**self.identity, **live, "approvals": self.approvals.snapshot() if self.approvals else [],
                "approval": self.approval(), "auto_revision": self.auto_revision,
                "readonly": self.parallel and not (self.worktree or self.direct_write),
                "step": self.step_info(), "run_id": self.run_id, "team": bool(self.team_item), "analysis": self.parallel and not self.steps and not self.team_item and not self.task, "worktree": self.worktree, "direct_writer": self.direct_write, "hops": self.hops, "limit": self.limit, "request_id": self.user_msg["id"], "agent": self.agent, "profile": self.profile, "phase": self.phase, "text": self.live_text, "thought_end": self.live_thought_end, "tools": list(self.tools),
                "stuck": self.acc.checked.stuck if self.acc else 0,
                "started": self.started, "user_id": self.user_msg["id"] if self.user_msg else None}

    @property
    def may_call(self):
        """The user already said who does what, so an assigned step never brings in anyone else."""
        return self.allow_handoff and not (self.team_item or self.parallel or self.steps) and self.hops < self.limit

    def step_info(self):
        if not self.steps:
            return None
        step = self.steps[self.step]
        return {"index": self.step, "count": len(self.steps), "text": step["text"], "readonly": step["readonly"]}

    def approval_event(self, kind, record):
        if self.team_files and kind == "approval_requested":
            self.team_files.requested(record)
        receipt = {**self.identity, "run_id": self.run_id, "agent": self.agent,
                   "request_id": self.user_msg["id"], "approvals": [approval_summary(a) for a in self.approvals.snapshot()]}
        if self.phase:
            receipt.update(phase=self.phase, hops=self.hops)
        if self.steps:
            receipt["step"] = self.step_info()
        try:
            path = room(self.pid) / ("approval-" + self.run_id + ".json")
            # Lock the replacement before publishing it. Recovery can only claim
            # an unlocked current inode, even when another service shares DATA.
            tmp = path.with_suffix(".json.tmp")
            stream = tmp.open("w", encoding="utf-8")
            try:
                fcntl.flock(stream, fcntl.LOCK_EX)
                json.dump(receipt, stream, ensure_ascii=False)
                stream.flush()
                tmp.replace(path)
            except BaseException:
                stream.close()
                tmp.unlink(missing_ok=True)
                raise
            if self.receipt_file:
                self.receipt_file.close()
            self.receipt_file = stream
        except OSError:
            if kind != "approval_cancelled":
                raise
            log(f"turn {self.run_id}: could not update interrupted-run receipt")
        if kind in ("approval_requested", "approval_responding"):
            # It wants to act: what it said before was on the way, and its next words start a new paragraph.
            self.mark_thought()
            if self.acc:
                self.acc.need_sep = True
        publish(self.pid, {"type": kind, "run_id": self.run_id, "approval": record, "thought_end": self.live_thought_end})

    def new_acc(self):
        if self.acc and self.acc.checked.stuck:
            self.emit_stuck(0)  # a new attempt starts with a clean slate
        self.acc = Acc(self.emit_text, self.emit_tool, self.mark_thought)
        if self.worktree and not self.host:
            self.acc.test_snapshot = lambda: wt.test_tree(self.cwd)
        self.acc.checked.on_stuck = self.emit_stuck
        return self.acc

    def emit_stuck(self, times):
        with LOCK:
            publish(self.pid, {"type": "stuck", "run_id": self.run_id, "times": times})

    def mark_thought(self):
        """Everything it said so far was on the way. Its next words start a new message."""
        with LOCK:
            if self.live_text.strip():
                self.live_thought_end = len(self.live_text)

    def emit_text(self, s):
        with LOCK:
            self.live_text += s
            publish(self.pid, {"type": "delta", "run_id": self.run_id, "text": s, "thought_end": self.live_thought_end})

    def emit_tool(self, t):
        if self.team_files and not t.get("error") and t["name"] in ("Edit", "Write", "修改檔案"):
            self.team_files.capture(t.get("detail"), done=True)
        if self.controlled:
            t = {**t, "detail": ""}
        if self.remote and not self.host and t.get("detail"):
            t = {**t, "detail": to_local(t["detail"], self.cfg)}
        with LOCK:
            if self.live_text.strip() and t["name"] != "同步":  # a sync notice is CoMons's own, not a step of the agent
                self.live_thought_end = len(self.live_text)  # what it said before this step was on the way
            self.tools.append(t)
            publish(self.pid, {"type": "tool", "run_id": self.run_id, "tool": t, "thought_end": self.live_thought_end})

    def wait_sync(self, toward: str):
        """Wait until Resilio has made the laptop's and the host's copies of the project identical."""
        limit = int(self.cfg.get("sync_wait_seconds", 90))
        t0 = time.time()
        announced = False
        while not self.stopped:
            here = fingerprint(self.project["path"])
            there = remote_fingerprint(self.cfg, self.remote_path)
            if there is None:
                self.emit_tool({"name": "同步", "detail": f"查不到 {HN()} 上這個資料夾的狀態，直接繼續", "error": True})
                return
            if there.get("missing"):
                if time.time() - t0 > limit:
                    self.folder_missing = True
                    self.emit_tool({"name": "同步", "error": True, "detail": f"等了 {limit} 秒，{HN()} 上還沒有這個資料夾"})
                    return
                if not announced:
                    self.emit_tool({"name": "同步", "detail": f"新資料夾，等 Resilio 建到 {HN()} 上…"})
                    announced = True
                time.sleep(3)
                continue
            if here["digest"] == there["digest"]:
                if announced:
                    self.emit_tool({"name": "同步", "detail": f"已同步{toward}（{int(time.time() - t0)} 秒）"})
                return
            if time.time() - t0 > limit:
                self.emit_tool({"name": "同步", "error": True,
                                "detail": f"等了 {limit} 秒還沒同步完{toward}（{LN()} {here['count']} 檔 / {HN()} {there['count']} 檔），可能有檔案是舊的"})
                return
            if not announced:
                self.emit_tool({"name": "同步", "detail": f"等 Resilio 同步{toward}…"})
                announced = True
            time.sleep(2)

    def stop(self, *, replacing=False):
        with LOCK:
            if not replacing and not QUITTING.is_set():  # Closing the app is not a decision to drop the task.
                self.replacement = None
                if self.task and not self.assisting:
                    self.task.cancel()
            if self.correction:
                if self.correction.from_queue:
                    self.task.discard(self.correction.from_queue, "分工已停止，排隊訊息沒有送出。")
                self.correction.done.set()
                self.correction = None
            if self.stop_deadline is None:
                self.stop_deadline = time.monotonic() + (FILES_ONLY_GRACE_SECONDS if self.files_only else STOP_GRACE_SECONDS)
            if self.approvals:
                self.approvals.close("cancelled")
        p = self.proc
        if p and self.stop_worker is None and (self.custom or p.poll() is None):
            # Let the bridge close the live gateway or remove its per-turn Docker
            # container before run_chain snapshots the checkout.
            if self.parallel and self.instance and self.instance.get("kind") == "Docker":
                try:
                    p.terminate()
                except ProcessLookupError:
                    pass
                return
            # A files-only Hermes turn runs in the gateway. Its bridge has to withdraw it there.
            abrupt = self.parallel and not self.files_only
            try:
                # Local RPC drivers send their native cancellation. The watchdog still
                # reaps an unresponsive process group after the stop deadline.
                if not self.controlled and (self.agent not in ("codex", "gemini") or self.parallel or self.host or self.custom):
                    os.killpg(p.pid, signal.SIGKILL if abrupt else signal.SIGTERM)
            except ProcessLookupError:
                return
            except PermissionError:
                pass  # macOS says this, not "no such process", when the group is already exiting
            if not abrupt or self.controlled:
                self.stop_worker = threading.Thread(target=self.finish_stop, args=(p,), daemon=True)
                self.stop_worker.start()

    def finish_stop(self, proc):
        try:
            while True:
                if proc.poll() is not None and not self.custom:
                    return
                # A custom CLI can exit before its children finish cleaning up.
                os.killpg(proc.pid, 0)
                remaining = self.stop_deadline - time.monotonic()
                if remaining <= 0:
                    os.killpg(proc.pid, signal.SIGKILL)
                    return
                time.sleep(min(0.05, remaining))
        except (ProcessLookupError, PermissionError):
            return

    def run_once(self, cfg: dict, fresh: bool):
        env = child_env()
        user_text = self.text or "（使用者沒有寫字，只附了檔案，請看附件。）"
        if self.text and not self.custom and not self.phase and not self.instance and not self.parallel:
            user_text = skill_directive(self.agent, self.project, self.text)
        if self.files:
            visible = not (self.remote and not self.remote_path)
            user_text += "\n\n" + att.prompt_note(self.files, self.project["path"], self.agent, visible)
        if self.custom:
            # A custom CLI expects the user's original text on stdin.
            if self.english_replies:
                env["AGENTROOM_REPLY_LANGUAGE"] = "en"
            argv = [self.custom["command"], *self.custom["args"]]
            return self.run_process(argv, user_text, user_text, None, env)

        self.notes = folder_notes.load(room(self.pid))
        msgs = [] if self.team_item else self.shared_history if self.parallel else messages(self.pid)
        st = state(self.pid)
        session = None if fresh else st["sessions"].get(self.key)
        if self.agent == "hermes":
            if self.remote:
                remote = hermes_models(cfg["agents"]["hermes"], env)
                prof = self.profile or remote.get("active_profile")
                record = next((p for p in remote.get("profiles", []) if p["name"] == prof), None)
                self.configured = ({"model": record["model"], "provider": record.get("provider", "")} if record and record.get("model")
                                   else {"model": remote["default_model"], "provider": remote.get("default_provider", "")}
                                   if remote.get("default_model") and not self.profile else {})
                if self.configured and prof:
                    self.configured["profile"] = prof
            else:
                self.configured = hermes_instances.configured_route(self.gateway or {"profile": self.profile})
            previous = st.get("hermes_defaults", {}).get(self.key)
            if session and self.configured and previous is None:
                # Rooms created before model tracking still have the CLI-reported model on replies.
                last = next((m for m in reversed(msgs) if m.get("role") == "agent" and m.get("agent") == "hermes"
                             and m.get("instance") == (self.instance or {}).get("id") and m.get("model")), {})
                if last and last["model"] != self.configured.get("model"):
                    session = None
            if session and self.configured and previous and self.configured != previous:
                session = None
        want = self.session_route
        if session and self.agent == "hermes" and st.get("session_models", {}).get(self.key, "") != want:
            log(f"turn {self.pid} hermes: profile/model changed to {want or 'default'}, starting a new Hermes session")
            session = None
        if session and self.agent == "codex":
            # A resumed Codex thread inherits old overrides when a flag is omitted.
            ac = cfg["agents"]["codex"]
            previous = st.get("codex_overrides") or {}
            if any(previous.get(key) and not ac.get(key) for key in ("model", "effort")):
                session = None
        if self.phase and not cfg["agents"][self.agent].get("enabled", True):
            acc = self.new_acc()
            acc.error = f"{AGENTS[self.agent]['name']} 已在設定中關閉，自動交接已停止。"
            return acc, session, []
        if self.may_call:
            handles = ["@" + AGENTS[a]["name"] for a in ORDER if a != self.agent and cfg["agents"][a].get("enabled", True)]
            handles += ["@" + name for name, (key, _, _) in self.calls.items() if key != self.nickname_key]
            if handles:
                user_text += ("\n\n【CoMons 點名】這個專案可以呼叫：" + "、".join(handles) +
                              "。若本次使用者請你協作，可以在最終答覆第一行單獨寫 @對象，下一行寫明要交辦的工作。"
                              "CoMons 會交給對方，再將結果交回你。普通提及、引文和工具輸出不會派工。")
        if self.host or self.remote:
            acc = self.new_acc()
            if self.agent in HOST_LOGIN:
                ns = host_status().get(self.agent, {}).get("state")
                if ns != "ok":  # maybe logged in since the last check
                    ns = host_status(force=True).get(self.agent, {}).get("state")
                if ns != "ok":
                    acc.error = (HOST_LOGIN[self.agent].format(host=HN()) if ns == "login" else
                                 f"{HN()} 已安裝 Antigravity 桌面版，還需要安裝 CLI（agy）。" if ns == "cli_missing" else
                                 f"{HN()} 上沒有安裝 {AGENTS[self.agent]['name']}。" if ns == "missing" else
                                 f"查不到 {HN()} 上 {AGENTS[self.agent]['name']} 的狀態。請確認那台電腦開著並連上網路，再試一次。")
                    return acc, session, []
            note = None
            if not self.remote_path:
                note = (f"這個專案資料夾在使用者的 {LN()} 上（{self.project['path']}），不在你這台機器上，"
                        "你這一輪看不到也改不了裡面的檔案；請根據對話內容協助，需要檔案內容時請使用者或其他 agent 提供。\n")
            prompt = build_prompt(self.project, self.agent, msgs, st, user_text, cfg, fresh=session is None,
                                  folder_note=note, automatic=bool(self.phase), analysis=self.parallel, notes=self.notes,
                                  worktree=self.worktree, direct=self.direct_write, english_replies=self.english_replies)
            if not self.host:
                prompt = to_remote(prompt, cfg)
            ac = cfg["agents"].get(self.agent, {})
            model = ac.get("model") or ""
            req = {"agent": self.agent, "cwd": self.project["path"], "session": session or "",
                   "run_id": self.run_id, "model": model, "effort": ac.get("effort") or ""}
            if self.controlled:
                if not self.ssh_capability["enabled"]:
                    acc.error = ssh_approvals.UNAVAILABLE
                    return acc, session, []
                info = self.ssh_capability["capability"]
                route = self.ssh_capability.get("route")
                if not self.ssh_current() or (self.phase and ssh_probe(self.project, *(("group",) if self.parallel else (self.agent, route))) != info):
                    acc.error = ssh_approvals.CHANGED
                    return acc, session, []
                req.update(channel=uuid.uuid4().hex, capability=info)
                if self.parallel:
                    req.update(group=self.ssh_capability["group"], profile=(route or {}).get("profile", ""),
                               use_default=(route or {}).get("use_default", False), checkout=self.checkout)
                elif route:
                    req.update(cwd=route["cwd"], profile=route["profile"], use_default=route["use_default"],
                               scratch_id=route["scratch_id"])
                if self.agent == "hermes":
                    req.update(model="", effort="")
                if self.agent == "claude" and not self.parallel:
                    receiver = ssh_capability("codex", self.project, self.remote)
                    req["allow_handoff"] = (not self.phase and self.may_call
                                            and cfg["agents"]["codex"].get("enabled", True)
                                            and receiver["capability"] == info)
            if self.agent == "claude" and isinstance(ac.get("ultracode"), bool):
                req["ultracode"] = ac["ultracode"]
            verb = "run-group" if self.parallel else "run-interactive"
            argv = ssh_base(self.remote, DATA, strict=True) + [verb + " " + b64(req)]
            return self.run_process(argv, prompt, None, session, env, driver_request=req)
        else:
            prompt = build_prompt(self.project, self.agent, msgs, st, user_text, cfg, fresh=session is None,
                                  automatic=bool(self.phase), instance_key=self.key, notes=self.notes,
                                  instance_name=self.identity.get("instance_name", ""), analysis=self.parallel,
                                  worktree=self.worktree, direct=self.direct_write, english_replies=self.english_replies)
            ac = dict(cfg["agents"].get(self.agent, {}), analysis=self.parallel, worktree=self.worktree or self.direct_write)
            if self.agent == "claude":
                ac["allow_handoff"] = not self.phase and self.may_call
            if self.agent == "hermes":
                ac["profile"] = self.profile
            readonly = self.parallel and not (self.worktree or self.direct_write)
            runtime = self.gateway
            if runtime:
                try:
                    request = hermes_instances.gateway_request(runtime, prompt, session, self.cwd, env,
                                                               worktree=self.worktree, readonly=readonly,
                                                               interactive=not self.parallel)
                except (OSError, ValueError, subprocess.TimeoutExpired) as e:
                    acc = self.new_acc()
                    acc.error = str(e)
                    return acc, session, []
                if not self.parallel:
                    env.pop("HERMES_YOLO_MODE", None)
                    if request["home"]:
                        env["HERMES_HOME"] = request["home"]
                    return self.run_process(request["argv"], prompt, None, session, env, driver_request=request)
                self.files_only = request.get("files_only", False)
                argv, stdin_text = hermes_instances.bridge_command(request)
                return self.run_process(argv, prompt, stdin_text, session, env, execution_cwd=request["cwd"])
            else:
                argv, stdin_text = ADAPTERS[self.agent][0](ac, prompt, session, self.cwd)
                if self.agent == "hermes":
                    if self.parallel:
                        if not hermes_instances.confined(argv[0], env):
                            acc = self.new_acc()
                            acc.error = hermes_instances.UNCONFINED
                            return acc, session, []
                        argv = hermes_worktree.command(argv, self.cwd, readonly=readonly)
                    else:
                        env["HERMES_YOLO_MODE"] = "1"  # Local, single-turn legacy Hermes CLI.
        return self.run_process(argv, prompt, stdin_text, session, env)

    def run_process(self, argv, prompt, stdin_text, session, env, *, driver_request=None, execution_cwd=None):
        cfg = self.cfg
        acc = self.new_acc()
        if self.team_files:
            acc.before_change = self.team_files.capture
        stderr_tail = []
        name = self.custom["name"] if self.custom else AGENTS[self.agent]["name"]
        capability = self.approval()
        ssh_log = tempfile.TemporaryFile() if self.controlled else None
        # A missing-session retry belongs to the same turn and launch scope.
        if not self.controlled and capability["mode"] in LAUNCH_APPROVALS and not self.launch_granted:
            try:
                self.launch_granted = self.approve_launch(capability, execution_cwd)
            except (OSError, wt.ReviewError) as exc:
                acc.error = str(exc)
                return acc, session, stderr_tail
            if not self.launch_granted:
                if not self.stopped:
                    acc.final = "你按了「拒絕」，所以這次沒有動手。"
                return acc, session, stderr_tail
        log(f"turn {self.pid} {self.agent} resume={bool(session)} prompt_chars={len(prompt)}"
            + (f" profile={self.profile}" if self.profile else ""))
        drop_guess(self.pid)  # Two processes must not share a saved session.
        try:
            with LOCK:
                if self.stopped:
                    return acc, session, stderr_tail
                self.proc = subprocess.Popen(
                    argv, cwd=str(Path.home()) if self.host else self.cwd, env=env,
                    pass_fds=(self.lease_fd,) if self.lease_fd is not None else (),
                    stdin=subprocess.PIPE if stdin_text is not None or driver_request else subprocess.DEVNULL,
                    stdout=subprocess.PIPE, stderr=ssh_log or subprocess.PIPE,
                    text=True, encoding="utf-8", errors="replace", bufsize=1, start_new_session=True)
        except FileNotFoundError:
            acc.error = (antigravity_cli.unavailable()["hint"] if self.agent == "gemini" and not self.host
                         else f"找不到 {argv[0]} 這個指令，{name} 可能沒安裝。")
            return acc, session, stderr_tail
        except OSError as exc:
            acc.error = f"{name} 啟動失敗：{exc}"
            return acc, session, stderr_tail

        proc = self.proc
        driver = APPROVAL_DRIVERS.get(self.agent) if capability["interactive"] and capability["enabled"] else None
        if self.controlled:
            driver = ssh_approvals.run
        if driver:
            with LOCK:
                self.new_inbox(capability)
                if self.stopped:
                    self.approvals.close("cancelled")

        def feed():
            try:
                if stdin_text is not None:
                    proc.stdin.write(stdin_text)
                    proc.stdin.close()
            except Exception:
                pass

        def drain_err():
            for line in proc.stderr:
                stderr_tail.append(line.rstrip())
                del stderr_tail[:-40]
                ADAPTERS[self.agent][2](line, acc)
                if acc.fatal:
                    self.stop()

        got_output = threading.Event()

        def first_output_guard():
            limit = int(cfg.get("first_output_seconds", 120))
            if not got_output.wait(limit) and proc.poll() is None and not self.stopped:
                acc.error = (f"{name} 啟動後 {limit} 秒都沒有任何反應，已停止。"
                             "通常再送一次就好；一直這樣請看 ~/Library/Logs/AgentRoom/service.log。")
                log(f"turn {self.pid} {self.agent}: no output in {limit}s, killing")
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except Exception:
                    pass

        if not driver:
            threading.Thread(target=feed, daemon=True).start()
            threading.Thread(target=first_output_guard, daemon=True).start()
        raw_log = None
        if cfg.get("debug_raw") and not self.controlled:
            d = room(self.pid) / "raw"
            d.mkdir(parents=True, exist_ok=True)
            raw_log = open(d / f"{time.strftime('%Y%m%d-%H%M%S')}-{self.agent}.log", "w", encoding="utf-8")
            raw_log.write("ARGV " + json.dumps(argv[:-1] if stdin_text is None else argv, ensure_ascii=False) + "\n")
        if driver:
            options = {"request": driver_request} if driver_request else {}
            if self.controlled and self.parallel:
                options["preview"] = self.launch_preview()
            if not self.controlled and self.agent in ("codex", "gemini"):
                ac = cfg["agents"][self.agent]
                options.update(session=session, model=ac.get("model"), effort=ac.get("effort"))
            driver(proc, prompt, self.approvals, acc, ADAPTERS[self.agent][1],
                   cfg["first_output_seconds"], lambda: self.stopped, stderr_tail, raw_log, **options)
            if self.guess:
                # Its reply is final. What the process does from here on belongs to the guess, not to this turn.
                self.proc = proc = SimpleNamespace(pid=proc.pid, returncode=0, poll=lambda: 0, wait=lambda timeout=None: 0)
        elif self.custom:
            custom_agents.read_output(proc, self.custom["output"], acc, got_output, raw_log,
                                      stderr_tail, lambda: self.stop_deadline)
        else:
            te = threading.Thread(target=drain_err, daemon=True)
            te.start()
            self.read_builtin_stdout(acc, got_output, raw_log)
        proc.wait()
        if ssh_log:
            with ssh_log:
                ssh_log.seek(max(0, ssh_log.seek(0, os.SEEK_END) - 600))
                why = ssh_log.read().decode("utf-8", "replace").strip()
            if acc.error and not self.stopped:
                log(f"turn {self.pid} {self.agent} run={self.run_id} remote exit={proc.returncode} unsent={acc.unsent}", why)
        if driver and proc.returncode and not self.stopped and not acc.error:
            acc.error = f"{name} 結束碼 {proc.returncode}"
        handoff_attempted = acc.delegation or acc.handoff_requests or acc.handoff_rejected
        if (self.phase or handoff_attempted) and not self.custom and not self.stopped and not acc.error:
            if self.proc.returncode or not acc.completed:
                acc.error = f"{AGENTS[self.agent]['name']} 未正常完成，自動交接已停止。"
            elif handoff_attempted and not acc.delegation:
                acc.error = "Claude 的委派工具沒有回報成功，自動交接已停止。"
        if self.parallel and not self.stopped and not acc.error and (self.proc.returncode or not acc.completed):
            operation = "改檔" if self.worktree or self.direct_write else "分析"
            acc.error = f"{AGENTS[self.agent]['name']} 的{operation}提早結束。" + " ".join(stderr_tail[-2:])[-300:]
        got_output.set()  # let the guard thread finish
        if not (self.custom or driver):
            te.join(timeout=2)
        if raw_log:
            raw_log.write("STDERR " + "\n".join(stderr_tail) + "\n")
            raw_log.close()
        if self.custom:
            with LOCK:
                self.proc = None
                stop_worker = self.stop_worker
            if stop_worker:
                stop_worker.join()
            if not self.stopped:
                if not acc.error and proc.returncode:
                    acc.error = f"{name} 結束碼 {proc.returncode}"
                if not acc.error and self.custom["output"] == "jsonl" and not acc.completed:
                    acc.error = "JSONL 結束時缺少 done 事件"
                tail = "\n".join(stderr_tail).strip()[-600:]
                if acc.error and tail:
                    acc.error += "\nstderr: " + tail
            return acc, None, stderr_tail
        if acc.final is None and not acc.error:
            if acc.text:
                acc.final = acc.text
            elif acc.raw:
                acc.final = "\n".join(acc.raw)
            elif self.proc.returncode not in (0, None) and not self.stopped:
                tail = "\n".join(l for l in stderr_tail if l.strip())[-600:]
                acc.error = f"{AGENTS[self.agent]['name']} 結束碼 {self.proc.returncode}" + (f"：{tail}" if tail else "")
        return acc, session, stderr_tail

    def read_builtin_stdout(self, acc, got_output, raw_log):
        _, parse_fn, raw_fn = ADAPTERS[self.agent]
        for line in self.proc.stdout:
            got_output.set()
            s = line.strip()
            if raw_log:
                raw_log.write(s + "\n")
            if not s:
                continue
            try:
                ev = json.loads(s)
            except Exception:
                acc.raw.append(s)
                raw_fn(s, acc)
                if acc.fatal:
                    self.stop()
                continue
            if isinstance(ev, dict) and ev.get("agentroom") == "model":  # added by the host's gate after agy
                acc.model = ev.get("model") or acc.model
                continue
            if isinstance(ev, dict):
                try:
                    parse_fn(ev, acc)
                except Exception as e:  # never let one odd event kill the turn
                    log("parse error", self.agent, e)

    def run(self):
        cfg = self.cfg
        if self.team_item and not self.parallel and not self.controlled:
            self.team_files = team_files.Handoff(self.cwd, self.team_previous)
        if self.remote_path and not self.host:
            self.wait_sync(f"到 {HN()}")
        if self.folder_missing:
            acc, session = self.new_acc(), None
            acc.error = (f"這個資料夾還沒同步到 {HN()}，Hermes 看不到它。通常是剛建立的新資料夾，"
                         "Resilio 還沒建過去：等一下再叫 Hermes，或看看 Resilio 有沒有在同步 GitHub 資料夾。")
        else:
            generation = HOST_GENERATION
            acc, session, _ = self.run_once(cfg, fresh=self.parallel or bool(self.team_item))
            for pause in (1, 3):
                # The prompt never left, so nothing can run twice. A card already shown is never asked again.
                if not self.can_reconnect(acc):
                    break
                self.emit_tool({"name": "reconnect"})
                deadline = time.monotonic() + pause
                while time.monotonic() < deadline and not self.stopped:
                    time.sleep(.05)
                if self.stopped:
                    break
                acc, session, _ = self.run_once(cfg, fresh=self.parallel or bool(self.team_item))
            if self.can_reconnect(acc):
                acc.error, acc.help = find_connection_problem(self.remote, generation)
        # A saved session that the agent no longer knows: start over with the full hand-over.
        if (session and acc.error and not acc.activity and not self.stopped
                and not (self.controlled and self.approvals and self.approvals.records)
                and RESUME_ERROR.search(str(acc.error))):
            log(f"turn {self.pid} {self.agent}: session gone, starting fresh")
            with LOCK:
                st = state(self.pid)
                st["sessions"].pop(self.key, None)
                st["seen"].pop(self.key, None)
                save_state(self.pid, st)
            acc, session, _ = self.run_once(cfg, fresh=True)

        if self.remote_path and not self.host and not self.stopped and not self.folder_missing:
            self.wait_sync(f"回 {LN()}")
        err_low = str(acc.error or "").lower()
        if (self.host and self.agent in HOST_LOGIN and acc.error and not acc.activity and not acc.help
                and ("登入" in err_low or any(w in err_low for w in ("authentication", "401", "oauth", "invalid api key",
                                                                     "token has expired", "not logged in")))):
            acc.error = HOST_LOGIN[self.agent].format(host=HN())
            STATUS.setdefault(self.agent, {})["host"] = {"state": "login"}
        text = acc.final if acc.final is not None else acc.text
        whole = acc.whole if acc.final is not None else None
        said = self.live_text
        thought = said[:self.live_thought_end]
        if self.team_item and acc.handoff_text is not None:
            text, whole = acc.handoff_text, False  # its terminal answer only
        if self.stopped and not text:
            text, whole = said, True
        if self.remote and not self.host:
            text, thought, said = (to_local(s, cfg) if s else s for s in (text, thought, said))
        msg = {"id": "m_" + uuid.uuid4().hex[:12], "ts": now_ms(), "role": "agent", "agent": self.agent,
               "text": text if self.custom else (text or "").strip(), "tools": self.tools, "ms": now_ms() - self.started}
        msg.update(fold_thought(msg["text"], thought, said, whole))
        if self.worktree and acc.test_runs:
            msg["test_runs"] = acc.test_runs
        elif not (self.worktree or self.custom or self.stopped):
            if checked := acc.checked.verdict(self.project["path"] if not self.host and not self.remote else None):
                msg["checked"] = checked
        chosen = self.configured.get("model", "") if self.agent == "hermes" else cfg["agents"].get(self.agent, {}).get("model") or ""
        if self.agent == "gemini" and self.parallel and self.proc and not acc.model and not self.host:
            acc.model = gemini_model_from_log(self.started / 1000)
        if self.profile:
            msg["profile"] = self.profile
        # what the agent says it ran on beats the menu's short name ("claude-opus-5-5" over "Opus")
        if acc.model or chosen:
            msg["model"] = acc.model or model_label(self.agent, chosen, self.host)
        if acc.error and not self.stopped:
            msg["error"] = str(acc.error)[:2000]
            if help_ := acc.help or ssh_approvals.HELP.get(acc.error):
                msg["help"] = help_
            elif acc.activity and not (self.custom or self.parallel or self.steps or self.team_item):
                msg["help"] = "continue"
        if self.phase and not msg["text"] and not msg.get("error"):
            msg["error"] = f"{self.custom['name'] if self.custom else AGENTS[self.agent]['name']} 沒有回傳結果，自動交接已停止。"
        return msg, acc

    def next_step(self, msg, acc):
        """The next assigned agent gets this reply. Anything short of a finished step ends the list."""
        if self.stopped or msg.get("error") or self.step + 1 == len(self.steps):
            return None
        if not self.custom:
            if not self.proc:
                return None  # the user refused the launch
            if self.proc.returncode or not acc.completed:
                msg["error"] = f"{self.steps[self.step]['name']} 未正常完成，後面的分工沒有執行。"
                return None
        if not msg["text"].strip():
            msg["error"] = f"{self.steps[self.step]['name']} 沒有回傳結果，後面的分工沒有執行。"
            return None
        results = [*self.results, (self.steps[self.step]["name"], msg["text"])]
        following, err = step_turn(self.project, self.steps, self.step + 1, load_config(), self.files, results)
        if err:
            msg["error"] = f"{self.steps[self.step + 1]['name']} 沒有接手：{err}"
            if self.task:
                msg["handoff_blocked"] = True
            return None
        following.user_msg = self.user_msg
        return following

    def late_messages(self):
        """What the person added that this run accepted and never read."""
        if not self.task or self.inputs_read is None:
            return []
        late, self.unread = self.unread, []
        ids = {update.message["id"] for update in late}
        for note in self.task.plan.notes:
            if note["id"] in ids:
                note["pending"] = True  # If the task goes on later, it is still to be said.
        return late

    def back_at(self, acc):
        """When its provider lets it go on, in ms, or None to wait for the person."""
        if self.live_message and self.live_message["action"] == "auto_resume":
            return None  # One automatic attempt per step, even if the CLI reported partial progress.
        at = quota.resets_at(self.agent, acc, time.time())
        return int((at + RESET_MARGIN_SECONDS) * 1000) if at else None

    def broke_off(self, msg):
        """An assigned step failed by itself. Its plan waits, so one lost connection can't throw the rest away."""
        return bool(self.task and self.steps and msg.get("error")
                    and not (self.stopped or self.assisting or self.custom))

    def followup(self, msg, acc):
        if self.team_item:
            return None
        if self.steps:
            return self.next_step(msg, acc)
        if not self.allow_handoff or self.custom or self.parallel or self.stopped or msg.get("error"):
            return None
        if not acc.completed or not self.proc or self.proc.returncode != 0:
            return None
        cfg = load_config()
        assignment = acc.delegation
        if not assignment:
            reply = msg["text"] if acc.handoff_text is None else acc.handoff_text
            first, _, body = reply.strip().partition("\n")
            # Only an addressed final reply can dispatch. Tool output and quoted mentions cannot.
            match = re.fullmatch(r"@(.+?)(?:\s+((?:請|请|please\b).+))?", first.strip(), re.I)
            if match:
                name = match[1].casefold()
                task = "\n".join(x for x in (match[2], body) if x).strip()
                aliases = {k.casefold(): v for k, v in self.calls.items()}
                builtin = {v["name"].casefold(): k for k, v in AGENTS.items()}
                builtin["gemini"] = "gemini"
                key, item, profile = aliases.get(name, (None, None, None))
                agent = "hermes" if key else builtin.get(name)
                if agent and handoff.valid_task(task) and (key != self.nickname_key if key else agent != self.agent):
                    if self.hops >= self.limit:
                        msg["limit_reached"] = True
                        return None
                    if key:
                        current = {n.casefold(): v for n, v in hermes_names(cfg, self.project).items()}.get(name)
                        if not current or current[0] != key or (current[1] and current[1].get("state") != "ok"):
                            msg["error"] = "點名的 Hermes 已改名或離線。"
                            return None
                    receiver = Turn(self.project, agent,
                                    f"【原始需求】\n{self.user_msg['text']}\n\n【{AGENTS[self.agent]['name']} 交辦】\n{task}",
                                    self.files, "nickname_work", task, item, profile)
                    if agent == "hermes" and not item and not self.host:
                        if (bool(self.mixed_routes) != receiver.controlled or
                                (receiver.controlled and self.mixed_routes.get(key) != receiver.approval()["remote_revision"])):
                            msg["error"] = ssh_approvals.CHANGED
                            return None
                    if agent == "hermes" and receiver.nickname_key not in hermes_targets(cfg, self.project):
                        msg["error"] = "點名的 Hermes 尚未綁定。"
                        return None
                    receiver.user_msg, receiver.caller = self.user_msg, self
                    msg.update(phase="nickname_call", assignment=task)
                    return receiver
        if self.phase == "nickname_work" and self.caller:
            source = self.caller
            task = (f"【原始需求】\n{self.user_msg['text']}\n\n【你交辦的工作】\n{self.assignment}"
                    f"\n\n【{AGENTS[self.agent]['name']} 的回覆】\n{msg['text']}\n\n請檢查結果並回覆使用者。")
            review = Turn(self.project, source.agent, task, self.files, "nickname_review",
                          self.assignment, source.instance, source.configured.get("profile") or source.profile)
            if (source.controlled != review.controlled or (source.controlled
                    and source.approval()["remote_revision"] != review.approval()["remote_revision"])):
                msg["error"] = ssh_approvals.CHANGED
                return None
            review.user_msg = self.user_msg
            return review
        if self.agent == "claude" and not self.phase and assignment:
            agent, phase = "codex", "execute"
            instruction = "執行 Claude 的委派，完成後回報實際變更、驗證結果和未完成事項，供 Claude 驗收。"
            msg["phase"] = "delegate"
            msg["assignment"] = assignment
        elif self.phase == "execute":
            agent, phase, assignment = "claude", "review", self.assignment
            instruction = ("請對照原需求與委派驗收 Codex 的成果。獨立查看實際檔案與變更，必要時執行驗證，"
                           "再向使用者說明通過項目、缺失與未驗證之處。這是最後的驗收回合。"
                           "\n\n【Codex 執行結果】\n" + msg["text"])
        else:
            return None
        task = (f"【原始需求】\n{self.user_msg['text']}\n\n【Claude 委派給 Codex 的工作】\n{assignment}"
                f"\n\n【本輪任務】\n{instruction}")
        following = Turn(self.project, agent, task, self.files, phase, assignment)
        following.user_msg = self.user_msg
        return following

    def finish(self, msg, acc):
        with LOCK:
            if self.team_item:
                return finish_team(self, msg, acc)
            if self.stopped:
                msg.pop("error", None)
                msg["stopped"] = True
            if self.correction:
                if self.correction.from_queue:
                    self.task.discard(self.correction.from_queue, "尚未收到 Codex 的確認，請先核對對話再重試。")
                self.correction.done.set()
                self.correction = None
            if self.assisting:
                msg["assisting"] = True
            late = self.late_messages()
            if self.task and not self.stopped and not self.assisting:
                confirmed = quota.exhausted(self.agent, acc)
                if confirmed or quota.suspected(self.agent, acc):
                    self.task.changed = True
                    msg["quota"] = "exhausted" if confirmed else "unconfirmed"
                    msg["error"] = msg.get("error") or "這一步可能因額度不足而中斷，請確認後再接續。"
                elif quota.throttled(self.agent, acc):
                    self.task.changed = True
                    msg["rate_limited"] = True
                    msg["error"] = msg.get("error") or str(acc.error)
            if (self.live_message and msg.get("error") and not acc.activity
                    and not msg.get("quota") and not msg.get("rate_limited")
                    and (self.live_message.get("text") or self.live_message.get("files"))):
                msg["unsent"] = self.live_message
            if self.stopped and QUITTING.is_set() and not (self.task and self.task.ended):
                msg["closed"] = True  # The app closed on it. The person did not stop it.
            if self.task and not self.assisting and QUITTING.is_set():
                self.task.changed = True  # What is left waits for the person. Nothing new starts now.
            if msg.get("quota"):
                msg["resets_at"] = self.back_at(acc)
            if late and acc.completed and not self.stopped and not msg.get("error"):
                # It finished without seeing what the person added. Hand that over now, on top of this reply.
                self.replacement, self.task.changed = late[-1].order, True
            elif late and self.task.ended and not self.pause_requested:
                msg["unread"] = len(late)  # The person pressed stop. It goes along with whatever they say next.
            if self.phase:
                msg["phase"] = self.phase
            msg.update(self.identity)
            following = self.followup(msg, acc)
            assigned = bool(self.steps and following)
            if following and (self.controlled or following.controlled):
                # Mixed projects can cross the SSH boundary. No grant crosses it.
                if ((self.host and not following.controlled)
                        or (following.controlled and not following.approval()["enabled"])):
                    msg["error"], following = "這位夥伴在另一台電腦上沒辦法先問你，所以沒有交給它。", None
                elif ((following.controlled and not following.ssh_current())
                        or (self.controlled and not self.ssh_current())
                        or (self.controlled and following.controlled and
                            (self.approval()["capability"] != following.approval()["capability"]
                             or self.approval()["target"] != following.approval()["target"]))):
                    msg["error"], following = ssh_approvals.CHANGED, None
            if following:
                if self.hops >= self.limit and not self.steps:
                    msg["limit_reached"], following = True, None
                elif not following.custom and not load_config()["agents"][following.agent].get("enabled", True):
                    msg["error"], following = "交接對象已停用。", None
                else:
                    following.hops, following.limit = self.hops + 1, self.limit
                    following.allow_handoff = self.allow_handoff
                    following.english_replies = self.english_replies
                    if self.controlled == following.controlled:
                        following.auto_revision = self.auto_revision
                    following.handoff_from = self.identity.get("instance_name") or AGENTS[self.agent]["name"]
            if self.steps:
                msg["step"] = self.step_info()
                if self.task and (msg.get("handoff_blocked") or (assigned and not following)):
                    self.task.changed = True
                    msg["handoff_blocked"] = True
                elif self.broke_off(msg):
                    self.task.changed = msg["interrupted"] = True
            if following or self.phase or msg.get("limit_reached"):
                msg.update(hops=self.hops, limit=self.limit)
            if self.approvals:
                self.approvals.close()
                msg["approvals"] = self.approvals.snapshot()
            msg["run_id"] = self.run_id
            if self.parallel or self.steps or msg.get("phase") or msg.get("limit_reached"):
                msg["request_id"] = self.user_msg["id"]
            if ((self.replacement and not (late and acc.completed)) or msg.get("quota") or msg.get("rate_limited")
                    or (msg.get("closed") and self.task)):
                msg["interrupted"] = True
            append_message(self.pid, msg)
            if following and following.parallel:
                following.shared_history = messages(self.pid)
            if self.receipt_file:
                try:
                    (room(self.pid) / ("approval-" + self.run_id + ".json")).unlink(missing_ok=True)
                finally:
                    self.receipt_file.close()
                    self.receipt_file = None
            st = state(self.pid)
            # Only keep the session / count the hand-over as delivered if the agent actually got to work.
            worked = not self.parallel and self.proc is not None and not (acc.error and not acc.activity)
            if acc.session_id and worked:
                st["sessions"][self.key] = acc.session_id
                if self.agent == "hermes" and self.configured:
                    st.setdefault("hermes_defaults", {})[self.key] = self.configured
                if self.agent == "codex":
                    st["codex_overrides"] = {key: self.cfg["agents"]["codex"].get(key) for key in ("model", "effort")}
                st.setdefault("session_models", {})[self.key] = self.session_route
            if st["sessions"].get(self.key) and worked:
                st["seen"][self.key] = len(messages(self.pid))
                st.setdefault("notes", {})[self.key] = folder_notes.mark(self.notes)
                st.setdefault("unread", {}).pop(self.key, None)  # This run was given them.
            if msg.get("unread"):
                st.setdefault("unread", {})[self.key] = [update.message["id"] for update in late]
            save_state(self.pid, st)
            touch_project(self.pid)
            RUNNING.pop(self.run_id, None)
            if self.task and self.task.changed:
                following = self.task.advance(self, msg, following, acc.completed)
            elif following and self.task:
                following.task = self.task
                self.task.plan.prepare(following)
            if following:
                RUNNING[following.run_id] = following
            elif not self.assisting and not self.replacement:
                record_activity(self.pid, msg)
            save_unfinished(self.pid)
            if self.guess:
                GUESSES[self.pid] = {"guess": self.guess, "after": msg["id"], "text": ""}
                if following or self.stopped or QUITTING.is_set():
                    self.guess.cancelled.set()  # Nobody will see it. The next run still waits until it has left.
            publish(self.pid, {"type": "turn_end", "run_id": self.run_id, "message": msg, "next": following.snapshot() if following else None})
            if self.task and self.task.changed:
                task_sync(self.pid)
            self.finished.set()
        return following


CLI_TESTS = {}  # test ID -> private output buffer, outside rooms and activity


def test_dir_prefix():
    return str(Path(tempfile.gettempdir()).resolve() / "CoMons-test-")


class CliTest(Turn):
    def __init__(self, project, item, text, temporary):
        super().__init__(project, item["id"], text, custom=item)
        self.temporary = temporary
        self.cfg["debug_raw"] = False
        self.error = ""

    def emit_text(self, chunk):
        with LOCK:
            self.live_text += chunk

    def result(self, offset=0):
        status = "running"
        if self.finished.is_set():
            status = "stopped" if self.stopped else "failed" if self.error else "success"
        elif self.stopped:
            status = "stopping"
        return {"status": status, "output": self.live_text[offset:], "offset": len(self.live_text),
                "error": self.error}

    def execute(self):
        try:
            acc, _, _ = self.run_once(self.cfg, fresh=True)
            self.error = acc.error or ""
        except Exception as exc:
            self.error = str(exc)
        finally:
            try:
                if self.temporary:
                    shutil.rmtree(self.cwd)
            except OSError as exc:
                self.error = f"無法清理暫存目錄：{exc}"
            self.finished.set()


def start_cli_test(body):
    item = custom_agents.draft(body.get("agent"))
    text, key = body.get("text"), body.get("test_id")
    if not custom_agents.valid_string(text) or not text.strip():
        raise ValueError("請先填入測試訊息。")
    if not isinstance(key, str) or not re.fullmatch("[a-f0-9]{32}", key):
        raise ValueError("測試 ID 無效，請重新開啟表單。")
    with LOCK:
        if key in CLI_TESTS:
            raise custom_agents.Conflict("這次測試已經啟動。")
        entries = read_user_config(DATA / "config.json").get("custom_agents", [])
        custom_agents.check_test_enabled(entries, item)
        if "revision" in body:
            custom_agents.current_entry(entries, item["id"], body["revision"])
        pid = body.get("project_id")
        if pid is None:
            cwd = test_dir_prefix() + key
        else:
            project = find_project(pid)
            if not is_local(project) or not folders.project_dir(project["path"]):
                raise ValueError("測試專案請選擇仍存在的本機專案。")
            cwd = project["path"]
        if cwd != body.get("cwd"):
            raise ValueError("測試工作目錄已變更，請重新選擇目錄。")
        turn = CliTest({"id": key, "path": cwd, "host": "local"}, item, text, pid is None)
        if pid is None:
            os.mkdir(cwd, mode=0o700)
        # Retain recent results so a client can fetch its last chunk after a new test starts.
        finished = [k for k, t in CLI_TESTS.items() if t.finished.is_set()]
        for old in finished[:-15]:
            del CLI_TESTS[old]
        CLI_TESTS[key] = turn
        threading.Thread(target=turn.execute, daemon=True).start()
        return turn.result()


def custom_management():
    errors = []
    try:
        user = read_user_config(DATA / "config.json")
    except ConfigError as exc:
        user = {}
        errors.append(str(exc))
    agents, invalid = custom_agents.registry(user.get("custom_agents", []))
    path = child_env()["PATH"]
    rows = []
    for item in agents.values():
        fields = {k: item[k] for k in custom_agents.FIELDS if k in item}
        fields.setdefault("enabled", True)
        rows.append({"agent": fields, "revision": custom_agents.revision(item),
                     "approval": approval_capabilities(item["id"], enabled=fields["enabled"]),
                     "executable": custom_agents.executable(item["command"], path)})
    return {"rows": rows, "errors": errors + invalid, "temp_prefix": test_dir_prefix(),
            "projects": [p for p in projects() if is_local(p)],
            "running": [{"id": k, "name": t.custom["name"]} for k, t in CLI_TESTS.items() if not t.finished.is_set()]}


def single_turn(project, agent, text, files, instance_id, mention, cfg, *, literal=False):
    if agent not in AGENTS:
        item = custom_agents.registry(cfg["custom_agents"])[0].get(agent)
        if item is None:
            return None, "不認識這個 agent，請重新選取。"
        if not item.get("enabled", True):
            return None, "這個 Agent 已停用，請先到設定中啟用。"
        if not is_local(project) or instance_id or mention:
            return None, "自訂 CLI 僅能在本機專案單獨選取。"
        return Turn(project, agent, text, files, custom=item), None
    target_profile = None
    aliases = hermes_names(cfg, project)
    if mention:
        target = next((v for n, v in aliases.items() if isinstance(mention, str) and n.casefold() == mention.casefold()), None)
        if not target:
            return None, "這個暱稱已變更或不在目前專案，請重新選擇。"
    elif literal:
        # "Don't split" keeps even a leading Hermes nickname in the message.
        target = None
    else:
        target, text = addressed(text, aliases)
        if not target:
            all_names = cfg["agents"]["hermes"].get("nicknames", {})
            unavailable, _ = addressed(text, {name: key for key, name in all_names.items()})
            if unavailable:
                return None, "這個 Hermes 尚未綁定，或屬於另一台機器。"
    if target:
        _, item, target_profile = target
        instance_id, agent = item["id"] if item else "", "hermes"
        if not text and not files:
            return None, "請在暱稱後面輸入訊息。"
    instance = None
    if instance_id:
        if agent != "hermes" or is_host(project) or not isinstance(instance_id, str):
            return None, "請在這台 Mac 的專案中選取本機 Hermes。"
        instance = LOCAL_HERMES.get(instance_id)
        if not instance or instance.get("state") != "ok":
            return None, "這個 Hermes 目前無法使用，請重新檢查。"
    t = Turn(project, agent, text, files, instance=instance, target_profile=target_profile)
    if agent == "hermes" and t.nickname_key not in hermes_targets(cfg, project):
        return None, "這個 Hermes 尚未綁定，請重新綁定或選擇其他 agent。"
    return t, None


MAX_STEPS = 8


def step_prompt(steps, index, results, everything=False):
    """What one assigned agent reads: the shared background, who does what, and the previous reply."""
    mine = steps[index]
    lines = [f"{i + 1}. {x['name']}：{x['text']}" + ("（你）" if i == index else "") for i, x in enumerate(steps)]
    parts = [f"【這次的分工】\n使用者用一句話把工作依序分給 {len(steps)} 段，你負責第 {index + 1} 段。\n" + "\n".join(lines)]
    if mine["context"]:
        parts.append("【大家共用的背景】\n" + mine["context"])
    # Built-in agents find the earlier replies in the conversation. A custom CLI only has this text.
    for name, text in results if everything else results[-1:]:
        parts.append(f"【{name} 的結果】\n{text}")
    task = mine["text"] + ("\n\n這一段只看不改，請勿修改任何檔案。" if mine["readonly"] else "")
    if index + 1 < len(steps):
        task += f"\n\n只做你這一段。最後寫清楚 {steps[index + 1]['name']} 接手時需要的資訊，例如檔案路徑、決定和還沒完成的事。"
    else:
        task += "\n\n只做你這一段，再向使用者說明結果和還沒完成的事。"
    return "\n\n".join([*parts, "【你的工作】\n" + task])


def step_turn(project, steps, index, cfg, files=None, results=(), *, literal=False):
    """Resolve one assigned step and compare it with what the message box showed.

    This runs for every step before anything starts, and again when its turn comes,
    so a renamed, unpaired or reconfigured agent can never take over the work."""
    step = steps[index]
    custom = step["agent"] not in AGENTS
    turn, err = single_turn(project, step["agent"], step_prompt(steps, index, results, custom), files,
                            step["instance"], step["mention"], cfg, literal=literal)
    if err:
        return None, err
    if index:
        turn.phase, turn.assignment = "assigned", step["text"]
    turn.steps, turn.step, turn.results = steps, index, list(results)
    if turn.controlled and gate_updating():
        return None, "正在更新遠端電腦，完成後再送出。"
    if (turn.nickname_key or turn.agent) != step["expected_recipient"]:
        return None, "收件的夥伴變了，請重新選一位，或改開頭的 @名字。"
    if not custom:
        name = AGENTS[turn.agent]["name"]
        if not cfg["agents"][turn.agent].get("enabled", True):
            return None, f"{name} 已在設定中關閉，請先到設定開啟。"
        status = turn.instance or agent_status_at(turn.agent, turn.host or bool(turn.remote))
        if status.get("state") in ("login", "missing", "cli_missing"):
            return None, f"{name} 尚未就緒。" + (status.get("hint") or "請先登入或安裝。")
    if step["readonly"]:
        if custom:
            return None, "自己加的夥伴沒辦法限制成只看，請改成「可以改檔案」。"
        route = turn.ssh_capability.get("route") if turn.controlled else None
        err = operation_error(cfg, project, turn.key, "analysis", route and route["profile"])
        if err:
            return None, err
        turn.shared_history = []  # replaced by the conversation when the step starts
        if turn.host:
            turn.ssh_capability = dict(ssh_group_info(project, cfg), route=route,
                                       **approval_capabilities(turn.agent, remote=True, parallel=True, ssh_group=True))
    if turn.controlled and not (turn.approval()["enabled"] and turn.approval()["remote_revision"]):
        return None, ssh_approvals.UNAVAILABLE
    if step["expected_remote_revision"] != (turn.approval()["remote_revision"] if turn.controlled else None):
        return None, ssh_approvals.CHANGED
    if step["expected_approval"] != ("readonly" if step["readonly"] else turn.approval()["mode"]):
        return None, "這位夥伴問你的方式變了，看一下旁邊的提示再送出。"
    return turn, None


def task_sync(pid):
    publish(pid, {"type": "task", "messages": messages(pid), **live_state(pid)})


class Correction:
    """Wait for the App Server to confirm the actual target turn, outside LOCK."""
    def __init__(self, order, prompt, from_queue):
        self.order, self.prompt = order, prompt
        self.message = order["message"]
        self.from_queue = from_queue
        self.sent = self.accepted = False
        self.done = threading.Event()


def live_order(project, current, body, action, *, readonly=None):
    # Store the requested identity and permission limits, not a resolved
    # process or grant. Resolve again whenever the order actually starts.
    text = body.get("text", "")
    raw = body.get("files", [])
    scope = body.get("scope", "all")
    if (not isinstance(text, str) or not isinstance(raw, list) or len(raw) > 20
            or scope not in ("all", "step")):
        raise ValueError("訊息或附件格式錯誤。")
    files = att.valid(project["path"], raw, local=not is_host(project))
    control = action in ("reassign", "fallback", "auto_takeover", "auto_resume")
    if (len(files) != len(raw) or (control and (text.strip() or files))
            or (not text.strip() and not files and not control and action not in ("takeover", "resume"))):
        raise ValueError("請再確認訊息和附件。")
    step = {k: body.get(k, "") for k in ("agent", "instance", "mention", "expected_recipient", "expected_approval")}
    if any(not isinstance(v, str) for v in step.values()) or step["agent"] not in AGENTS:
        raise ValueError("請選擇內建夥伴。")
    step.update(text=text.strip() or ("請看附件。" if files else ""), context="", name=AGENTS[step["agent"]]["name"],
                expected_remote_revision=body.get("expected_remote_revision"),
                readonly=action == "assist" or (current.parallel if readonly is None else readonly))
    return {"step": step, "policy": body.get("expected_policy_revision"),
            "english": body.get("ui_language", "en" if current.english_replies else "zh") == "en",
            "readonly_revision": body.get("readonly_revision"),
            "message": {"id": "m_" + uuid.uuid4().hex[:12], "role": "user", "agent": step["agent"],
                        "text": text.strip(), "files": files, "action": action, "ts": now_ms(), "scope": scope}}


def resolve_order(pid, order, previous=None):
    project = find_project(pid)
    if not project or (not is_host(project) and not os.path.isdir(project["path"])):
        raise ValueError("專案資料夾不見了")
    policy = project_policy(project)
    if policy["revision"] != order["policy"]:
        raise ValueError(POLICY_CHANGED)
    step = dict(order["step"])
    files = order["message"]["files"]
    if len(att.valid(project["path"], files, local=not is_host(project))) != len(files):
        raise ValueError("請再確認訊息和附件。")
    index = previous.step if previous else 0
    steps = list(order.get("steps") or previous.task.plan.steps) if previous else [step]
    if previous:
        step = live_plan.retarget(steps[index], order)
    steps[index] = step
    step["name"] = AGENTS[step["agent"]]["name"]
    turn, error = step_turn(project, steps, index, load_config(), files, previous.results if previous else (),
                            literal=not step["mention"])
    if error:
        raise ValueError(error)
    if turn.controlled and not turn.ssh_current():
        raise ValueError(ssh_approvals.CHANGED)
    if turn.controlled and not turn.phase:
        # run_once probes the gate again before a continuation sends a prompt.
        turn.phase = "assigned"
    step["name"] = turn.identity.get("instance_name") or step["name"]
    if previous and len(steps) > 1:
        turn.text = step_prompt(steps, index, previous.results)
    else:
        turn.steps = []
        turn.text = step["text"]
    turn.english_replies = order["english"]
    turn.capture_policy(policy)
    order["message"].update(turn.identity, agent=turn.agent, recipient=turn.nickname_key or turn.agent)
    turn.live_message = order["message"]
    if turn.profile:
        order["message"]["profile"] = turn.profile
    order["step"]["name"] = step["name"]
    return turn


def check_live_step(project, steps, index):
    """Same identity and permission checks for scheduled edits and immediate handoffs."""
    step = steps[index]
    turn, error = step_turn(project, steps, index, load_config(), literal=not step["mention"])
    if error:
        raise ValueError(error)
    if turn.controlled and not turn.ssh_current():
        raise ValueError(ssh_approvals.CHANGED)
    if not turn.parallel and turn.approval()["mode"] in ("legacy_hermes", "legacy_handoff"):
        raise ValueError("這位夥伴無法逐筆核准，請改用單獨對話。")
    step["name"] = turn.identity.get("instance_name") or AGENTS[turn.agent]["name"]
    return turn


QUOTA_WAITS = "額度已用完，請換人接手或等額度恢復後重試。"
CLOSED = "剛才中途關掉了，這一步還沒做完。"


class LiveTask:
    """One ordered request, with at most one writer. All transitions hold LOCK."""
    def __init__(self, first):
        self.pid = first.pid
        self.request = first.user_msg
        self.changed = False
        self.ended = False
        self.queue = None
        self.helpers = {}
        self.plan = live_plan.Plan(first)
        self.reports = {}
        self.resume_policy = None
        self.tries = 0  # automatic resumes in a row that could not even start

    @classmethod
    def restored(cls, project, saved):
        """The task as it was written down, resting. Only the person or a known quota reset starts it again."""
        task = cls.__new__(cls)
        task.plan = live_plan.Plan.restored(saved["plan"])
        task.pid, task.request, task.queue = project["id"], task.plan.request, saved["queue"]
        task.changed, task.ended, task.helpers, task.tries = True, False, {}, 0
        task.reports = saved["reports"]
        task.resume_policy = saved.get("resume_policy")
        return task, live_plan.InterruptedStep(project, task, saved["run"])

    def written(self, current):
        return {"run": live_plan.written(current), "plan": self.plan.written(), "queue": self.queue,
                "reports": self.reports, "resume_policy": self.resume_policy}

    def snapshot(self):
        queue = self.queue
        return {**self.plan.snapshot(), "ended": self.ended,
                "queue": dict(queue["message"], readonly=queue["step"]["readonly"]) if queue else None,
                "suggested": queue.get("suggested") if queue else None,
                "helpers": [item["order"]["message"] for item in self.helpers.values()]}

    def set_fallback(self, current, body):
        plan = self.plan
        take_over = body.get("take_over", False)
        if type(take_over) is not bool or (take_over and (body.get("clear") or not plan.blocked
                or (current.nickname_key or current.agent) not in plan.exhausted)):
            raise ValueError("工作已切換，請確認目前的夥伴再送出。")
        if body.get("clear") is True:
            plan.fallback = None
        else:
            remaining = plan.steps[plan.index:]
            order = live_order(current.project, current, body, "fallback", readonly=all(s["readonly"] for s in remaining))
            key = order["step"]["expected_recipient"]
            if key in plan.exhausted or all(s["expected_recipient"] == key for s in remaining):
                raise ValueError("請選擇另一位有額度的備援夥伴。")
            # Validate both routes if this plan contains read and write jobs.
            for access in {s["readonly"] for s in remaining}:
                original = next(s for s in remaining if s["readonly"] == access)
                candidate = live_plan.retarget(original, order)
                check_live_step(current.project, [candidate], 0)
                order["step"]["name"] = candidate["name"]
            if take_over:
                # Explicit confirmation after exhaustion. Do not retry the old owner.
                immediate = dict(order, step=dict(order["step"]), message=dict(order["message"], action="reassign"))
                self.assignment(current, immediate, plan.indices(plan.index, True))
                self.resume(current, immediate)
            plan.fallback = order
        plan.revision += 1

    def insert(self, current, body):
        plan = self.plan
        if len(plan.steps) >= MAX_STEPS:
            raise ValueError(f"一次最多分派 {MAX_STEPS} 段。")
        if type(body.get("readonly")) is not bool or body.get("position") not in ("next", "last"):
            raise ValueError("請指定插入位置及這一步的權限。")
        order = live_order(current.project, current, body, "insert", readonly=body["readonly"])
        step = order["step"]
        if step["expected_recipient"] in plan.exhausted:
            raise ValueError("這位夥伴的額度已用完。")
        step.update(context=plan.steps[plan.index]["context"], files=order["message"]["files"])
        steps = list(plan.steps)
        index = plan.index + 1 if body["position"] == "next" else len(steps)
        steps.insert(index, step)
        target = check_live_step(current.project, steps, index)
        message = order["message"]
        message.update(target.identity, index=index, name=step["name"])
        plan.apply(current, steps, message)
        append_message(self.pid, message)

    def assignment(self, current, order, indices):
        plan = self.plan
        steps = list(plan.steps)
        old = steps[indices[0]]
        key = order["step"]["expected_recipient"]
        if key in plan.exhausted and key != old["expected_recipient"]:
            raise ValueError("這位夥伴的額度已用完。")
        if key == old["expected_recipient"] and not (plan.blocked and indices[0] == plan.index):
            raise ValueError("請選擇另一位夥伴。")
        for index in indices:
            steps[index] = live_plan.retarget(steps[index], order)
        for index in indices:
            target = check_live_step(current.project, steps, index)
        order["steps"] = steps
        order["step"]["name"] = steps[indices[0]]["name"]
        order["message"].update(target.identity, previous_name=old["name"], name=order["step"]["name"],
                                indices=indices, recipient=key)
        return steps

    def stash(self, current, body):
        from_queue = "queued_id" in body
        if from_queue:
            queue = self.queue
            if (not queue or queue["message"]["id"] != body["queued_id"]
                    or queue["policy"] != body.get("expected_policy_revision")
                    or queue["step"]["expected_recipient"] != (current.nickname_key or current.agent)
                    or queue["step"]["readonly"] != current.parallel):
                raise ValueError("工作已切換，請確認目前的夥伴再送出。")
            # Use the stored content, including its scope and attachments. A
            # failed validation or write must leave the queued message intact.
            body = queue["message"]
        order = live_order(current.project, current, dict(body, agent=current.agent), "stash")
        msg = order["message"]
        msg.update(current.identity)
        append_message(self.pid, msg)
        self.plan.remember(msg, pending=True)
        if from_queue:
            self.queue = None

    def pause(self, current, kind, reason, resume_at=None):
        self.ended = False
        self.plan.block(kind, reason, resume_at)
        current.replacement = None
        for key in list(self.helpers):
            self.leave(key)
        PAUSED[self.pid] = current

    def on_quota(self, current, msg):
        plan, back = self.plan, msg.get("resets_at")
        if msg["quota"] != "exhausted":
            return self.pause(current, "quota", "無法確認是否額度用完，請決定要重試或換人。")
        if back:
            policy = project_policy(current.project)
            self.resume_policy = policy["revision"]
            mode = policy.get("ssh", {}).get("mode") if current.controlled else policy["mode"]
            if mode != "manual" and current.auto_revision != self.resume_policy and not current.parallel:
                back = None  # A handoff that lost its grant must not regain it on an automatic resume.
        plan.exhausted.add(current.nickname_key or current.agent)
        backup = plan.fallback
        if not backup:
            return self.pause(current, "quota", "額度用完了。" if back else QUOTA_WAITS, back)
        if backup["step"]["expected_recipient"] in plan.exhausted:
            plan.fallback = None
            return self.pause(current, "quota", "備援夥伴的額度也用完了。" if back else "備援夥伴也沒有可用額度，請選擇其他夥伴。", back)
        # Never infer a safe shutdown from a disconnected remote transport.
        if current.controlled or current.remote or not current.proc or current.proc.returncode is None:
            return self.pause(current, "quota", "無法確認原工作已停止，請先確認再接續。")
        order = dict(backup, step=dict(backup["step"]), english=current.english_replies,
                     message=dict(backup["message"], id="m_" + uuid.uuid4().hex[:12],
                                  ts=now_ms(), action="auto_takeover"))
        try:
            self.assignment(current, order, plan.indices(plan.index, True))
            return self.restart(current, order, msg["text"] or current.live_text)
        except (ValueError, OSError) as exc:
            return self.pause(current, "handoff", str(exc))

    def discard(self, order, reason):
        # Leave the unsent text recoverable, without adding it to agent prompts.
        append_message(self.pid, {"id": "m_" + uuid.uuid4().hex[:12], "ts": now_ms(), "role": "agent",
                                  "agent": order["step"]["agent"], "text": "", "error": reason,
                                  "unsent": order["message"]})

    def cancel(self):
        self.ended = True
        if self.queue:
            self.discard(self.queue, "分工已停止，排隊訊息沒有送出。")
            self.queue = None
        for key in list(self.helpers):
            self.leave(key)

    def leave(self, key):
        item = self.helpers.pop(key, None)
        if item and item.get("run"):
            item["run"].stop()

    def assist(self, key, progress, prepared=None):
        # Coalesce updates while the reviewer is busy. Reviews use the same
        # isolated read-only route as group analysis, never the writer session.
        if QUITTING.is_set():
            return
        item = self.helpers[key]
        if item.get("run"):
            item["pending"] = progress
            return
        order = item["order"]
        try:
            helper = prepared or resolve_order(self.pid, order)
        except (ValueError, OSError) as exc:
            self.leave(key)
            self.discard(order, str(exc))
            return
        helper.user_msg = self.request
        helper.assisting = key
        helper.task = self
        helper.shared_history = messages(self.pid) + [order["message"]]
        helper.text = ("你是唯讀協助者，檢查最新進展，回報可採取的建議，不要接手實作。"
                       "\n【原始任務】\n" + self.request["text"] + "\n【最新進展】\n" + progress[-6000:]
                       + "\n【協助事項】\n" + order["step"]["text"])
        item["run"] = helper
        RUNNING[helper.run_id] = helper
        threading.Thread(target=run_chain, args=(helper,), daemon=True).start()

    def update_helpers(self, progress):
        for key in list(self.helpers):
            self.assist(key, progress)

    def restart(self, current, order, partial):
        if current.controlled and current.proc and current.proc.returncode != 0 and not current.confirmed_stopped:
            raise ValueError("無法確認遠端工作已停止，請檢查後再接續。")
        turn = resolve_order(self.pid, order, current)
        if not turn.parallel and turn.approval()["mode"] in ("legacy_hermes", "legacy_handoff"):
            raise ValueError("這位夥伴無法逐筆核准，請改用單獨對話。")
        turn.task = self
        turn.user_msg = self.request
        self.ended = False
        self.leave(turn.nickname_key or turn.agent)
        message = order["message"]
        if message["action"] in ("reassign", "auto_takeover", "takeover", "resume", "auto_resume"):
            if self.queue and (current.nickname_key or current.agent) in (
                    self.queue["step"]["expected_recipient"], self.queue.get("suggested")):
                self.queue["suggested"] = turn.nickname_key or turn.agent
            self.plan.apply(turn, turn.steps or [live_plan.single_step(turn)], message)
            self.plan.exhausted.discard(turn.nickname_key or turn.agent)
        known = any(note["id"] == message["id"] for note in self.plan.notes)
        if not known:
            self.plan.remember(message, position=order.get("note_position"))
        original = turn.text if turn.steps else self.request["text"]
        turn.text = (CARRY_ON + "\n【原本工作】\n" + original + "\n【中斷前的回覆】\n" + partial[-6000:])
        self.plan.prepare(turn)
        if not known:
            append_message(self.pid, message)
        return turn

    def resume(self, current, order):
        self.start_paused(self.restart(current, order, current.live_text))

    def start_paused(self, following):
        if following.parallel:
            following.shared_history = messages(self.pid)
        PAUSED.pop(self.pid)
        RUNNING[following.run_id] = following
        self.tries = 0
        threading.Thread(target=run_chain, args=(following,), daemon=True).start()

    def send_queue(self, current, body):
        """A held message is a separate request, never a replay of the completed plan."""
        queue = self.queue
        if not queue or body.get("id") != queue["message"]["id"]:
            raise ValueError("工作已切換，請確認目前的夥伴再送出。")
        msg = queue["message"]
        order = live_order(current.project, current,
                           dict(body, text=msg["text"], files=msg["files"], scope=msg["scope"]),
                           "queue", readonly=queue["step"]["readonly"])
        key = order["step"]["expected_recipient"]
        if key in self.plan.exhausted and key != queue["step"]["expected_recipient"]:
            raise ValueError("這位夥伴的額度已用完。")
        following = resolve_order(self.pid, order)
        if not following.parallel and following.approval()["mode"] in ("legacy_hermes", "legacy_handoff"):
            raise ValueError("這位夥伴無法逐筆核准，請改用單獨對話。")
        following.user_msg = order["message"]
        following.task = LiveTask(following)
        append_message(self.pid, following.user_msg)
        self.queue = None
        self.start_paused(following)

    def close(self, current, msg, following):
        """The app is closing. Whatever is not done yet is there again next time."""
        if following:
            waiting = live_plan.WaitingStep(current, msg["text"])
            self.plan.move(waiting.step)
            return self.pause(waiting, "closed", "後面的分工還沒開始。")
        order = current.replacement
        known = {note["id"] for note in self.plan.notes}
        if order and order["message"]["id"] not in known and (order["message"]["text"] or order["message"]["files"]):
            message = dict(order["message"], action="stash")
            append_message(self.pid, message)
            self.plan.remember(message, pending=True, position=order.get("note_position"))
        self.pause(current, "closed", CLOSED)

    def advance(self, current, msg, following, completed):
        # The old CLI has exited and its approval inbox has closed by now.
        if current.assisting:
            key = current.assisting
            item = self.helpers.get(key)
            if item and item.get("run") is current:
                item.pop("run")
                if msg.get("error") or current.stopped:
                    self.leave(key)
                else:
                    self.reports[key] = msg["text"][-3000:]
                    if "pending" in item:
                        self.assist(key, item.pop("pending"))
        elif (QUITTING.is_set() and not self.ended and not current.pause_requested
              and (current.stopped or current.replacement or following)):
            following = self.close(current, msg, following)
        elif msg.get("quota"):
            following = self.on_quota(current, msg)
        elif msg.get("rate_limited"):
            self.pause(current, "rate_limit", "暫時受到限流，分工已保留。請稍後繼續或換人接手。")
        elif msg.get("handoff_blocked"):
            # The previous step succeeded. Do not offer to repeat its edits
            # when only the next assignment failed its dispatch checks.
            waiting = live_plan.WaitingStep(current, msg["text"])
            self.plan.move(waiting.step)
            self.pause(waiting, "handoff", msg["error"])
        elif current.replacement:
            try:
                following = self.restart(current, current.replacement, msg["text"])
                self.update_helpers(current.replacement["step"]["text"] or following.text)
            except (ValueError, OSError) as exc:
                if ((current.replacement["message"]["text"] or current.replacement["message"]["files"])
                        and current.replacement["message"]["id"] not in {note["id"] for note in self.plan.notes}):
                    self.discard(current.replacement, str(exc))
                self.pause(current, "handoff", str(exc))
        elif current.pause_requested:
            self.pause(current, "paused", "")
        elif (msg.get("error") or current.stopped or not completed or not current.proc
              or current.proc.returncode or not msg["text"].strip()):
            if current.broke_off(msg):
                self.pause(current, "failed", "這一步沒做完，後面的分工還在。")
            elif not current.stopped and (self.plan.fallback or
                    (current.live_message and current.live_message["action"] in (
                        "auto_takeover", "auto_resume", "reassign", "resume", "takeover"))):
                self.pause(current, "handoff", msg.get("error") or "接手未完成，請確認後再接續。")
            else:
                self.cancel()
        else:
            self.ended = following is None
            if following:
                self.leave(following.nickname_key or following.agent)
                if (following.nickname_key or following.agent) in self.plan.exhausted:
                    following.task = self
                    self.plan.move(following.step)
                    return self.pause(following, "quota", QUOTA_WAITS)
                self.plan.prepare(following)
            self.update_helpers(msg["text"])
        if following:
            following.task = self
            if self.reports and not following.custom:
                following.text += "\n\n【唯讀協助者的建議，請自行核對】\n" + "\n".join(self.reports.values())[-6000:]
                self.reports.clear()
            if following.parallel:
                following.shared_history = messages(self.pid)
        elif self.ended and not project_turns(self.pid) and self.queue:
            order, self.queue = self.queue, None
            if order["step"]["expected_recipient"] in self.plan.exhausted or QUITTING.is_set():
                # A backup only covers the finished request. Do not launch or
                # publish the queued request until its destination is confirmed.
                pending = live_plan.WaitingStep(current, queued=order)
                pending.task = waiting = LiveTask(pending)
                waiting.queue = order
                waiting.plan.exhausted.update(self.plan.exhausted)
                waiting.pause(pending, "queue", "這則訊息還沒送出。請確認要交給誰。" if QUITTING.is_set()
                              else "排隊訊息的原夥伴已用完額度。請確認要交給誰。")
                return None
            try:
                following = resolve_order(self.pid, order)
            except (ValueError, OSError) as exc:
                self.discard(order, str(exc))
                return None
            following.user_msg = dict(order["message"], ts=now_ms())
            following.task = LiveTask(following)
            append_message(self.pid, following.user_msg)
            if following.parallel:
                following.shared_history = messages(self.pid)
        return following


def end_remote_run(project, run_id, parallel):
    """Two writers must never share a folder. End what a lost connection may have left, outside LOCK."""
    try:
        gate_call(("stop-analysis " if parallel else "stop ") + run_id, project=project)
    except GateError:
        raise ValueError("還連不上另一台電腦。請確認它開著並連上網路，再試一次。") from None


def end_lost_run(project, lost):
    if lost.controlled and lost.proc and lost.proc.returncode and not lost.confirmed_stopped:
        end_remote_run(project, lost.run_id, lost.parallel)
        lost.confirmed_stopped = True


def unfinished_path(pid):
    return room(pid) / "unfinished.json"


UNFINISHED_LOCK = None


def own_unfinished():
    """Two services can share one data folder. Only the first may write these files, restore them and go on from them."""
    global UNFINISHED_LOCK
    lock = (DATA / "unfinished.lock").open("a")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        lock.close()
        return False
    UNFINISHED_LOCK = lock  # held until this process ends, however it ends
    return True


def save_unfinished(pid):
    """Write down the task that is running or resting here, so that closing the app, or a crash, can't lose it."""
    if not UNFINISHED_LOCK:
        return
    with LOCK:
        current = PAUSED.get(pid) or next((t for t in project_turns(pid) if t.task and not t.assisting), None)
        path = unfinished_path(pid)
        try:
            if current and not (current.task.ended and pid not in PAUSED):
                write_json(path, {**current.task.written(current), "running": pid not in PAUSED})
            else:
                path.unlink(missing_ok=True)
        except OSError as exc:
            log(f"could not save the unfinished task in {pid}: {type(exc).__name__}")


def restore_unfinished():
    """Offer again what was cut off or resting. Nothing starts here: the files may have changed meanwhile."""
    for project in projects():
        pid, path = project["id"], unfinished_path(project["id"])
        try:
            saved = json.loads(path.read_text("utf-8"))
            task, current = LiveTask.restored(project, saved)
            plan = task.plan
            shown = current.snapshot()  # Everything the page needs is there.
            if saved["running"]:
                plan.block("closed", CLOSED)
                current.proc.returncode = -1  # Nobody saw it end.
                if not any(m.get("run_id") == current.run_id for m in messages(pid)):
                    append_message(pid, {**current.identity, "id": "m_" + current.run_id, "ts": now_ms(), "role": "agent",
                                         "agent": current.agent, "text": "", "run_id": current.run_id, "closed": True,
                                         "request_id": current.user_msg["id"], "interrupted": True,
                                         **({"step": shown["step"]} if len(plan.steps) > 1 else {})})
            elif plan.resume_at and plan.resume_at <= now_ms():
                plan.block("quota", "額度應該恢復了，可以接著做。")
        except FileNotFoundError:
            continue
        except (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError) as exc:
            log(f"could not restore the unfinished task in {pid}: {type(exc).__name__}")
            continue
        PAUSED[pid] = current


def resume_after_quota(pid, run_id):
    """The time its provider gave has come. Go on with the same step, the same companion and the same rights."""
    with LOCK:
        project, current = find_project(pid), PAUSED.get(pid)
        if not project or not current or current.run_id != run_id or project_turns(pid) or team_busy(pid):
            return
    try:
        end_lost_run(project, current)
        with LOCK:
            task = current.task
            plan = task.plan
            if (PAUSED.get(pid) is not current or project_turns(pid) or team_busy(pid)
                    or not plan.resume_at or plan.resume_at > now_ms()):
                return  # The person was quicker.
            if task.resume_policy != project_policy(project)["revision"]:
                plan.block("quota", POLICY_CHANGED)
                save_unfinished(pid)
                task_sync(pid)
                return
            step = plan.steps[plan.index]
            order = live_order(project, current, dict(
                {k: step[k] for k in ("agent", "instance", "mention", "expected_recipient", "expected_approval",
                                      "expected_remote_revision")},
                expected_policy_revision=task.resume_policy), "auto_resume")
            task.resume(current, order)
            task.changed = True
            save_unfinished(pid)
            task_sync(pid)
    except (ValueError, OSError) as exc:
        # A Mac that just woke up may not be online yet. Try for an hour, then ask the person.
        with LOCK:
            if PAUSED.get(pid) is not current:
                return
            task = current.task
            task.tries += 1
            again = task.tries < RESUME_TRIES
            task.plan.block("quota", "剛才還接不上。" if again else str(exc), now_ms() + RESUME_RETRY_MS if again else None)
            if not again:
                record_activity(pid, {"agent": current.agent, "error": str(exc)})
            save_unfinished(pid)
            task_sync(pid)


def resume_loop():
    # Look at the clock instead of setting a timer: timers stand still while the Mac sleeps.
    while not QUITTING.wait(5):
        with LOCK:
            due = [(pid, current.run_id) for pid, current in PAUSED.items()
                   if current.task.plan.resume_at and current.task.plan.resume_at <= now_ms()]
        for pid, run_id in due:
            try:
                resume_after_quota(pid, run_id)
            except Exception as exc:
                log("could not resume after a quota reset", exc)


def update_task(project, body):
    pid, action = project["id"], body.get("action")
    stale = "工作已切換，請確認目前的夥伴再送出。"
    if not isinstance(body.get("run_id"), str):
        raise ValueError(stale)
    correction = None
    with LOCK:
        lost = PAUSED.get(pid)
    if action in ("resume", "reassign", "fallback") and lost and lost.run_id == body["run_id"]:
        end_lost_run(project, lost)
    with LOCK:
        resting = pid in PAUSED
        current = PAUSED.get(pid) if resting else RUNNING.get(body["run_id"])
        if (not current or current.pid != pid or not current.task or current.assisting or current.custom
                or current.run_id != body.get("run_id") or current.user_msg["id"] != body.get("request_id")
                or team_busy(pid)):
            raise ValueError(stale)
        task = current.task
        plan = task.plan
        edits = ("insert", "reassign", "fallback", "stash", "send_queue")
        if action in edits or "revision" in body:
            plan.check(body)
        if action in edits and body.get("expected_policy_revision") != project_policy(project)["revision"]:
            raise ValueError(POLICY_CHANGED)
        if resting:
            if project_turns(pid) or action not in (*edits, "resume", "dismiss", "cancel_queue", "wait"):
                raise ValueError(stale)
        elif (action in ("resume", "dismiss", "wait") or (task.ended and not current.pause_requested) or
              (current.stopped and not (action == "stash" and (current.replacement or current.pause_requested)))):
            raise ValueError(stale)
        if current.correction and action in edits:
            raise ValueError("上一則補充還在傳送，請稍候。")
        if plan.blocked == "queue" and action not in ("send_queue", "cancel_queue"):
            raise ValueError(stale)
        if action == "send_queue":
            if not resting or plan.blocked != "queue":
                raise ValueError(stale)
            task.send_queue(current, body)
        elif action == "dismiss":
            task.cancel()
            PAUSED.pop(pid)
        elif action == "wait":
            if not plan.resume_at:
                raise ValueError(stale)
            plan.block("quota", QUOTA_WAITS)
        elif action == "pause":
            current.pause_requested = True
            current.stop()
        elif action == "fallback":
            task.set_fallback(current, body)
        elif action == "insert":
            task.insert(current, body)
        elif action == "stash":
            if not (resting or current.replacement or current.pause_requested):
                raise ValueError(stale)
            task.stash(current, body)
        elif action == "reassign":
            indices = plan.indices(body.get("index"), body.get("remaining", False))
            order = live_order(project, current, body, action, readonly=all(plan.steps[i]["readonly"] for i in indices))
            steps = task.assignment(current, order, indices)
            if indices[0] != current.step:
                plan.apply(current, steps, order["message"])
                append_message(pid, order["message"])
            elif resting:
                task.resume(current, order)
            else:
                current.replacement = order
                current.stop(replacing=True)
        elif action == "leave":
            key = next((k for k, item in task.helpers.items()
                        if item["order"]["message"]["id"] == body.get("id")), None)
            if not key:
                raise ValueError(stale)
            task.leave(key)
        elif action == "cancel_queue":
            if not task.queue or task.queue["message"]["id"] != body.get("id"):
                raise ValueError(stale)
            task.queue = None
            if plan.blocked == "queue":
                PAUSED.pop(pid)
        elif action not in ("steer", "takeover", "queue", "assist", "resume"):
            raise ValueError("未知的工作操作。")
        else:
            if current.correction:
                raise ValueError("上一則補充還在傳送，請稍候。")
            queued = body.get("queued_id")
            if queued:
                if action != "steer" or not task.queue or task.queue["message"]["id"] != queued:
                    raise ValueError(stale)
                order = dict(task.queue, message=dict(task.queue["message"], action="steer"))
                if order["step"]["readonly"] != current.parallel:
                    raise ValueError(stale)
            else:
                order = live_order(project, current, body, action)
            target = resolve_order(pid, order, current if action in ("steer", "takeover", "resume") else None)
            key = target.nickname_key or target.agent
            same = key == (current.nickname_key or current.agent)
            if (action in ("steer", "queue") and not same) or (action in ("assist", "takeover") and same):
                raise ValueError(stale)
            if not target.parallel and target.approval()["mode"] in ("legacy_hermes", "legacy_handoff"):
                raise ValueError("這位夥伴無法逐筆核准，請改用單獨對話。")
            if action == "queue":
                if task.queue:
                    raise ValueError("已有訊息排隊，請先送出或取消。")
                task.queue = order
            elif action == "assist":
                append_message(pid, order["message"])
                task.helpers.setdefault(key, {})["order"] = order
                task.assist(key, current.live_text or current.text, target)
            elif action == "resume":
                task.resume(current, order)
            else:
                prior = task.queue if queued else None
                order["note_position"] = len(plan.notes)
                if queued:
                    task.queue = None
                inbox = current.approvals
                if (action == "steer" and current.agent == "codex" and not current.parallel and not current.controlled
                        and inbox and not inbox.closed and not inbox.waiters):
                    prompt = order["step"]["text"]
                    if order["message"]["scope"] == "step":
                        prompt = "（只限這一步）" + prompt
                    if order["message"]["files"]:
                        prompt += "\n\n" + att.prompt_note(order["message"]["files"], project["path"], "codex", True)
                    current.correction = correction = Correction(order, prompt, prior)
                else:
                    current.replacement = order
                    current.stop(replacing=True)
        task.changed = True
        save_unfinished(pid)
        task_sync(pid)
    if not correction:
        return {"ok": True}
    correction.done.wait(15)
    if not correction.accepted:
        raise ValueError("尚未收到 Codex 的確認，請先核對對話再重試。")
    return {"ok": True}


def valid_steps(raw, context):
    """Keep only known fields. None means the request is malformed."""
    if not isinstance(raw, list) or not 2 <= len(raw) <= MAX_STEPS or not isinstance(context, str):
        return None
    steps = []
    for item in raw:
        if not isinstance(item, dict) or not isinstance(item.get("readonly"), bool):
            return None
        step = {k: item.get(k) or "" for k in ("agent", "instance", "mention", "text", "expected_recipient", "expected_approval")}
        step["expected_remote_revision"] = item.get("expected_remote_revision")
        if any(not isinstance(v, str) for k, v in step.items() if k != "expected_remote_revision" or v is not None):
            return None
        step.update(text=step["text"].strip(), context=context.strip(), readonly=item["readonly"])
        if not step["agent"] or not step["text"]:
            return None
        steps.append(step)
    return steps


def probe_turn(project, turn):
    """Ask the gate itself, outside LOCK, before a controlled turn is accepted."""
    cap = turn.approval()
    probe = ssh_probe(project, *(("group",) if turn.parallel else (turn.agent, cap.get("route"))))
    if probe and probe == cap["capability"]:
        return None
    host_status(force=True)
    if turn.agent == "hermes":
        refresh_hermes_models(load_config(), True)
    return ssh_approvals.CHANGED if probe else ssh_approvals.UNAVAILABLE


def review_op(project, action, **fields):
    if is_host(project):
        try:
            return json.loads(gate_call("worktree-review", {"cwd": project["path"], "action": action, **fields},
                                        timeout=180, project=project))
        except GateError as exc:
            if "command not allowed" in str(exc):
                raise wt.ReviewError("另一台電腦需要更新才能比對各個版本，請按「重新連線」。") from exc
            raise wt.ReviewError(str(exc)) from exc
    if action == "prepare":
        return wt.prepare(DATA, project["path"], fields["ids"], fields.get("source"),
                          container_hermes=fields.get("container_hermes", False))
    if action in ("repo", "init"):
        return wt.repository(project["path"], initialize=action == "init")
    result = wt.review(DATA, project["path"], fields["rid"], action, commit=fields.get("commit"), path=fields.get("path"))
    if wt.BUNDLED and result.get("backup"):
        result["recovery_command"] = shlex.join([wt.GIT, "-C", project["path"], "branch",
                                                 "recovered-" + fields["rid"], result["backup"]])
    return result


def start_turn(project, agent, text, files=None, instance_id="", mention="", analysis=False, worktree=False,
               participants=None, source=None, direct_writer=None, expected_approval=None, expected_recipient=None,
               expected_policy_revision=None, expected_remote_revision=None, ui_language=None, steps=None, literal=False,
               allow_handoff=False, live_fallback=None):
    group_probe = None
    if steps:
        cfg = load_config()
        for step in steps:
            step["name"] = AGENTS.get(step["agent"], {}).get("name", step["agent"])
        for i, step in enumerate(steps):
            turn, err = step_turn(project, steps, i, cfg, files)
            if err:
                return None, err
            step["name"] = turn.identity.get("instance_name") or step["name"]
            if not i and turn.controlled and (err := probe_turn(project, turn)):
                return None, err
    if analysis and is_host(project):
        group_probe = ssh_probe(project, "group")
        if not group_probe or group_probe != ssh_group_info(project, load_config())["capability"]:
            host_status(force=True)
            return None, ssh_approvals.CHANGED if group_probe else ssh_approvals.UNAVAILABLE
    with LOCK:
        pid = project["id"]
        if project_turns(pid) or team_busy(pid):
            return None, "這個專案裡還有 agent 在工作，等它做完或按停止。"
        if pid in PAUSED:
            return None, "還有暫停的分工，請先接續或選「另開任務」。"
        project = find_project(pid)
        if not project:
            return None, "專案已移除，請重新選擇。"
        policy = project_policy(project)
        automatic = policy["mode"] != "manual" or policy.get("ssh", {}).get("mode", "manual") != "manual"
        if (not source and (expected_policy_revision is not None or automatic)
                and expected_policy_revision != policy["revision"]):
            return None, POLICY_CHANGED
        cfg = load_config()
        if is_host(project) and not hermes_remote(cfg, project):
            return None, "請先重新配對這個專案的遠端主機。"
        if steps:
            # Check everyone again under the lock. Only the first one starts now.
            for i in reversed(range(len(steps))):
                turn, err = step_turn(project, steps, i, cfg, files)
                if err:
                    return None, err
            turns = [turn]
        elif analysis:
            if expected_approval == "ssh_interactive" or (not is_host(project) and expected_remote_revision is not None):
                return None, ssh_approvals.CHANGED
            group = ssh_group_info(project, cfg) if is_host(project) else None
            turns = []
            if instance_id:
                if not isinstance(instance_id, str) or "hermes" not in participants:
                    return None, "請為選取的 Hermes 指定一個有效的實例。"
                participants = ["hermes:" + instance_id if a == "hermes" else a for a in participants]
            profile = None
            if mention:
                target = next((v for n, v in hermes_names(cfg, project).items() if n == mention), None)
                if not target:
                    return None, "這個 Hermes 暱稱已變更，請重新選擇。"
                key, item, profile = target
                if expected_recipient is not None and expected_recipient != key:
                    return None, "這個 Hermes 暱稱已變更，請重新選擇。"
                expected = "hermes:" + item["id"] if item else "hermes"
                if expected not in participants:
                    return None, "暱稱和選取的 Hermes 不符。"
            for key in participants:
                name = participant_type(key)
                operation = "worktree" if worktree else "direct" if name == direct_writer else "analysis"
                err = operation_error(cfg, project, key, operation, profile)
                if err:
                    return None, err
                instance = LOCAL_HERMES[key[7:]] if key != name else None
                turns.append(Turn(project, name, text, files, instance=instance, target_profile=profile if name == "hermes" else None))
                if name == "hermes" and expected_recipient is not None and turns[-1].nickname_key != expected_recipient:
                    return None, "這個 Hermes 暱稱已變更，請重新選擇。"
                if group:
                    if (not group["remote_revision"] or expected_remote_revision != group["remote_revision"]
                            or group_probe != group["capability"] or agent_status_at(name, True).get("group_approval") != group_probe):
                        return None, ssh_approvals.CHANGED
                    turn = turns[-1]
                    route = turn.ssh_capability.get("route")
                    cap = approval_capabilities(name, remote=True, parallel=True, ssh_group=True,
                                                writer=operation if operation != "analysis" else None)
                    turn.ssh_capability = dict(group, route=route, **cap)
        else:
            turn, err = single_turn(project, agent, text, files, instance_id, mention, cfg, literal=literal)
            if err:
                return None, err
            if not turn.custom and not cfg["agents"][turn.agent].get("enabled", True):
                return None, f"{AGENTS[turn.agent]['name']} 已在設定中關閉，請先到設定開啟。"
            # A nickname can be reassigned even when both instances have the same
            # approval mode. Client expectations can only reject the resolved turn.
            if expected_recipient is not None and expected_recipient != (turn.nickname_key or turn.agent):
                return None, "收件的夥伴變了，請重新選一位，或改開頭的 @名字。"
            if turn.controlled:
                if not turn.approval()["enabled"]:
                    return None, ssh_approvals.UNAVAILABLE
                if (expected_approval != "ssh_interactive" or expected_recipient != (turn.nickname_key or turn.agent)
                        or expected_remote_revision != turn.approval()["remote_revision"]):
                    return None, ssh_approvals.CHANGED
            elif expected_remote_revision is not None:
                return None, ssh_approvals.CHANGED
            if expected_approval is not None and expected_approval != turn.approval()["mode"]:
                return None, "這位夥伴問你的方式變了，看一下旁邊的提示再送出。"
            turns = [turn]

        first = turns[0]
        user_msg = {"id": "m_" + uuid.uuid4().hex[:12], "ts": now_ms(), "role": "user",
                    "agent": first.agent, "text": text if steps else first.text, **first.identity}
        if steps:
            user_msg["steps"] = [{k: step[k] for k in ("agent", "instance", "name", "text", "readonly")} for step in steps]
        if first.profile:
            user_msg["profile"] = first.profile
        if files:
            user_msg["files"] = files
        if direct_writer:
            user_msg["direct_writer"] = direct_writer
        if worktree:
            user_msg["worktrees"] = {t.agent: t.run_id for t in turns}
        if analysis:
            user_msg["agents"] = [t.agent for t in turns]
            names = {t.agent: t.identity["instance_name"] for t in turns if t.identity.get("instance_name")}
            if names:
                user_msg["participant_names"] = names
        for turn in turns:
            turn.user_msg = user_msg
            turn.allow_handoff = allow_handoff and not (steps or analysis)
            turn.english_replies = ui_language == "en"
            if not (analysis or turn.allow_handoff or turn.custom or any(s["agent"] not in AGENTS for s in turn.steps)):
                turn.task = LiveTask(turn)
        if live_fallback is not None:
            if not isinstance(live_fallback, dict) or not first.task:
                return None, "這個模式無法指定備援夥伴。"
            if (expected_policy_revision != policy["revision"] or
                    live_fallback.get("expected_policy_revision", expected_policy_revision) != policy["revision"]):
                return None, POLICY_CHANGED
            try:
                first.task.set_fallback(first, dict(live_fallback, expected_policy_revision=expected_policy_revision))
                first.task.changed = True
            except (ValueError, OSError) as exc:
                return None, str(exc)
        append_message(pid, user_msg)
        history = messages(pid) if analysis or first.parallel else None
        for turn in turns:
            if not analysis:
                turn.capture_policy(policy)
            turn.direct_write = turn.agent == direct_writer
            turn.worktree = worktree
            turn.shared_history = history
            RUNNING[turn.run_id] = turn
        save_unfinished(pid)
        publish(pid, {"type": "turn_start", "message": user_msg, "agent": first.agent,
                      "started": first.started, "runs": [turn.snapshot() for turn in turns]})

    def launch():
        if worktree:
            try:
                binding = {"capability": group_probe} if group_probe else {}
                checkouts = review_op(project, "prepare", ids=user_msg["worktrees"], source=source,
                                      container_hermes=any(t.instance and t.instance.get("container") for t in turns), **binding)
                for t in turns:
                    if not t.host:
                        t.checkout = checkouts[t.agent]
                    else:
                        entry = checkouts[t.agent]
                        if (entry["id"] != t.run_id or entry["agent"] != t.agent or entry["status"] != "writing"
                                or not os.path.isabs(entry["cwd"]) or entry.get("source") != (source or {}).get("rid")
                                or entry.get("source_commit") != (source or {}).get("commit")):
                            raise wt.ReviewError(ssh_approvals.CHANGED)
                        t.checkout = {k: entry[k] for k in ("cwd", "base", "target", "source", "source_commit") if k in entry}
                        t.cwd = entry["cwd"]
            except Exception as exc:
                for t in turns:
                    t.finish({"id": "m_" + t.run_id, "ts": now_ms(), "role": "agent", "agent": t.agent,
                              "text": "", "error": str(exc), "prepare_failed": True}, Acc(t.emit_text, t.emit_tool))
                return
        for t in turns:
            threading.Thread(target=run_chain, args=(t,), daemon=True).start()
    threading.Thread(target=launch, daemon=True).start()
    return user_msg, None


# A meeting journal belongs to the current conversation and is archived alongside chat.jsonl.
# All transitions, including admitting a batch of readers, happen under LOCK.
def team_state(pid):
    book = read_json(room(pid) / "meetings.json", {"tasks": []})
    book["defaults"] = book.get("chat") or read_json(room(pid) / "team-defaults.json", {})
    if book["tasks"]:
        task = book["tasks"][-1]
        if task["active"] and not any(rid in RUNNING for rid in task["active"]):
            # Never replay an interrupted tool or an unconfirmed decision after a restart.
            broken = []
            for rid, item in task["active"].items():
                member = task["members"][item["actor"]]
                writing = item["kind"] == "work" and member["write"]
                remote = member["write_revision" if writing else "revision"]
                broken.append(dict(item, lost=[rid, not writing]) if remote else item)
            task["active"] = {}
            if not task.get("ended"):
                team_room.Team(task).hold(broken, "CoMons 中途關閉過，請先看看檔案，再決定要不要繼續。")
            save_team(pid, book)
    return book


def save_team(pid, book):
    write_json(room(pid) / "meetings.json", {k: v for k, v in book.items() if k != "defaults"})


def team_busy(pid):
    tasks = team_state(pid)["tasks"]
    return tasks and tasks[-1]["status"] in ("active", "decision", "paused")


def team_turn(project, actor, member, writing, cfg):
    agent, _, instance = actor.partition(":")
    team_room.require(agent in AGENTS and (not instance or agent == "hermes"))
    step = dict(agent=agent, instance=instance, mention=member["mention"], name=AGENTS[agent]["name"],
                text="團隊協作", context="", readonly=not writing, expected_recipient=member["key"],
                expected_approval=member["approval"] if writing else "readonly",
                expected_remote_revision=member["write_revision" if writing else "revision"] or None)
    turn, err = step_turn(project, [step], 0, cfg)
    if err:
        raise team_room.Invalid(err)
    team_room.require(turn.agent == agent and (turn.instance or {}).get("id", "") == instance,
                      "成員身分已變更，請重新確認。")
    if writing:
        team_room.require(turn.approval()["interactive"], "這位成員不支援逐項核准，請選擇只看。")
    turn.steps = []
    return turn


def plan_team_batch(project, task):
    team = team_room.Team(task)
    team.advance()
    if task["status"] != "active" or task["active"]:
        return []
    ask = task.get("ask", {})
    pending = task["pending"]
    # Independent proposals and votes use a common snapshot. Work items run in
    # order so two writers never touch the same project at the same time.
    batch = pending[:] if pending[0]["kind"] in ("propose", "vote") else pending[:1]
    cfg, turns, cost = load_config(), [], 0
    for item in batch:
        actor = item["actor"]
        member = task["members"][actor]
        work = item["kind"] == "work"
        team_room.require(not work or member["work"])
        turn = team_turn(project, actor, member, work and member["write"], cfg)
        turn.text = team.prompt(item)
        cost += team_room.estimate(turn.text)
        turn.team_item = item
        turn.auto_revision = ask.get("revision")
        turn.team_previous = tuple(task.get("protected", {}))
        turn.user_msg = {"id": task["id"], "text": task["goal"]}
        turn.english_replies = task["english"]
        turn.files = task.get("files", []) if work else []
        turns.append(turn)
    if task["used"] + cost > task["options"]["budget"]:
        task["status"] = "paused"
        team.log("limit", "room", "討論預算已用完，請增加預算或停止。")
        return []
    task["used"] += cost
    del pending[:len(batch)]
    task["active"] = {turn.run_id: turn.team_item for turn in turns}
    return turns


def drive_team(project, book):
    pid = project["id"]
    task = book["tasks"][-1]
    try:
        turns = plan_team_batch(project, task)
    except team_room.Invalid as exc:
        task.update(status="paused")
        team_room.Team(task).log("error", "room", str(exc))
        turns = []
    save_team(pid, book)
    for turn in turns:
        RUNNING[turn.run_id] = turn
    touch_project(pid)
    publish(pid, {"type": "team", "messages": messages(pid), **live_state(pid)})
    for turn in turns:
        threading.Thread(target=run_chain, args=(turn,), daemon=True).start()


def finish_team(turn, msg, acc):
    pid = turn.pid
    book = team_state(pid)
    task = book["tasks"][-1]
    item = task["active"].pop(turn.run_id)
    if turn.approvals:
        turn.approvals.close()
        msg["approvals"] = turn.approvals.snapshot()
    failure = msg.get("error") or ""
    changes, conflicts = [], []
    guard = turn.team_files
    if guard:
        changes, conflicts = guard.finish(task.setdefault("protected", {}), room(pid) / "conflicts")
        if guard.stale:
            failure = "等待核准時檔案已變更，已拒絕過期的修改。請重新確認。"
    if not failure and any(a["status"] in ("denied", "expired", "unknown") for a in msg.get("approvals", [])):
        failure = "有操作未取得核准，先停下來等你決定。"
    if not failure and (not turn.proc or turn.proc.returncode or not acc.completed):
        failure = "本輪未正常完成。"
    stopped = turn.stopped
    if stopped and QUITTING.is_set():
        stopped, failure = False, "CoMons 關閉時還沒做完。請先看看檔案，再決定要不要繼續。"
    team = team_room.Team(task)
    if turn.controlled and turn.proc and turn.proc.returncode:
        item = dict(item, lost=[turn.run_id, turn.parallel])
    team.complete(item, msg["text"], failure, stopped, run_id=turn.run_id, ms=msg.get("ms"),
                  changed=changes, conflicts=conflicts)
    if guard and guard.skipped:
        team.log("limit", "room", "部分檔案無法檢查改檔衝突，請自行核對。", unchecked=sorted(guard.skipped))
    if item["kind"] in ("work", "return") or failure:
        msg.update(turn.identity, request_id=task["id"], run_id=turn.run_id, team_result=True)
        if stopped:
            msg["stopped"] = True
        elif failure:
            msg["error"] = failure
        packet = team_room.packet(msg["text"])
        msg["text"] = packet.get("say", msg["text"])
        if not team.pms and isinstance(packet.get("suggest"), str):
            msg["text"] += "\n\n" + ("Suggestion" if task["english"] else "給你的建議") + " · " + packet["suggest"][:1200]
        append_message(pid, msg)
    if turn.receipt_file:
        try:
            (room(pid) / ("approval-" + turn.run_id + ".json")).unlink(missing_ok=True)
        finally:
            turn.receipt_file.close()
    RUNNING.pop(turn.run_id, None)
    drive_team(turn.project, book)
    if not task["active"] and task["status"] != "active":
        # Finished, or waiting for the person. Either way nothing moves until they look.
        record_activity(pid, msg)
    turn.finished.set()


def team_request(project, body):
    if body.get("action") in ("retry", "assign", "skip", "choose"):
        with LOCK:
            task = next(iter(team_state(project["id"])["tasks"][-1:]), {})
            lost = [item["lost"] for item in task.get("failed", ()) if item.get("lost")]
        for run_id, parallel in lost:
            end_remote_run(project, run_id, parallel)
    with LOCK:
        pid = project["id"]
        project = find_project(pid)
        team_room.require(project, "專案已移除。")
        book = team_state(pid)
        action = body.get("action")
        defaults_path = room(pid) / "team-defaults.json"
        if action == "forget":
            team_room.require(not team_busy(pid), "請先停止本次任務或撤銷 PM。")
            book.pop("chat", None)
            write_json(defaults_path, {})
            save_team(pid, book)
            publish(pid, {"type": "team", "messages": messages(pid), **live_state(pid)})
            return {"ok": True}
        if action == "start":
            team_room.require(not project_turns(pid) and not team_busy(pid), "請先完成或停止目前工作。")
            team_room.require(pid not in PAUSED, "還有暫停的分工，請先接續或選「另開任務」。")
            team_room.require(is_host(project) or os.path.isdir(project["path"]), "專案資料夾不見了。")
            policy = project_policy(project)["revision"]
            team_room.require(body.get("expected_policy_revision") == policy, POLICY_CHANGED)
            goal = team_room.clean(body.get("text"), 24000)
            team_room.require(goal, "請輸入團隊目標。")
            members, options = team_room.settings(body.get("team"))
            cfg = load_config()
            identities = set()
            for actor, member in members.items():
                turn = team_turn(project, actor, member, False, cfg)
                identity = turn.nickname_key or turn.agent
                team_room.require(identity not in identities, "同一位成員不能重複加入。")
                identities.add(identity)
                member["name"] = turn.identity.get("instance_name") or AGENTS[turn.agent]["name"]
                if member["write"]:
                    team_turn(project, actor, member, True, cfg)
            mid = "m_" + uuid.uuid4().hex[:12]
            task = team_room.create(mid, goal, members, options)
            files = att.valid(project["path"], body.get("files"), local=not is_host(project))
            task.update(english=body.get("ui_language") == "en", files=files)
            if "ask" in body:
                team_room.Team(task).ask(body["ask"], body.get("confirmed"))
            book["tasks"].append(task)
            # Only remember explicitly scoped roles. Never carry forward work or write consent.
            defaults = {**options, "members": {k: {f: m[f] for f in ("pm", "work", "area", "scope", "key")}
                                                for k, m in members.items()}}
            if options["term"] == "chat":
                book["chat"] = defaults
            elif options["term"] == "project":
                book.pop("chat", None)
                write_json(defaults_path, defaults)
            append_message(pid, {"id": mid, "ts": task["created"], "role": "user", "agent": next(iter(members)).partition(":")[0],
                                 "team": True, "text": goal, "files": files})
        else:
            team_room.require(book["tasks"] and book["tasks"][-1]["id"] == body.get("id"), "找不到本次任務。")
            task = book["tasks"][-1]
            team_room.Team(task).change(body)
            if action == "revoke":
                book.pop("chat", None)
                write_json(defaults_path, {})
            if action in ("revoke", "stop"):
                for turn in project_turns(pid):
                    if turn.run_id in task["active"]:
                        turn.stop()
        drive_team(project, book)
        return {"ok": True, "id": task["id"]}


def finish_worktree(project, rid, msg, *, unstarted, binding=None):
    try:
        if binding:
            review = review_op(project, "cancel-unstarted" if unstarted else "info", rid=rid, capability=binding)
            msg["review"] = review
            if review["status"] == "discarded" and review["cleaned"]:
                msg["cancelled_checkout"] = True
        elif unstarted and not is_host(project):
            review = wt.review(DATA, project["path"], rid, "info", cancel_unstarted=True)
            msg.update(review=review, cancelled_checkout=review["cleaned"])
        else:
            msg["review"] = review_op(project, "info", rid=rid)
        if msg.get("test_runs"):
            wt.match_test_runs(msg["review"].get("tree"), msg["test_runs"])
    except (wt.ReviewError, OSError) as exc:
        msg["review_error"] = str(exc)


def run_chain(turn):
    try:
        while turn:
            try:
                if turn.worktree and not turn.host:
                    with wt.writer(DATA, turn.project["path"], turn.run_id, turn.agent) as (cwd, fd):
                        turn.cwd, turn.lease_fd = cwd, fd
                        msg, acc = turn.run()
                else:
                    msg, acc = turn.run()
            except Exception as e:
                log("turn crashed", e)
                acc = Acc(turn.emit_text, turn.emit_tool)
                acc.error = str(e)
                msg = {"id": "m_" + uuid.uuid4().hex[:12], "ts": now_ms(), "role": "agent", "agent": turn.agent,
                       "text": turn.live_text.strip(), "tools": turn.tools, "error": f"CoMons 內部錯誤：{e}"}
            if turn.worktree:
                # The SSH client starts before the gate asks permission. Only
                # a confirmed grant can release the task to the remote writer.
                unstarted = turn.proc is None
                if turn.host and turn.approvals:
                    unstarted = not any(card["status"] in ("allowed", "unknown", "responding")
                                        for card in turn.approvals.snapshot())
                finish_worktree(turn.project, turn.run_id, msg, unstarted=unstarted,
                                binding=turn.ssh_capability["capability"] if turn.host else None)
            turn = turn.finish(msg, acc)
    finally:
        with LOCK:
            if turn:
                if RUNNING.get(turn.run_id) is turn:
                    RUNNING.pop(turn.run_id)
                turn.finished.set()  # Release shutdown if finalization raised an exception.


# ------------------------------------------------------------------ agent status

LOCAL_ROUTES = {}
HERMES_REFRESH_LOCK = threading.Lock()
LOCAL_HERMES = {}
NATIVE_GATEWAY = {}
STATUS = {a: {"state": "checking", "hint": ""} for a in ORDER}
REMOTE_HERMES = {"state": "checking"}
PROFILE_NAME = r"[a-z0-9][a-z0-9_-]{0,39}"  # same as remote/host_gate.py


def hermes_models(ac: dict, env: dict) -> dict:
    """Read defaults and profile identities from both current and older SSH gates."""
    try:
        out = subprocess.run(ssh_base(ac, DATA) + ["models current"], env=env, capture_output=True, text=True,
                             timeout=25, stdin=subprocess.DEVNULL)
        j = json.loads(out.stdout)
        profs = [x for x in j.get("profiles") or [] if isinstance(x, dict) and re.fullmatch(PROFILE_NAME, str(x.get("name")))]
        return {"default_model": j.get("default", {}).get("model", ""), "default_provider": j.get("default", {}).get("provider", ""),
                "profiles": profs, "active_profile": j.get("active_profile") or "default"}
    except Exception:
        return {"default_model": "", "default_provider": "", "profiles": [], "active_profile": ""}


def refresh_hermes_models(cfg, include_remote):
    global LOCAL_ROUTES
    with HERMES_REFRESH_LOCK:
        ac = cfg["agents"]["hermes"]
        runtimes = {"native": ac.get("native_gateway") or NATIVE_GATEWAY or {}}
        runtimes.update({"instance:" + k: v for k, v in LOCAL_HERMES.items() if v.get("state") == "ok"})
        LOCAL_ROUTES = {key: hermes_instances.configured_route(runtime) for key, runtime in runtimes.items()
                        if key not in unbound_hermes(cfg)}
        if include_remote and hermes_remote(cfg):
            update_remote_hermes(ac, hermes_models(ac, child_env()))


def update_remote_hermes(ac, values):
    with LOCK:
        if ac.get("remote") == (hermes_remote(load_config()) or {}).get("remote"):
            REMOTE_HERMES.update(values)


CLAUDE_CHECK_LOCK = threading.Lock()


def local_claude_binary(env):
    name = load_config()["agents"]["claude"].get("bin") or "claude"
    return shutil.which(name, path=env["PATH"])


def claude_auth_status(binary, env):
    if not binary:
        return {"state": "missing", "hint": "找不到已設定的 Claude CLI"}
    try:
        result = subprocess.run([binary, "auth", "status", "--json"], env=env, cwd=Path.home(),
                                stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=20)
        status = json.loads(result.stdout)
    except (OSError, ValueError, subprocess.TimeoutExpired):
        status = None
    if isinstance(status, dict):
        if status.get("loggedIn") is True and result.returncode == 0:
            return {"state": "ok"}
        if status.get("loggedIn") is False and result.returncode in (0, 1):
            return {"state": "login", "hint": f"在終端機執行 {shlex.quote(binary)} auth login"}
    return {"state": "error", "hint": "無法讀取 Claude CLI 登入狀態，請按「重新檢查」。"}


def refresh_local_claude():
    # Publish immediately, including during a full refresh. A slower check of another CLI
    # must not overwrite the result of an intervening login.
    with CLAUDE_CHECK_LOCK:
        if any(t.agent == "claude" and not t.remote for t in list(RUNNING.values())):
            return
        if load_config()["agents"]["claude"].get("enabled", True):
            env = child_env()
            binary = local_claude_binary(env)
            result = claude_auth_status(binary, env)
            if result["state"] == "ok":
                result.update(claude_cli.catalog(binary, env))
        else:
            result = {"state": "off", "hint": "已在設定中關閉"}
        STATUS["claude"].update({"hint": "", **result})


def check_agents(include_remote=True):
    cfg = load_config()
    env = child_env()
    global LOCAL_HERMES, NATIVE_GATEWAY
    LOCAL_HERMES = hermes_instances.discover(cfg["agents"]["hermes"], env)
    res = {}
    for a in ORDER:
        if a == "claude":
            refresh_local_claude()
            continue
        ac = cfg["agents"].get(a, {})
        if any(t.agent == a and not t.remote for t in list(RUNNING.values())):
            continue  # don't start a second copy of a CLI that is working right now; keep the last status
        binname = ac.get("bin") or ("agy" if a == "gemini" else a)
        if not ac.get("enabled", True):
            res[a] = {"state": "off", "hint": "已在設定中關閉"}
            continue
        if a == "codex":
            res[a] = codex_cli.status(codex_cli.executable(binname, env["PATH"]), env)
            continue
        path = shutil.which(binname, path=env["PATH"])
        if a == "gemini":
            res[a] = antigravity_cli.status(path, env)
            continue
        if a == "hermes":
            if "native" in unbound_hermes(cfg):
                res[a] = {"state": "off", "hint": "已解除綁定"}
                continue
            NATIVE_GATEWAY = hermes_instances.native_gateway(path, ac.get("native_gateway"), env)
            if NATIVE_GATEWAY:
                res[a] = {"state": "ok", **{k: NATIVE_GATEWAY[k] for k in ("isolation", "unconfined")}}
                continue
            if ac.get("native_gateway"):
                res[a] = {"state": "error", "hint": "無法載入原生 Hermes，請確認安裝路徑和資料夾存取權。"}
                continue
        if not path:
            res[a] = {"state": "missing", "hint": f"沒有安裝 {binname}"}
            continue
        try:
            out = subprocess.run([path, "--version"], env=env, capture_output=True, text=True, timeout=20)
            res[a] = {"state": "ok"} if out.returncode == 0 else {"state": "error", "hint": out.stderr[-200:]}
            if a == "hermes" and out.returncode == 0:
                res[a]["unconfined"] = not hermes_instances.confined(path, env)
        except subprocess.TimeoutExpired:
            res[a] = {"state": "error", "hint": "檢查逾時"}
        except Exception as e:
            res[a] = {"state": "error", "hint": str(e)[:200]}
    with LOCK:
        for a in ORDER:
            if a in res and STATUS.get(a, {}).get("host"):
                res[a]["host"] = STATUS[a]["host"]
        STATUS.update(res)
    refresh_hermes_models(cfg, include_remote)
    if include_remote:
        check_remote_agents(cfg)


def check_remote_agents(cfg):
    if not hermes_remote(cfg):
        return
    ac = cfg["agents"]["hermes"]
    if not ac.get("enabled", True):
        update_remote_hermes(ac, {"state": "off", "hint": "已在設定中關閉"})
    elif not any(t.remote and t.agent == "hermes" for t in list(RUNNING.values())):
        try:
            out = subprocess.run(ssh_base(ac, DATA) + ["version"], env=child_env(), capture_output=True, text=True,
                                 timeout=25, stdin=subprocess.DEVNULL)
            if out.returncode == 0 and "Hermes" in out.stdout:
                update_remote_hermes(ac, {"state": "ok", "where": HN(), "hint": ""})
            else:
                tail = (out.stderr or out.stdout).strip().splitlines()[-1:] or [""]
                update_remote_hermes(ac, {"state": "error", "where": HN(), "hint": f"連不到 {HN()} 上的 Hermes：" + tail[0][:160]})
        except (OSError, subprocess.TimeoutExpired) as e:
            update_remote_hermes(ac, {"state": "error", "where": HN(), "hint": str(e)[:200]})
    host_busy = any(t.host and t.agent in HOST_LOGIN for t in list(RUNNING.values()))
    if not host_busy:
        host_status(force=True)


def status_loop():
    while True:
        try:
            check_agents()
        except Exception as e:
            log("status check failed", e)
        time.sleep(180)


# ------------------------------------------------------------------ HTTP

TOKEN = token()


class Handler(BaseHTTPRequestHandler):
    server_version = "CoMons/1"
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        pass

    # --- helpers
    def allowed_host(self) -> bool:
        host = (self.headers.get("Host") or "").lower()
        ok = {f"127.0.0.1:{PORT}", f"localhost:{PORT}"}
        ok |= {h.lower() if ":" in h else f"{h.lower()}:{PORT}" for h in load_config().get("extra_hosts", [])}
        return host in ok

    def send_json(self, obj, code=200):
        if code == 409 and obj.get("error") in ssh_approvals.HELP:
            obj = {**obj, "recheck": True}
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def body_json(self) -> dict:
        if getattr(self, "_body", None) is not None:  # the body can only be read once per request
            return self._body
        n = int(self.headers.get("Content-Length") or 0)
        body = {}
        if n > 0:
            try:
                body = json.loads(self.rfile.read(n).decode("utf-8"))
            except Exception:
                body = {}
        self._body = body if isinstance(body, dict) else {}
        return self._body

    def authed(self, qs) -> bool:
        t = self.headers.get("X-AgentRoom-Token") or (qs.get("t") or [""])[0]
        return secrets.compare_digest(t, TOKEN)

    def local_cli_authorized(self) -> bool:
        host = (self.headers.get("Host") or "").lower()
        return (self.client_address[0] == "127.0.0.1" and host in {f"127.0.0.1:{PORT}", f"localhost:{PORT}"}
                and self.headers.get("Origin") in (None, "http://" + host)
                and not any(h in self.headers for h in ("Forwarded", "X-Forwarded-For", "X-Forwarded-Host"))
                and secrets.compare_digest(self.headers.get("X-AgentRoom-Token", ""), TOKEN))

    # --- routing
    def do_GET(self):
        self.route("GET")

    def do_POST(self):
        self.route("POST")

    def do_DELETE(self):
        self.route("DELETE")

    def route(self, method):
        self._body = None  # one handler serves several requests on a kept-alive connection
        if not self.allowed_host():
            return self.send_json({"error": "host not allowed"}, 403)
        u = urlparse(self.path)
        qs = parse_qs(u.query)
        parts = [p for p in u.path.split("/") if p]
        if not parts or parts[0] != "api":
            if method == "GET":
                return self.static(u.path)
            return self.send_json({"error": "not found"}, 404)
        if parts == ["api", "health"]:
            return self.send_json({"ok": True})
        if not self.authed(qs):
            return self.send_json({"error": "unauthorized"}, 401)
        try:
            return self.api(method, parts[1:], qs)
        except ConfigError as exc:
            return self.send_json({"error": str(exc)}, 409)
        except BrokenPipeError:
            pass
        except Exception as e:
            log("api error", method, self.path, e)
            try:
                self.send_json({"error": str(e)}, 500)
            except Exception:
                pass

    def static(self, path):
        if path in ("", "/"):
            path = "/index.html"
        f = (WEB / path.lstrip("/")).resolve()
        if WEB.resolve() not in f.parents or not f.is_file():
            return self.send_json({"error": "not found"}, 404)
        data = f.read_bytes()
        if f.name == "index.html":
            data = data.replace(b"__AGENTROOM_TOKEN__", TOKEN.encode())
        ctype = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
                 ".css": "text/css; charset=utf-8", ".svg": "image/svg+xml", ".png": "image/png"}.get(
            f.suffix, "application/octet-stream")
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def api(self, method, p, qs):
        if p[:1] == ["custom-agents"]:
            if not self.local_cli_authorized():
                return self.send_json({"error": "請從這台 Mac 的 CoMons 視窗或本機網址管理自訂 Agent。"}, 403)
            try:
                return self.custom_api(method, p[1:], qs)
            except custom_agents.Conflict as exc:
                return self.send_json({"error": str(exc)}, 409)
            except ValueError as exc:
                return self.send_json({"error": str(exc)}, 400)
        if p[:1] in (["agents"], ["settings"]) or p == ["host", "setup", "disconnect"]:
            pid = (qs.get("pid") or [""])[0]
            project = find_project(pid) if pid else None
            if pid and not project:
                return self.send_json({"error": "沒有這個專案"}, 404)
        if p == ["agents"] and method == "GET":
            return self.send_json(agents_payload(project))
        if p == ["settings"] and method == "GET":
            return self.send_json(settings_payload(self.local_cli_authorized()))
        if p == ["settings"] and method == "POST":
            body = self.body_json()
            can_edit_cli = self.local_cli_authorized()
            agents = body.get("agents")
            if not can_edit_cli and isinstance(agents, dict) and any(
                    isinstance(fields, dict) and "bin" in fields for fields in agents.values()):
                return self.send_json({"error": "請在這台 Mac 的 CoMons 視窗或本機網址變更 CLI 執行檔。"}, 403)
            try:
                return self.send_json(save_settings(body, project, can_edit_cli=can_edit_cli))
            except ValueError as e:
                return self.send_json({"error": str(e)}, 400)
        if p == ["names"] and method == "POST":
            return self.send_json(save_names(self.body_json()))
        if method == "POST" and p in (["agents", "refresh"], ["agents", "host", "refresh"],
                                      ["agents", "hermes", "refresh"], ["agents", "claude", "refresh"]):
            if p[1] == "host":
                cfg = load_config()
                if project and hermes_remote(cfg, project):
                    check_remote_agents(cfg)
            elif p[1] == "hermes":
                refresh_hermes_models(load_config(), not native_hermes_project(project))
            elif p[1] == "claude":
                refresh_local_claude()
            else:
                check_agents(include_remote=not native_hermes_project(project))
            # The user may have switched Hermes hosts or profiles while a CLI was responding.
            return self.send_json(agents_payload(find_project(pid) if pid else None))
        if p == ["agents", "hermes", "nickname"] and method == "POST":
            body = self.body_json()
            try:
                set_hermes_nickname(body.get("key"), body.get("nickname"))
            except ValueError as e:
                return self.send_json({"error": str(e)}, 400)
            return self.send_json(agents_payload(project))
        if p == ["agents", "hermes", "binding"] and method in ("POST", "DELETE"):
            body = self.body_json()
            try:
                if method == "DELETE":
                    delete_hermes_binding(body.get("key"))
                else:
                    set_hermes_binding(body.get("key"), body.get("bound"))
            except ValueError as e:
                return self.send_json({"error": str(e)}, 400)
            return self.send_json(agents_payload(project))
        if len(p) == 3 and p[0] == "agents" and p[1] in ("codex", "claude") and p[2] in ("effort", "ultracode") and method == "POST":
            agent, setting = p[1:]
            body = self.body_json()
            host = body.get("host") == "host"
            prefix = "host_" if host else ""
            with LOCK:
                ac = load_config()["agents"][agent]
                controls = reasoning_controls(agent, ac, host)
                if controls["model"] != body.get("model"):
                    return self.send_json({"error": "模型已變更，請重新選擇。"}, 409)
                value = body.get(setting)
                if setting == "effort" and isinstance(value, str) and (value == "" or value in controls["efforts"]):
                    key = prefix + "model_efforts"
                    save_agent_setting(agent, key, {**(ac.get(key) or {}), controls["model"]: value})
                elif setting == "ultracode" and controls["supports_ultracode"] and (value is None or isinstance(value, bool)):
                    save_agent_setting(agent, prefix + setting, value)
                else:
                    return self.send_json({"error": "目前的模型不支援這個設定。"}, 400)
            return self.send_json(agents_payload(project))
        if len(p) == 3 and p[0] == "agents" and p[2] == "model" and method == "POST":
            a = p[1]
            body = self.body_json()
            model = (body.get("model") or "").strip()
            host = a in ("claude", "codex") and body.get("host") == "host"
            choices = model_choices(a, host)
            if a not in AGENTS or not choices:
                return self.send_json({"error": "這個 agent 不能在這裡選模型"}, 400)
            if model not in [m for m, _ in choices]:
                return self.send_json({"error": "沒有這個模型"}, 400)
            save_agent_setting(a, "host_model" if host else "model", model)
            log(f"model {a} -> {model or 'default'}")
            return self.send_json(agents_payload(project))

        if p == ["activity"] and method == "GET":
            since = int((qs.get("since") or ["0"])[0] or 0)
            ps = sorted(projects(), key=lambda x: -(x.get("updated") or x.get("created") or 0))
            return self.send_json({
                "boot": BOOT, "seq": ACTIVITY_SEQ,
                "events": [e for e in ACTIVITY if e["seq"] > since],
                "projects": [{"id": x["id"], "name": x["name"], **activity_state(x["id"])}
                             for x in ps],
                # The Mac app says each one once, then again whenever its step grows. An answer takes it off the list.
                "waiting": [{**w, "pid": x["id"], "project": x["name"], "step": reminders.step(w["asked"], now_ms())}
                            for x in ps for w in waiting_list(x["id"])],
                "stuck": [{**s, "pid": x["id"], "project": x["name"]} for x in ps for s in stuck_list(x["id"])],
                "agents": {a: AGENTS[a] for a in ORDER}})
        if p == ["host", "setup", "pair"] and method == "GET":
            with LOCK:
                status = dict(PAIR_STATE)
            return self.send_json(status)
        if p[:2] == ["host", "setup"] and method == "POST":
            b = self.body_json()
            try:
                if p[2:] == ["disconnect"]:
                    if self.client_address[0] not in ("127.0.0.1", "::1"):
                        return self.send_json({"error": "請在筆電上解除遠端主機綁定。"}, 403)
                    disconnect_host(b.get("target"))
                    return self.send_json(agents_payload(project))
                if p[2:] == ["pair"]:
                    if self.client_address[0] not in ("127.0.0.1", "::1"):
                        return self.send_json({"error": "請在筆電上開啟 CoMons 進行配對"}, 403)
                    return self.send_json(begin_pairing(str(b.get("target") or "").strip()))
                if p[2:] == ["key"]:
                    return self.send_json({"public_key": setup_public_key()})
                if p[2:] == ["connect"]:
                    target = str(b.get("target") or "").strip()
                    connect_host(target)
                    threading.Thread(target=check_agents, daemon=True).start()
                    return self.send_json({"host": target})
            except (GateError, OSError, ValueError, subprocess.SubprocessError) as e:
                return self.send_json({"error": str(e)}, 400)
        if p == ["local", "browse"] and method == "GET":
            try:
                return self.send_json(folders.browse((qs.get("path") or ["~"])[0]))
            except ValueError:
                return self.send_json({"error": "無法瀏覽這個資料夾"}, 400)
        if p == ["host", "browse"] and method == "GET":
            try:
                return self.send_json(json.loads(gate_call("browse", {"path": (qs.get("path") or ["~"])[0]})))
            except GateError as e:
                return self.send_json({"error": str(e)}, 400)
        if p == ["host", "mkdir"] and method == "POST":
            b = self.body_json()
            try:
                return self.send_json(json.loads(gate_call("mkdir", {"path": b.get("path") or "",
                                                                     "name": b.get("name") or ""})))
            except GateError as e:
                return self.send_json({"error": str(e)}, 400)
        if len(p) == 4 and p[:2] == ["host", "login"] and p[2] in ("claude", "gemini") and method == "POST":
            a, action = p[2], p[3]
            try:
                if action == "start":
                    res = json.loads(gate_call("login-start", {"agent": a}, timeout=80))
                elif action == "code":
                    code = str(self.body_json().get("code") or "").strip()
                    if not code:
                        return self.send_json({"error": "請貼上授權碼"}, 400)
                    res = json.loads(gate_call("login-code", {"agent": a}, data=code.encode(), timeout=200))
                    log(f"host login {a}: {'ok' if res.get('ok') else 'failed'}")
                    host_status(force=True)
                elif action == "cancel":
                    res = json.loads(gate_call("login-cancel", {"agent": a}, timeout=30))
                else:
                    return self.send_json({"error": "not found"}, 404)
            except GateError as e:
                return self.send_json({"error": str(e)}, 400)
            return self.send_json(res)
        if p and p[0] == "skills":
            return self.skills_api(method, p[1:], qs)
        if p == ["projects"] and method == "GET":
            ps = sorted(projects(), key=lambda x: -(x.get("updated") or x.get("created") or 0))
            cfg = load_config()
            for x in ps:
                x.update(activity_state(x["id"]), waiting=waiting_agent(x["id"]))
                if is_host(x):
                    x["exists"] = True  # checked on the host when an agent starts
                    x["local"] = host_local(x, cfg)
                else:
                    x["exists"] = os.path.isdir(x["path"])
            return self.send_json({"projects": ps, "first_run": not ps and not cfg.get("onboarded")})
        if p == ["projects"] and method == "POST" and self.body_json().get("host") == "host":
            b = self.body_json()
            try:
                candidate = hermes_remote(load_config())
                if not candidate:
                    raise GateError("請先配對遠端主機。")
                info = json.loads(gate_request(candidate, "browse", {"path": (b.get("path") or "").strip()}))
            except GateError as e:
                return self.send_json({"error": str(e)}, 400)
            if not info.get("ok"):
                return self.send_json({"error": info.get("why") or "這個資料夾不能當專案"}, 400)
            path = info["path"]
            target = candidate["remote"]
            namespace = "host:" if candidate.get("first_remote", target) == target else "host:" + target + ":"
            pid = hashlib.sha1((namespace + path).encode()).hexdigest()[:12]
            with LOCK:
                if (hermes_remote(load_config()) or {}).get("remote") != target:
                    return self.send_json({"error": "主機綁定已變更，請重新選擇。"}, 409)
                ps = projects()
                existing = next((x for x in ps if x["id"] == pid), None)
                if not existing:
                    existing = {"id": pid, "name": (str(b.get("name") or "")[:80] or os.path.basename(path)).strip(),
                                "path": path, "host": "host", "ssh_target": target, "created": now_ms(), "updated": now_ms(),
                                "approval_policy": {"mode": "manual", "revision": uuid.uuid4().hex}}
                    ps.append(existing)
                    save_projects(ps)
            log(f"project {pid} on {HN()}: {path}")
            return self.send_json({"project": existing})
        if p == ["projects"] and method == "POST":
            b = self.body_json()
            raw_path = (b.get("path") or "").strip()
            path = os.path.realpath(os.path.expanduser(raw_path))
            if not raw_path or not os.path.isdir(path):
                return self.send_json({"error": "找不到這個資料夾"}, 400)
            pid = hashlib.sha1(path.encode()).hexdigest()[:12]
            with LOCK:
                ps = projects()
                existing = next((x for x in ps if x["id"] == pid), None)
                if not existing:
                    why = folders.why_not(path)
                    if why:
                        return self.send_json({"error": why}, 400)
                    existing = {"id": pid, "host": "local", "name": (b.get("name") or os.path.basename(path) or path).strip(),
                                "path": path, "created": now_ms(), "updated": now_ms(),
                                "approval_policy": {"mode": "manual", "revision": uuid.uuid4().hex}}
                    ps.append(existing)
                    save_projects(ps)
            return self.send_json({"project": existing})

        if len(p) >= 2 and p[0] == "projects":
            pr = find_project(p[1])
            if not pr:
                return self.send_json({"error": "沒有這個專案"}, 404)
            pid = pr["id"]
            rest = p[2:]
            if rest == ["approval-policy"] and method in ("GET", "POST"):
                return self.policy_api(method, pid)
            if not rest and method == "DELETE":
                with LOCK:
                    if project_turns(pid) or team_busy(pid):
                        return self.send_json({"error": "有 agent 正在工作"}, 409)
                    save_projects([x for x in projects() if x["id"] != pid])
                    PAUSED.pop(pid, None)
                    save_unfinished(pid)
                    drop_guess(pid, wait=False)
                return self.send_json({"ok": True})
            if rest == ["messages"] and method == "GET":
                st = state(pid)
                with LOCK:
                    snapshot = {"messages": messages(pid), **live_state(pid), "policy": project_policy(pr),
                                "past": past_chats.any_kept(room(pid))}
                cfg = load_config()
                if is_host(pr):
                    pr = {**pr, "local": host_local(pr, cfg)}
                return self.send_json({"project": pr, **snapshot,
                                       "hermes_profile": hermes_profile(pr, cfg),
                                       "sessions": {a: bool(st["sessions"].get(a)) for a in [*ORDER, *("hermes:" + k for k in LOCAL_HERMES)]},
                                       # False = Hermes runs on the host but this folder isn't synced there
                                       "hermes_files": True if is_host(pr) else
                                       (map_path(pr["path"], cfg) is not None) if hermes_remote(cfg, pr) else True})
            if len(rest) == 4 and rest[0] == "runs" and rest[2] == "approvals" and method == "POST":
                body = self.body_json()
                if set(body) != {"decision"} or not isinstance(body["decision"], str):
                    return self.send_json({"error": "請僅提交核准選項"}, 400)
                try:
                    with LOCK:
                        turn = RUNNING.get(rest[1])
                        if not turn or turn.pid != pid:
                            raise DecisionError("找不到這次執行", 404)
                        before_launch = turn.approval()["mode"] in LAUNCH_APPROVALS
                        if (turn.stopped or not turn.approvals or turn.approvals.closed
                                or (not before_launch and (not turn.proc or turn.proc.poll() is not None))):
                            raise DecisionError("這件事已經過期，不用再按。")
                        if turn.controlled and not turn.ssh_current():
                            turn.stop()
                            raise DecisionError(ssh_approvals.CHANGED)
                        decision = body["decision"]
                        if (decision in ("allow_once", "allow_run") and turn.team_files
                                and rest[3] in turn.approvals.waiters
                                and not turn.team_files.current(rest[3])):
                            # Resolve the original card. No stale grant survives a refresh.
                            turn.approvals.decide(rest[3], "deny")
                            raise DecisionError("等待核准時檔案已變更，已拒絕過期的修改。請重新確認。")
                        turn.approvals.decide(rest[3], decision)
                except DecisionError as exc:
                    return self.send_json({"error": str(exc)}, exc.status)
                return self.send_json({"ok": True})
            if rest == ["repository"] and method in ("GET", "POST"):
                try:
                    return self.send_json(review_op(pr, "init" if method == "POST" else "repo"))
                except (wt.ReviewError, OSError) as exc:
                    return self.send_json({"error": str(exc)}, 409)
            if len(rest) == 2 and rest[0] == "reviews" and method in ("GET", "POST"):
                b = self.body_json() if method == "POST" else {}
                action = b.get("action", "info") if method == "POST" else ("diff" if "path" in qs else "info")
                if action not in ("info", "diff", "merge", "discard", "resolve"):
                    return self.send_json({"error": "未知的審查操作"}, 400)
                rid = rest[1]
                if any(t.run_id == rid for t in project_turns(pid)):
                    return self.send_json({"error": "工作尚未結束。"}, 409)
                try:
                    if action == "resolve":
                        agent = b.get("agent")
                        info = review_op(pr, "info", rid=rid)
                        if not supports(participant_type(agent), "worktree") or info["status"] != "conflict" or info["commit"] != b.get("commit"):
                            raise wt.ReviewError("請重新檢視衝突版本並選擇處理對象。")
                        task = (f"請處理 {info['target']} 與 {info['agent']} 版本 {info['commit'][:10]} 的衝突。"
                                "工作目錄已放入試合併的檔案，請保留兩方需要的修改並移除衝突標記，完成後交回審查。"
                                + "\n衝突檔案：" + "、".join(info.get("conflicts", [])))
                        msg, err = start_turn(pr, agent, task, analysis=True, worktree=True, participants=[agent],
                                              source={"rid": rid, "commit": info["commit"]},
                                              ui_language=b.get("ui_language"),
                                              expected_remote_revision=b.get("expected_remote_revision"))
                        return self.send_json({"error": err} if err else {"message": msg}, 409 if err else 200)
                    result = review_op(pr, action, rid=rid, path=(qs.get("path") or [None])[0], commit=b.get("commit"))
                    if action in ("merge", "discard"):
                        publish(pid, {"type": "review", "review": result})
                    return self.send_json(result)
                except (wt.ReviewError, OSError) as exc:
                    return self.send_json({"error": str(exc)}, 409)
            if rest == ["team"] and method == "POST":
                try:
                    body = self.body_json()
                    if (body.get("action") == "ask" or "ask" in body) and not self.local_cli_authorized():
                        return self.send_json({"error": "這個設定要在打開 CoMons 的那台 Mac 上改。"}, 403)
                    return self.send_json(team_request(pr, body))
                except team_room.Invalid as exc:
                    return self.send_json({"error": str(exc)}, 409)
            if rest == ["live"] and method == "POST":
                try:
                    return self.send_json(update_task(pr, self.body_json()))
                except (ValueError, OSError) as exc:
                    return self.send_json({"error": str(exc)}, 409)
            if rest == ["send"] and method == "POST":
                b = self.body_json()
                if any(k in b for k in ("approval_policy", "policy", "auto_revision", "auto_approve")):
                    return self.send_json({"error": "請到設定的「要不要先問你」更改。"}, 400)
                if "command" in b or "args" in b:
                    return self.send_json({"error": "請在設定中儲存指令和參數，聊天室只能選取 Agent ID。"}, 400)
                agent = b.get("agent")
                text = b.get("text") or ""
                if not isinstance(text, str):
                    return self.send_json({"error": "訊息必須是文字"}, 400)
                files = att.valid(pr["path"], b.get("files"), local=not is_host(pr))
                if "steps" in b:
                    steps = valid_steps(b["steps"], b.get("context") or "")
                    if steps is None or not text.strip() or any(k in b for k in ("agents", "mode", "agent", "writer")):
                        return self.send_json({"error": f"分派需要兩到 {MAX_STEPS} 段，每段都要有夥伴和工作內容。"}, 400)
                    if not is_host(pr) and not os.path.isdir(pr["path"]):
                        return self.send_json({"error": "專案資料夾不見了"}, 400)
                    msg, err = start_turn(pr, None, text.strip(), files, steps=steps, ui_language=b.get("ui_language"),
                                          live_fallback=b.get("live_fallback"),
                                          expected_policy_revision=b.get("expected_policy_revision"))
                    return self.send_json({"error": err} if err else {"message": msg}, 409 if err else 200)
                analysis = "agents" in b
                mode = b.get("mode", "analysis" if analysis else None)
                if (analysis and mode not in ("analysis", "worktree", "direct")) or (not analysis and mode is not None):
                    return self.send_json({"error": "多人操作需要指定參與者及有效的模式。"}, 400)
                if analysis:
                    participants = b["agents"]
                    if (not isinstance(participants, list) or len(participants) < 2
                            or any(not isinstance(a, str) or participant_type(a) not in AGENTS for a in participants)
                            or len({participant_type(a) for a in participants}) != len(participants)):
                        return self.send_json({"error": "請選取至少兩位不同的內建 agent。"}, 400)
                    if agent is not None and (not isinstance(agent, str) or agent not in AGENTS):
                        return self.send_json({"error": "自訂 CLI 僅能單獨選取。"}, 400)
                elif (not isinstance(agent, str) or
                      (agent not in AGENTS and agent not in custom_agents.registry(load_config()["custom_agents"])[0])):
                    return self.send_json({"error": "不認識這個 agent"}, 400)
                worktree = mode == "worktree"
                direct = b.get("writer") if mode == "direct" else None
                if mode == "direct":
                    if direct not in participants:
                        return self.send_json({"error": "請指定一個寫入者。"}, 400)
                    try:
                        if review_op(pr, "repo")["committed"]:
                            return self.send_json({"error": "這是 Git 專案，請使用獨立 worktree。"}, 409)
                    except (OSError, wt.ReviewError) as exc:
                        return self.send_json({"error": str(exc)}, 409)
                if analysis or agent in AGENTS:
                    text = text.strip()
                if not text.strip() and not files:
                    return self.send_json({"error": "訊息是空的"}, 400)
                if not is_host(pr) and not os.path.isdir(pr["path"]):
                    return self.send_json({"error": "專案資料夾不見了"}, 400)
                if is_host(pr) and not hermes_remote(load_config(), pr):
                    return self.send_json({"error": "還沒連上這個資料夾所在的電腦。請按「重新連線」。"}, 409)
                if gate_updating() and (is_host(pr) or b.get("expected_approval") == "ssh_interactive"):
                    return self.send_json({"error": "正在更新遠端電腦，完成後再送出。"}, 409)
                literal = b.get("literal") is True
                if not analysis and b.get("expected_approval") == "ssh_interactive":
                    candidate, err = single_turn(pr, agent, text, files, b.get("instance", ""), b.get("mention", ""), load_config(),
                                                 literal=literal)
                    if err or not candidate.controlled:
                        return self.send_json({"error": err or ssh_approvals.CHANGED}, 409)
                    if err := probe_turn(pr, candidate):
                        return self.send_json({"error": err}, 409)
                msg, err = start_turn(pr, agent, text, files, b.get("instance", ""), b.get("mention", ""), analysis,
                                      worktree, participants=b.get("agents"), direct_writer=direct, literal=literal, allow_handoff=b.get("allow_handoff") is True,
                                      live_fallback=b.get("live_fallback"),
                                      ui_language=b.get("ui_language"),
                                      expected_approval=b.get("expected_approval"),
                                      expected_recipient=b.get("expected_recipient"),
                                      expected_remote_revision=b.get("expected_remote_revision"),
                                      expected_policy_revision=b.get("expected_policy_revision"))
                if err:
                    return self.send_json({"error": err}, 409)
                return self.send_json({"message": msg})
            if rest == ["files"] and method == "POST":
                n = int(self.headers.get("Content-Length") or 0)
                if n <= 0:
                    return self.send_json({"error": "檔案是空的"}, 400)
                if n > att.MAX_BYTES:
                    self.close_connection = True  # the body stays unread
                    return self.send_json({"error": f"檔案太大（上限 {att.MAX_BYTES // 1024 // 1024} MB）"}, 413)
                if not is_host(pr) and not os.path.isdir(pr["path"]):
                    return self.send_json({"error": "專案資料夾不見了"}, 400)
                data = self.rfile.read(n)
                name = unquote(self.headers.get("X-File-Name") or "file")
                if is_host(pr):
                    try:
                        rec = json.loads(gate_call("put", {"cwd": pr["path"], "name": name}, data=data, timeout=180, project=pr))
                    except GateError as e:
                        return self.send_json({"error": str(e)}, 400)
                else:
                    rec = att.save(pr["path"], name, data)
                log(f"attach {pid} {rec['path']} {rec['size']}")
                return self.send_json({"file": rec})
            if rest == ["file"] and method == "GET":
                if is_host(pr):
                    data, ctype = host_image(pr, (qs.get("p") or [""])[0])
                    if data is None:
                        return self.send_json({"error": "not found"}, 404)
                else:
                    full, ctype = att.resolve(pr["path"], (qs.get("p") or [""])[0])
                    if not full:
                        return self.send_json({"error": "not found"}, 404)
                    data = Path(full).read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "private, max-age=600")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("Content-Security-Policy", "default-src 'none'; sandbox")
                self.end_headers()
                self.wfile.write(data)
                return
            if rest == ["preview"] and method == "GET":
                if not PREVIEW_OK:
                    return self.send_json({"port": None, "pages": [], "why": "預覽服務沒開起來"})
                root = preview_root(pr)
                if root:
                    return self.send_json({"port": PREVIEW_PORT, "pages": preview_pages(root), "why": ""})
                if is_host(pr):  # only on the host: the preview reads its files through the gate
                    try:
                        pages = json.loads(gate_call("view", {"cwd": pr["path"], "kind": "pages"}, timeout=30, project=pr))
                    except (GateError, ValueError):
                        pages = []
                    return self.send_json({"port": PREVIEW_PORT, "pages": pages, "why": ""})
                return self.send_json({"port": None, "pages": [], "why": "找不到這個專案的資料夾"})
            if rest == ["hermes-host"] and method == "POST":
                body = self.body_json()
                target = body.get("target")
                with LOCK:
                    ps = projects()
                    current = next((x for x in ps if x["id"] == pid), None)
                    if not is_local(current) or current.get("ssh_target"):
                        return self.send_json({"error": "只有本機專案可以切換 Hermes 所在的電腦。"}, 400)
                    if project_turns(pid):
                        return self.send_json({"error": "有 agent 正在工作"}, 409)
                    cfg = load_config()
                    if (not isinstance(target, str) or body.get("previous") != current.get("hermes_ssh_target", "")
                            or (target and target != (hermes_remote(cfg) or {}).get("remote"))):
                        return self.send_json({"error": ssh_approvals.CHANGED}, 409)
                    if target:
                        current["hermes_ssh_target"] = target
                    else:
                        current.pop("hermes_ssh_target", None)
                        current.pop("remote_hermes_profile", None)
                    save_projects(ps)
                    publish(pid, {"type": "agents_changed"})
                return self.send_json(agents_payload(current))
            if rest == ["hermes-profile"] and method == "POST":
                want = str(self.body_json().get("profile") or "").strip()
                cfg = load_config()
                if want and (not hermes_remote(cfg, pr) or want not in [c["id"] for c in profile_choices()]
                             or remote_hermes_key(cfg, want) in unbound_hermes(cfg)):
                    return self.send_json({"error": f"{HN()} 上沒有這個 Hermes agent"}, 400)
                with LOCK:
                    ps = projects()
                    for x in ps:
                        if x["id"] == pid:
                            if x.get("hermes_ssh_target") != pr.get("hermes_ssh_target"):
                                return self.send_json({"error": ssh_approvals.CHANGED}, 409)
                            x[hermes_profile_field(x)] = want
                    save_projects(ps)
                    publish(pid, {"type": "agents_changed"})  # the same chat may be open on a phone
                log(f"hermes profile {pid} -> {want or 'default'}")
                return self.send_json(agents_payload(find_project(pid)))
            if rest == ["stop"] and method == "POST":
                with LOCK:
                    body = self.body_json()
                    turns = project_turns(pid)
                    if "request_id" in body:
                        matched = [t for t in turns if t.user_msg["id"] == body["request_id"]]
                        if matched and matched[0].task:
                            matched[0].task.cancel()
                        for t in matched:
                            t.stop()
                        return self.send_json({"ok": True, "was_running": bool(matched)})
                    if "run_id" in body:
                        t = next((t for t in turns if t.run_id == body["run_id"]), None)
                    elif any(t.parallel for t in turns):
                        return self.send_json({"error": "請選擇要停止的回覆。"}, 409)
                    else:
                        t = next(iter(turns), None)
                    if t:
                        t.stop()
                return self.send_json({"ok": True, "was_running": bool(t)})
            if rest == ["reset"] and method == "POST":
                with LOCK:
                    if project_turns(pid) or team_busy(pid):
                        return self.send_json({"error": "有 agent 正在工作"}, 409)
                    PAUSED.pop(pid, None)
                    save_unfinished(pid)
                    drop_guess(pid, wait=False)
                    past_chats.put_away(room(pid))
                publish(pid, {"type": "reset"})
                return self.send_json({"ok": True})
            if rest == ["past"] and method == "GET":
                query = (qs.get("q") or [""])[0][:200]
                return self.send_json({"chats": past_chats.listing(room(pid), query)})
            if len(rest) == 2 and rest[0] == "past" and method in ("GET", "POST"):
                folder = past_chats.folder_of(room(pid), rest[1])
                if not folder:
                    return self.send_json({"error": "找不到這段對話"}, 404)
                if method == "GET":
                    return self.send_json({"messages": past_chats.load(folder / "chat.jsonl")})
                with LOCK:
                    if project_turns(pid) or team_busy(pid):
                        return self.send_json({"error": "夥伴還在忙，做完再換回這段對話。"}, 409)
                    if PAUSED.get(pid):
                        return self.send_json({"error": "還有一件工作停在一半，先按「繼續」做完，或按「另開任務」。"}, 409)
                    drop_guess(pid, wait=False)
                    if not past_chats.take_back(room(pid), rest[1]):
                        return self.send_json({"error": "找不到這段對話"}, 404)
                    publish(pid, {"type": "reset"})
                    publish(pid, {"type": "sync", "policy": project_policy(pr), "messages": messages(pid), **live_state(pid)})
                touch_project(pid)
                return self.send_json({"ok": True})
            if rest == ["notes"] and method in ("GET", "POST"):
                with LOCK:
                    kept = folder_notes.load(room(pid))
                    if method == "POST":
                        body = self.body_json()
                        if set(body) != {"notes", "revision"}:
                            return self.send_json({"error": "格式不對"}, 400)
                        if body["revision"] != folder_notes.mark(kept):
                            return self.send_json({"error": "別的地方剛改過，請看一下再存。", "notes": kept,
                                                   "revision": folder_notes.mark(kept)}, 409)
                        try:
                            kept = folder_notes.checked(body["notes"])
                        except ValueError as exc:
                            return self.send_json({"error": str(exc)}, 400)
                        write_json(room(pid) / "notes.json", {"notes": kept})
                return self.send_json({"notes": kept, "revision": folder_notes.mark(kept)})
            if rest == ["events"] and method == "GET":
                return self.sse(pid)
            if rest == ["approval-policy", "events"] and method == "GET":
                return self.sse(pid, policy_only=True)
        return self.send_json({"error": "not found"}, 404)

    def policy_api(self, method, pid):
        can_edit = self.local_cli_authorized()
        if method == "POST":
            body = self.body_json()
            if not can_edit:
                return self.send_json({"error": "這個設定要在打開 CoMons 的那台 Mac 上改。"}, 403)
            mode = body.get("mode")
            if (set(body) - {"mode", "expected_revision", "confirmed", "remote"} or mode not in POLICY_MODES
                    or type(body.get("remote", False)) is not bool
                    or not isinstance(body.get("expected_revision"), str)
                    or (mode != "manual" and body.get("confirmed") is not True)):
                return self.send_json({"error": "請再選一次要不要先問你。"}, 400)
        with LOCK:
            rows = projects()
            project = next((p for p in rows if p["id"] == pid), None)
            if not project:
                return self.send_json({"error": "沒有這個專案"}, 404)
            if method == "POST":
                old = project_policy(project)
                remote = body.get("remote", is_host(project))
                if (remote and "ssh" not in old) or (not remote and not policy_local(project)):
                    return self.send_json({"error": ssh_approvals.CHANGED}, 403)
                if body["expected_revision"] != old["revision"]:
                    return self.send_json({"error": "這個設定剛剛在別的地方改過，請再選一次。"}, 409)
                if mode != (old["ssh"] if remote else old)["mode"]:
                    # A local change must not erase the SSH choice while the paired computer is offline.
                    saved = dict(stored_policy(project), revision=uuid.uuid4().hex)
                    if remote:
                        scope = {k: v for k, v in old["ssh"].items() if k != "mode"}
                        saved.update(ssh_mode=mode, scope=scope)
                    else:
                        saved["mode"] = mode
                    project["approval_policy"] = saved
                    try:
                        save_projects(rows)
                    except OSError:
                        return self.send_json({"error": "沒辦法存下這個設定，請看一下磁碟還有沒有空間。"}, 500)
                    publish(pid, {"type": "policy_changed", "policy": project_policy(project)})
        return self.send_json(policy_details(project, can_edit))

    def custom_api(self, method, p, qs):
        if not p and method == "GET":
            with LOCK:
                result = custom_management()
        elif p == ["check"] and method == "POST":
            result = custom_agents.executable(self.body_json().get("command"), child_env()["PATH"])
        elif p == ["tests"] and method == "POST":
            result = start_cli_test(self.body_json())
        elif len(p) == 2 and p[0] == "tests" and method in ("GET", "DELETE"):
            with LOCK:
                turn = CLI_TESTS.get(p[1])
                if turn is None:
                    return self.send_json({"error": "找不到這次測試，請重新測試。"}, 404)
                if method == "DELETE" and not turn.finished.is_set():
                    turn.stop()
                offset = int((qs.get("offset") or [0])[0])
                if offset < 0 or offset > len(turn.live_text):
                    raise ValueError("測試輸出位置無效。")
                result = turn.result(offset)
        elif ((p == ["entries"] and method == "POST") or
              (len(p) == 2 and p[0] == "entries" and method in ("POST", "DELETE"))):
            body = self.body_json()
            with LOCK:
                path = DATA / "config.json"
                user = read_user_config(path)
                before = faces.resolve(face_owners(load_config()), user.get("faces"))
                custom_agents.change(user.setdefault("custom_agents", []), p[1] if len(p) == 2 else None,
                                     body, remove=method == "DELETE")
                if method == "DELETE":
                    before.pop(p[1], None)
                user["faces"] = {a: f for a, f in before.items() if f}
                try:
                    write_json(path, user)
                except OSError as exc:
                    raise ConfigError(f"無法儲存 config.json，請檢查磁碟空間和寫入權限：{exc}") from exc
                result = custom_management()
                for pid in list(SUBS):
                    publish(pid, {"type": "agents_changed"})
        else:
            return self.send_json({"error": "not found"}, 404)
        return self.send_json(result)

    def skills_api(self, method, p, qs):
        try:
            if p == [] and method == "GET":
                return self.send_json(skills_installed(find_project((qs.get("pid") or [""])[0])))
            if p == ["menu"] and method == "GET":
                agent = (qs.get("agent") or [""])[0]
                if agent not in AGENTS:
                    return self.send_json({"error": "不認識這個 agent"}, 400)
                return self.send_json(skill_menu(agent, find_project((qs.get("pid") or [""])[0])))
            if p == ["read"] and method == "POST":  # a link, or a folder / zip on this laptop
                b = self.body_json()
                src = str(b.get("source") or "").strip()
                if not src:
                    return self.send_json({"error": "請貼上網址或資料夾路徑"}, 400)
                files, label, fallback = skill_source(src, find_project(str(b.get("pid") or "")))
                return self.send_json(stage_skills(files, label, fallback))
            if p == ["upload"] and method == "POST":  # a .zip / .skill / .tar.gz picked in the page
                n = int(self.headers.get("Content-Length") or 0)
                if n <= 0 or n > sp.MAX_TOTAL:
                    self.close_connection = True
                    return self.send_json({"error": f"檔案是空的，或超過 {sp.MAX_TOTAL // 1024 // 1024} MB"}, 400)
                name = unquote(self.headers.get("X-File-Name") or "skill.zip")
                files = sp.read_archive(self.rfile.read(n))
                return self.send_json(stage_skills(files, os.path.basename(name), os.path.splitext(name)[0]))
            if p == ["install"] and method == "POST":
                return self.send_json(skills_install(self.body_json()))
            if p == ["remove"] and method == "POST":
                return self.send_json(skills_remove(self.body_json()))
        except (sp.SkillError, GateError) as e:
            return self.send_json({"error": str(e)}, 400)
        return self.send_json({"error": "not found"}, 404)

    def sse(self, pid, *, policy_only=False):
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "keep-alive")
        self.end_headers()
        with LOCK:
            q = subscribe(pid)
            project = find_project(pid)
            snapshot = {"type": "sync", "policy": project_policy(project) if project else None}
            if not policy_only:
                snapshot.update(messages=messages(pid), **live_state(pid))
            q.put_nowait(snapshot)
        try:
            self.wfile.write(b"retry: 2000\n\n")
            self.wfile.flush()
            while not q.overflowed.is_set():
                try:
                    ev = q.get(timeout=15)
                    if policy_only and ev["type"] not in ("sync", "policy_changed"):
                        continue
                    data = "data: " + json.dumps(ev, ensure_ascii=False) + "\n\n"
                    self.wfile.write(data.encode("utf-8"))
                except queue.Empty:
                    self.wfile.write(b": ping\n\n")
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        finally:
            unsubscribe(pid, q)
            self.close_connection = True


class QuietServer(ThreadingHTTPServer):
    def handle_error(self, request, client_address):
        # a page closing its live connection is normal; don't fill the log with tracebacks
        if isinstance(sys.exc_info()[1], (ConnectionResetError, BrokenPipeError, TimeoutError)):
            return
        super().handle_error(request, client_address)


# ------------------------------------------------------------------ preview
# Project files are served for the in-app browser preview on their own port, so a previewed page
# is a different origin from the CoMons page: it can't read the token or call /api.

PREVIEW_PORT = int(os.environ.get("AGENTROOM_PREVIEW_PORT", PORT + 1))
PREVIEW_OK = False  # the preview port is listening
VIEW_DIR_MARK = b"\x00agentroom-dir\n"  # a folder listing in the gate's `view` reply (remote/host_gate.py)
PREVIEW_SKIP = {"node_modules", ".git", ".venv", "venv", "__pycache__", "dist-newstyle", "Pods", "DerivedData"}


def preview_root(pr: dict) -> str | None:
    """The folder on this laptop that holds the project's files (a host project: its synced copy, if any)."""
    if is_host(pr):
        local = host_local(pr, load_config())
        return local if local and os.path.isdir(local) else None
    return pr["path"] if os.path.isdir(pr["path"]) else None


def preview_pages(root: str, limit: int = 60) -> list:
    """HTML pages in the project, shallowest first, for the preview's address suggestions."""
    found = []
    for d, dirs, files in os.walk(root):
        rel_d = os.path.relpath(d, root)
        depth = 0 if rel_d == "." else rel_d.count(os.sep) + 1
        dirs[:] = sorted(x for x in dirs if not x.startswith(".") and x not in PREVIEW_SKIP) if depth < 4 else []
        for f in files:
            if f.lower().endswith((".html", ".htm")) and not f.startswith("."):
                found.append((depth, os.path.normpath(os.path.join(rel_d, f)).replace(os.sep, "/")))
        if len(found) > limit * 4:
            break
    found.sort(key=lambda x: (x[0], x[1] != "index.html", x[1]))
    return [p for _, p in found[:limit]]


class PreviewHandler(BaseHTTPRequestHandler):
    server_version = "CoMonsPreview/1"
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        pass

    def reply(self, code, body: bytes, ctype="text/html; charset=utf-8", head=False):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if not head:
            self.wfile.write(body)

    def do_HEAD(self):
        self.do_GET(head=True)

    def do_GET(self, head=False):
        host = (self.headers.get("Host") or "").lower()
        ok = {f"127.0.0.1:{PREVIEW_PORT}", f"localhost:{PREVIEW_PORT}"}
        ok |= {(h.lower().split(":")[0]) + f":{PREVIEW_PORT}" for h in load_config().get("extra_hosts", [])}
        if host not in ok:
            return self.reply(403, b"host not allowed", "text/plain", head)
        u = urlparse(self.path)
        parts = [unquote(x) for x in u.path.split("/") if x]
        pr = find_project(parts[0]) if parts else None
        root = preview_root(pr) if pr else None
        # nothing hidden (.env, .git, .agentroom …) is served
        if any(x.startswith(".") for x in parts[1:]):
            return self.reply(404, b"not found", "text/plain", head)
        if not root and pr and is_host(pr):
            return self.from_host(pr, parts[1:], u, head)
        if not root:
            return self.reply(404, "找不到這個專案的檔案".encode(), "text/plain; charset=utf-8", head)
        real_root = os.path.realpath(root)
        full = os.path.realpath(os.path.join(real_root, *parts[1:]))
        if not (full == real_root or full.startswith(real_root + os.sep)):
            return self.reply(404, b"not found", "text/plain", head)
        if os.path.isdir(full):
            if not u.path.endswith("/"):  # so relative links in the page resolve inside the folder
                self.send_response(301)
                self.send_header("Location", u.path + "/" + (("?" + u.query) if u.query else ""))
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            idx = next((os.path.join(full, n) for n in ("index.html", "index.htm")
                        if os.path.isfile(os.path.join(full, n))), None)
            if not idx:
                return self.reply(200, self.listing(full, parts[1:]), head=head)
            full = idx
        if not os.path.isfile(full):
            return self.reply(404, "找不到這個檔案".encode(), "text/plain; charset=utf-8", head)
        with open(full, "rb") as f:
            data = f.read()
        self.reply(200, data, self.ctype_for(full), head)

    @staticmethod
    def ctype_for(name: str) -> str:
        ctype = mimetypes.guess_type(name)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("application/javascript", "application/json", "image/svg+xml"):
            ctype += "; charset=utf-8"
        if os.path.splitext(name)[1].lower() in (".mjs", ".js"):
            ctype = "text/javascript; charset=utf-8"
        if os.path.splitext(name)[1].lower() in (".py", ".sh", ".md", ".yaml", ".yml", ".toml", ".log", ".swift",
                                                 ".ts", ".tsx", ".jsx", ".css", ".jsonl", ".txt", ".csv", ".bak") \
                and not ctype.startswith(("text/css", "text/javascript", "text/html")):
            ctype = "text/plain; charset=utf-8"  # show source files instead of downloading them
        return ctype

    def from_host(self, pr: dict, rel: list, u, head=False):
        """A project that lives only on the host: the gate reads the file (or folder) there."""
        try:
            data = gate_call("view", {"cwd": pr["path"], "path": "/".join(rel)}, timeout=60, project=pr)
        except GateError as e:
            return self.reply(404, f"{HN()}：{e}".encode(), "text/plain; charset=utf-8", head)
        if not data.startswith(VIEW_DIR_MARK):
            return self.reply(200, data, self.ctype_for(rel[-1] if rel else "index.html"), head)
        if not u.path.endswith("/"):
            self.send_response(301)
            self.send_header("Location", u.path + "/" + (("?" + u.query) if u.query else ""))
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        try:
            entries = json.loads(data[len(VIEW_DIR_MARK):])
        except ValueError:
            entries = []
        idx = next((n for n in ("index.html", "index.htm") if [n, False] in entries), None)
        if idx:
            return self.from_host(pr, rel + [idx], u, head)
        self.reply(200, self.listing(None, rel, entries), head=head)

    def listing(self, full, rel: list, entries=None) -> bytes:
        def e(s):
            return (str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;"))
        items = []
        if entries is None:
            try:
                entries = [[n, os.path.isdir(os.path.join(full, n))] for n in os.listdir(full)]
            except OSError:
                entries = []
        entries = sorted(entries, key=lambda x: (not x[1], x[0].lower()))
        if rel:
            items.append('<li><a href="../">‹ 上一層</a></li>')
        for n, d in entries:
            if n.startswith("."):
                continue
            href = quote(n)
            items.append(f'<li><a href="{e(href)}{"/" if d else ""}">{"📁 " if d else ""}{e(n)}{"/" if d else ""}</a></li>')
        title = "/" + "/".join(rel)
        return (f'<!doctype html><meta charset="utf-8"><title>{e(title)}</title>'
                '<style>body{font:14px/1.7 -apple-system,"PingFang TC",sans-serif;margin:24px;color:#222}'
                'ul{list-style:none;padding:0}a{color:#0a58ca;text-decoration:none}a:hover{text-decoration:underline}'
                '@media(prefers-color-scheme:dark){body{background:#1f2023;color:#ddd}a{color:#8ab4f8}}</style>'
                f'<h3>{e(title)}</h3><p style="color:#888">這個資料夾沒有 index.html</p><ul>{"".join(items)}</ul>').encode()


def start_preview_server():
    global PREVIEW_OK
    try:
        srv = QuietServer((HOST, PREVIEW_PORT), PreviewHandler)
    except OSError as e:
        log(f"preview port {PREVIEW_PORT} unavailable: {e}")
        return
    srv.daemon_threads = True
    PREVIEW_OK = True
    log(f"preview on http://{HOST}:{PREVIEW_PORT}")
    threading.Thread(target=srv.serve_forever, daemon=True).start()


def shutdown(signum, frame):
    """The app is quitting: stop agents that are still working, then exit."""
    with LOCK:
        QUITTING.set()
        turns = list(RUNNING.values()) + [t for t in CLI_TESTS.values() if not t.finished.is_set()]
        for t in turns:
            t.stop()
        guesses = [entry["guess"] for entry in GUESSES.values() if entry["guess"]]
    for guess in guesses:
        guess.cancelled.set()
    deadline = time.monotonic() + QUIT_SECONDS
    for t in turns:
        # Process cleanup and pipe reads share the stop deadline. Let the runner persist the partial
        # reply before exiting. A built-in agent that takes longer is on file already (save_unfinished).
        t.finished.wait(None if t.custom else max(0, deadline - time.monotonic()))
    for guess in guesses:
        guess.gone.wait(max(0, deadline - time.monotonic()))
    log("shutting down")
    os._exit(0)


def recover_interrupted_approvals():
    for project in projects():
        pid = project["id"]
        try:  # This run is about to be offered again, so nobody has to send it again.
            kept = json.loads(unfinished_path(pid).read_text("utf-8"))["run"]["run_id"]
        except (OSError, ValueError, KeyError, TypeError):
            kept = None
        for path in room(pid).glob("approval-*.json"):
            try:
                with path.open(encoding="utf-8") as stream:
                    fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    if not os.path.samestat(os.fstat(stream.fileno()), path.stat()):
                        continue  # the writer published a newer locked snapshot
                    receipt = json.load(stream)
                    rid = receipt["run_id"]
                    if not any(m.get("run_id") == rid for m in messages(pid)):
                        cards = receipt["approvals"]
                        # A refusal or cancellation is persisted before run_chain
                        # can clean the checkout. Never infer this for a delivered grant.
                        card = cards[0] if isinstance(cards, list) and len(cards) == 1 else None
                        if (not is_host(project) and path.name == f"approval-{rid}.json"
                                and isinstance(card, dict) and card.get("operation_type") == "worktree"
                                and card.get("status") in ("pending", "responding", "denied", "cancelled", "expired")
                                and card.get("decision") in (None, "deny")
                                and card.get("project_id") == pid and card.get("run_id") == rid
                                and card.get("agent") == receipt.get("agent")
                                and card.get("request_id") == receipt.get("request_id")):
                            finish_worktree(project, rid, receipt, unstarted=True)
                        for a in cards:
                            if a["status"] in ("pending", "responding"):
                                a["status"] = "unknown" if a.get("remote_target") and a["status"] == "responding" else "expired"
                        receipt.pop("owner", None)  # legacy PID-only receipt
                        ending = ({"interrupted": True, "closed": True} if rid == kept else
                                  {"error": "CoMons 中途關掉了，這次沒有做完。請再送一次。"})
                        append_message(pid, {**receipt, "id": "m_" + rid, "ts": now_ms(),
                                             "role": "agent", "text": "", **ending})
                    path.unlink()
            except (BlockingIOError, FileNotFoundError):
                continue  # active owner, or another service already recovered it
            except (OSError, ValueError, KeyError, TypeError, RecursionError) as exc:
                log(f"could not recover {path.name}: {type(exc).__name__}")


def main():
    DATA.mkdir(parents=True, exist_ok=True)
    try:
        with (DATA / "config.json").open("x", encoding="utf-8") as config:
            config.write(json.dumps(DEFAULT_CONFIG, ensure_ascii=False, indent=2))
    except FileExistsError:
        pass
    errors = []
    _, invalid = custom_agents.registry(load_config(errors)["custom_agents"])
    for error in errors + invalid:
        log(error)
    signal.signal(signal.SIGTERM, shutdown)
    signal.signal(signal.SIGINT, shutdown)
    threading.Thread(target=status_loop, daemon=True).start()
    start_preview_server()
    srv = QuietServer((HOST, PORT), Handler)
    recover_interrupted_approvals()
    if own_unfinished():
        restore_unfinished()
        threading.Thread(target=resume_loop, daemon=True).start()
    srv.daemon_threads = True
    log(f"CoMons listening on http://{HOST}:{PORT}  data={DATA}")
    srv.serve_forever()


if __name__ == "__main__":
    if sys.argv[1:] == ["--login-antigravity"]:
        env = child_env()
        binary = shutil.which(load_config()["agents"]["gemini"].get("bin") or "agy", path=env["PATH"])
        if not binary:
            sys.exit(antigravity_cli.unavailable()["hint"])
        os.chdir(Path.home())
        os.execve(binary, [binary, "login"], env)
    if sys.argv[1:] == ["--login-claude"]:
        env = child_env()
        binary = local_claude_binary(env)
        if not binary:
            sys.exit("找不到已設定的 Claude CLI")
        os.chdir(Path.home())
        os.execve(binary, [binary, "auth", "login"], env)
    main()
