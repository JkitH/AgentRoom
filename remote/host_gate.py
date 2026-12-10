#!/usr/bin/python3
"""AgentRoom gate on the host.

The laptop's AgentRoom logs in with a dedicated SSH key whose authorized_keys entry
forces this script. Whatever command the laptop asks for arrives in SSH_ORIGINAL_COMMAND,
and only these are allowed:

  version                  hermes --version (health check)
  models                   which models and profiles Hermes may be switched to (read-only; see list_models)
  status                   are Claude / Gemini installed and logged in on the host (read-only)
  browse <b64 json>        list the subfolders of a folder, to pick a project   {"path"}
  mkdir <b64 json>         make a new project folder                            {"path","name"}
  fingerprint <b64 json>   folder fingerprint, to wait for Resilio Sync         {"path"}
  run <b64 json>           one agent turn, prompt on stdin
                           {"agent","cwd","session","profile","model","provider","run_id"}
  chat <b64 json>          the same for Hermes only (what older AgentRoom versions send)
  put <b64 json>           save an attachment into a project, file on stdin     {"cwd","name"}
  get <b64 json>           send back an image inside a project                  {"cwd","path"}
  stop <run_id>            stop a running turn
  login-start <b64 json>   start Claude's / Gemini's sign-in on the host, returns the sign-in URL  {"agent"}
  login-code <b64 json>    finish it with the code the sign-in page showed (code on stdin)    {"agent"}
  login-cancel <b64 json>  give up a sign-in that was started                                 {"agent"}
  skills                   the skills installed for Hermes / Claude / Gemini on the host (read-only)
  skill-install <b64 json> install one skill, its folder as .tar.gz on stdin  {"agent","name","category","source"}
  skill-remove <b64 json>  move one installed skill into the backup folder    {"agent","name","category"}

The laptop never sends a command line: each agent's command and its permissions are fixed here.
Project folders must be inside the home folder, outside Library and the hidden folders that
hold settings and keys (see why_not). Projects that live only on the laptop get a scratch folder
under ~/.agentroom-remote/scratch for Hermes.
Installed copy: ~/.agentroom-remote/gate.py (not inside the synced folder on purpose).
"""
import base64
import json
import os
import re
import signal
import subprocess
import sys
import time

HOME = os.path.realpath(os.path.expanduser("~"))
BASE = os.path.join(HOME, ".agentroom-remote")
SYNC_ROOT = os.path.realpath(os.path.join(HOME, "Documents", "GitHub"))
SCRATCH = os.path.join(BASE, "scratch")
RUNS = os.path.join(BASE, "runs")
HERMES = os.path.join(HOME, ".local", "bin", "hermes")
CLAUDE = os.path.join(HOME, ".local", "bin", "claude")
AGY = os.path.join(HOME, ".local", "bin", "agy")
AGY_LOG = os.path.join(HOME, ".gemini", "antigravity-cli", "cli.log")
CLAUDE_TOKEN_FILE = os.path.join(BASE, "claude-token")  # optional: `claude setup-token` output
HERMES_HOME = os.path.join(HOME, ".hermes")
LOG = os.path.join(BASE, "gate.log")
MAX_PROMPT = 4 * 1024 * 1024

sys.path.insert(0, BASE)
from syncstate import fingerprint  # noqa: E402
import attachments as att  # noqa: E402
try:
    import skillpack as sp  # noqa: E402
except ImportError:  # setup_host.sh installs it next to this file
    sp = None
SKILL_BACKUPS = os.path.join(BASE, "skill-backups")

os.environ["PATH"] = ":".join([os.path.join(HOME, ".local/bin"), "/opt/homebrew/bin", "/usr/local/bin",
                               "/usr/bin", "/bin", "/usr/sbin", "/sbin"])
os.environ.setdefault("LANG", "en_US.UTF-8")
os.environ["NO_COLOR"] = "1"
os.environ["TERM"] = "dumb"

# Same as on the laptop (server/adapters.py). The user wants nothing blocked (2026-12-05): Claude and
# Hermes run with approvals off; Gemini (agy) gets every everyday command, shells included.
ALLOWED_COMMANDS = ["ls", "pwd", "cat", "head", "tail", "wc", "grep", "rg", "tree", "diff", "cmp",
                    "ps", "pgrep", "pkill", "kill", "lsof", "which", "stat", "file", "du", "df", "find",
                    "sed", "awk", "sort", "uniq", "cut", "tr", "xargs", "jq", "echo", "printf", "date", "env",
                    "mkdir", "cp", "mv", "rm", "touch", "chmod", "ln", "tar", "zip", "unzip",
                    "python3", "python", "pip3", "pip", "uv", "node", "npm", "npx", "swift", "swiftc", "make",
                    "sqlite3", "curl", "ssh", "scp", "rsync", "open", "osascript", "launchctl", "docker",
                    "git", "gh", "bash", "sh", "zsh"]
GEMINI_ALLOW = [f"command({c})" for c in ALLOWED_COMMANDS]
VIEW_DIR_MARK = b"\x00agentroom-dir\n"  # starts a folder listing in `view` replies (the laptop checks it)

# Hidden folders in the home folder hold settings and keys, so they can't be projects, except
# these code folders. Nothing that contains one of SECRETS can be a project either.
HIDDEN_OK = [".hermes/skills", ".hermes/plugins", ".hermes/scripts", ".hermes/hooks"]
SECRETS = [".hermes/.env", ".hermes/auth.json", ".hermes/secrets", ".ssh", ".gnupg"]
PLACES = [("GitHub（同步到筆電）", SYNC_ROOT),
          ("projects", os.path.join(HOME, "projects")),
          ("apps", os.path.join(HOME, "apps")), ("家目錄", HOME)]
LABELS = {}  # project name when a folder's own name says little


def log(msg):
    try:
        with open(LOG, "a") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + msg + "\n")
    except OSError:
        pass


def fail(msg, code=2):
    log("refused: " + msg)
    sys.stderr.write("agentroom-gate: " + msg + "\n")
    sys.exit(code)


def decode(arg):
    try:
        return json.loads(base64.urlsafe_b64decode(arg.encode()).decode("utf-8"))
    except Exception:
        fail("bad request")


def check(value, pattern, name):
    value = value or ""
    if not re.fullmatch(pattern, value):
        fail("bad " + name)
    return value


def inside(p, root):
    return p == root or p.startswith(root + os.sep)


def why_not(p):
    """Why this folder can't be a project ("" = it can). p is a realpath."""
    if p == HOME:
        return "家目錄本身不能當專案，請選裡面的資料夾"
    if not p.startswith(HOME + os.sep):
        return "只能選家目錄裡面的資料夾"
    rel = p[len(HOME) + 1:]
    top = rel.split(os.sep)[0]
    if top == "Library" or ".Trash" in rel.split(os.sep):
        return "系統資料夾不能當專案"
    if top.startswith(".") and not any(inside(rel, ok) for ok in HIDDEN_OK):
        return "這是放設定和金鑰的隱藏資料夾，不能當專案"
    for s in SECRETS:
        sp = os.path.join(HOME, s)
        if inside(p, sp) or sp.startswith(p + os.sep):
            return "這個資料夾裡有金鑰，不能當專案"
    return ""


def browsable(path):
    """A folder the picker may list: inside home and not one of the secret places."""
    p = os.path.realpath(os.path.expanduser(path or "~"))
    if not inside(p, HOME) or not os.path.isdir(p):
        return None
    if p != HOME and why_not(p) and not any(inside(os.path.join(HOME, ok), p) for ok in HIDDEN_OK):
        return None  # a secret place (but still walk through e.g. ~/.hermes on the way to its code folders)
    return p


def project_dir(path):
    p = os.path.realpath(path or "")
    if os.path.isdir(p) and not why_not(p):
        return p
    return None


def short(p):
    return "~" + p[len(HOME):] if inside(p, HOME) else p


def is_git(p):
    return os.path.exists(os.path.join(p, ".git"))


def browse(req):
    p = browsable(req.get("path"))
    if not p:
        fail("folder not allowed")
    dirs = []
    try:
        names = sorted(os.listdir(p), key=lambda n: n.lower())
    except OSError:
        names = []
    for n in names:
        full = os.path.join(p, n)
        if n.startswith(".") and not any(inside(os.path.join(HOME, ok), os.path.realpath(full)) or
                                         inside(os.path.realpath(full), os.path.join(HOME, ok)) for ok in HIDDEN_OK):
            continue
        if not os.path.isdir(full):
            continue
        real = os.path.realpath(full)
        if not browsable(real):
            continue
        dirs.append({"name": n, "git": is_git(real), "synced": inside(real, SYNC_ROOT), "ok": not why_not(real)})
        if len(dirs) >= 500:
            break
    parent = os.path.dirname(p) if p != HOME else None
    return {"path": p, "short": short(p), "parent": parent, "ok": not why_not(p), "why": why_not(p),
            "synced": inside(p, SYNC_ROOT), "git": is_git(p), "dirs": dirs,
            "places": [{"name": n, "path": x} for n, x in PLACES if os.path.isdir(x)], "label": LABELS.get(p, "")}


def default_route(home=HERMES_HOME):
    """Hermes's own default model/provider, read from the top-level `model:` block of config.yaml
    (no secrets live there; keys are in .env, which this never opens). `home`: a profile's folder."""
    try:
        text = open(os.path.join(home, "config.yaml"), encoding="utf-8").read()
    except OSError:
        return "", ""
    m = re.search(r"^model:[ \t]*\n((?:[ \t]+.*\n?)+)", text, re.M)
    if not m:
        return "", ""
    def field(name):
        f = re.search(r"^[ \t]+" + name + r":[ \t]*['\"]?([^'\"\s#]+)", m.group(1), re.M)
        return f.group(1) if f else ""
    return field("default"), field("provider")


PROFILES_DIR = os.path.join(HERMES_HOME, "profiles")
PROFILE_NAME = r"[a-z0-9][a-z0-9_-]{0,39}"


def profile_home(name):
    """A Hermes profile's own folder (its memories, SOUL.md, skills, sessions); "default" is ~/.hermes."""
    return HERMES_HOME if name == "default" else os.path.join(PROFILES_DIR, name)


def yaml_text(text, key):
    """One top-level `key:` text value of a small YAML file: plain or quoted, maybe folded over
    indented lines (enough for profile.yaml; the host's /usr/bin/python3 has no YAML module)."""
    m = re.search(r"^" + key + r":[ \t]*(.*)\n?((?:[ \t]+\S.*\n?)*)", text, re.M)
    if not m:
        return ""
    first = m.group(1).strip()
    if first in ("|", ">", "|-", ">-"):
        first = ""
    raw = " ".join([first] + [x.strip() for x in m.group(2).splitlines()]).strip()
    if len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in "'\"":
        raw = raw[1:-1].replace("''", "'") if raw[0] == "'" else raw[1:-1].replace('\\"', '"')
    return re.sub(r"\s+", " ", raw).strip()


def active_profile():
    """The profile Hermes uses when none is named (`hermes profile use` sets it)."""
    try:
        name = open(os.path.join(HERMES_HOME, "active_profile"), encoding="utf-8").read().strip()
    except OSError:
        return "default"
    return name if re.fullmatch(PROFILE_NAME, name) else "default"


def profile_names():
    try:
        found = sorted(n for n in os.listdir(PROFILES_DIR) if re.fullmatch(PROFILE_NAME, n) and n != "default"
                       and os.path.isfile(os.path.join(PROFILES_DIR, n, "config.yaml")))
    except OSError:
        found = []
    return ["default"] + found


def list_profiles():
    """Hermes's profiles: each is its own agent with its own memories, persona and skills. Profiles
    Hermes keeps for itself (their description says "never user-facing") are marked internal."""
    out = []
    for name in profile_names():
        home = profile_home(name)
        try:
            meta = open(os.path.join(home, "profile.yaml"), encoding="utf-8").read()
        except OSError:
            meta = ""
        desc = yaml_text(meta, "description")
        model, provider = default_route(home)
        out.append({"name": name, "display": yaml_text(meta, "display_name")[:60], "description": desc[:400],
                    "model": model, "provider": provider, "internal": "never user-facing" in desc.lower()})
    return out


MODEL_ID = r"[A-Za-z0-9._:/@-]{1,120}"
# oMLX models to hide from the picker (e.g. non-chat models), a regex: AGENTROOM_HIDE_MODELS
JUDGE_MODELS = re.compile(os.environ.get("AGENTROOM_HIDE_MODELS") or r"(?!)")


def ollama_models():
    """The Ollama cloud models Hermes lists in its own model picker (Hermes keeps this cache fresh)."""
    try:
        cache = json.load(open(os.path.join(HERMES_HOME, "ollama_cloud_models_cache.json"), encoding="utf-8"))
        return sorted({str(x) for x in cache.get("models", []) if re.fullmatch(MODEL_ID, str(x))})
    except (OSError, ValueError, AttributeError):
        return []


def local_models():
    """Models oMLX on the host can serve (its model folders), with their size on disk. Hermes reaches them
    through its `omlx-local` provider. Loading one takes that much memory on the host."""
    try:
        settings = json.load(open(os.path.join(HOME, ".omlx", "settings.json"), encoding="utf-8"))
        roots = settings.get("model", {}).get("model_dirs") or []
    except (OSError, ValueError, AttributeError):
        return []
    found = {}
    for root in roots:
        root = os.path.expanduser(str(root))
        if not os.path.isdir(root):
            continue
        for a in sorted(os.listdir(root)):
            for d in [os.path.join(root, a)] + [os.path.join(root, a, b) for b in
                                                (sorted(os.listdir(os.path.join(root, a))) if os.path.isdir(os.path.join(root, a)) else [])]:
                name = os.path.basename(d)
                if (os.path.isfile(os.path.join(d, "config.json")) and re.fullmatch(MODEL_ID, name)
                        and not JUDGE_MODELS.match(name) and name not in found):
                    size = 0
                    for dirpath, _, files in os.walk(d):
                        for f in files:
                            try:
                                size += os.stat(os.path.join(dirpath, f)).st_size
                            except OSError:
                                pass
                    found[name] = round(size / 1e9)
    return sorted(found.items())


def anthropic_models():
    """Current-generation Claude models from the list Hermes last fetched with its own Anthropic key
    (provider_models_cache.json). Older generations are left out to keep the menu short."""
    try:
        cache = json.load(open(os.path.join(HERMES_HOME, "provider_models_cache.json"), encoding="utf-8"))
        entry = (cache.get("providers") or cache).get("anthropic") or {}
        ids = entry.get("models", entry) if isinstance(entry, dict) else entry
    except (OSError, ValueError, AttributeError):
        return []
    keep = []
    for x in ids or []:
        m = re.fullmatch(r"claude-(fable|opus|sonnet|haiku)-(\d+)(?:-(\d+))?", str(x))
        if m and int(m.group(2)) >= 5:
            keep.append((["fable", "opus", "sonnet", "haiku"].index(m.group(1)), -int(m.group(2)),
                         -int(m.group(3) or 0), str(x)))
    return [x for *_, x in sorted(keep)]


def list_models():
    model, provider = default_route()
    out = [{"model": x, "provider": "ollama-cloud", "group": "ollama"} for x in ollama_models()]
    out += [{"model": x, "provider": "omlx-local", "group": "local", "size_gb": gb} for x, gb in local_models()]
    out += [{"model": x, "provider": "anthropic", "group": "paid"} for x in anthropic_models()]
    return {"default": {"model": model, "provider": provider}, "models": out,
            "profiles": list_profiles(), "active_profile": active_profile()}


def agent_env(agent):
    """Claude and Gemini run on their own logins (the subscription), never on an API key that
    happens to be in the environment."""
    env = {k: v for k, v in os.environ.items()
           if not (k.startswith("ANTHROPIC_") or k.startswith("CLAUDE") or k.startswith("SSH_"))}
    if agent == "claude":
        try:
            tok = open(CLAUDE_TOKEN_FILE).read().strip()
            if tok:
                env["CLAUDE_CODE_OAUTH_TOKEN"] = tok
        except OSError:
            pass
    return env


def agent_status():
    out = {}
    if not os.path.exists(CLAUDE):
        out["claude"] = {"state": "missing"}
    else:
        try:
            r = subprocess.run([CLAUDE, "auth", "status"], capture_output=True, text=True, timeout=25,
                               env=agent_env("claude"), stdin=subprocess.DEVNULL)
            ok = bool(json.loads(r.stdout).get("loggedIn"))
        except Exception:
            ok = False
        out["claude"] = {"state": "ok" if ok else "login"}
    if not os.path.exists(AGY):
        out["gemini"] = {"state": "missing"}
    else:
        try:
            r = subprocess.run([AGY, "models"], capture_output=True, text=True, timeout=30,
                               env=agent_env("gemini"), stdin=subprocess.DEVNULL)
            blob = (r.stdout + r.stderr).lower()
            if "sign in" in blob or "authentication required" in blob:
                out["gemini"] = {"state": "login"}
            else:
                models = []
                for line in r.stdout.splitlines():
                    mid, _, label = line.strip().partition("\t")
                    if mid and not mid.startswith("claude") and " " not in mid:
                        models.append([mid, label.strip() or mid])
                out["gemini"] = {"state": "ok", "models": models[:40]}
        except Exception:
            out["gemini"] = {"state": "error"}
    return out


# ------------------------------------------------------------------ sign-in from AgentRoom
# the host's login keychain is locked in SSH sessions, and both CLIs' sign-in screens show a long URL
# that is hard to copy out of a terminal. So the gate runs the sign-in itself, in a pseudo-terminal
# owned by a small background worker: it hands the URL to AgentRoom (which opens it on the laptop), takes
# back the code the page shows, and keeps what the CLI produces where an SSH session can read it:
# Claude's one-year subscription token in CLAUDE_TOKEN_FILE, agy's own token file.

LOGIN_DIR = os.path.join(BASE, "login")
BAD_CODE = ("授權碼沒有被接受（可能沒複製完整、過期了，或是上一次登入的網頁）。"
            "請關掉這個視窗，重按「登入」，用新打開的網頁再來一次")
ANSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b[=>()][0-9A-Za-z]?")
URL_START = {"claude": ("https://claude.com/", "https://claude.ai/"), "gemini": ("https://accounts.google.com/",)}


def login_paths(agent):
    d = os.path.join(LOGIN_DIR, agent)
    return d, {k: os.path.join(d, k) for k in ("pid", "url", "code", "result")}


def write_private(path, text):
    tmp = path + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(text)
    os.replace(tmp, path)


def login_cancel(agent):
    d, f = login_paths(agent)
    try:
        os.killpg(int(open(f["pid"]).read().strip()), signal.SIGTERM)
    except (OSError, ValueError):
        pass
    for k in ("pid", "url", "code", "result"):
        try:
            os.remove(f[k])
        except OSError:
            pass


def login_start(agent):
    d, f = login_paths(agent)
    # a login still waiting for its code (the window was closed or the app restarted): hand back the same
    # page, so a code the user already has still works
    try:
        os.kill(int(open(f["pid"]).read().strip()), 0)
        if (os.path.exists(f["url"]) and not os.path.exists(f["code"])
                and time.time() - os.path.getmtime(f["url"]) < 540):
            return {"url": open(f["url"]).read().strip(), "resumed": True}
    except (OSError, ValueError):
        pass
    login_cancel(agent)
    os.makedirs(LOGIN_DIR, mode=0o700, exist_ok=True)
    os.chmod(LOGIN_DIR, 0o700)
    os.makedirs(d, mode=0o700, exist_ok=True)
    subprocess.Popen(["/usr/bin/python3", os.path.abspath(__file__), "--login-worker", agent],
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     start_new_session=True, cwd=HOME)
    t0 = time.time()
    while time.time() - t0 < 45:
        for k in ("url", "result"):
            if os.path.exists(f[k]):
                if k == "url":
                    return {"url": open(f["url"]).read().strip()}
                return json.load(open(f["result"]))
        time.sleep(0.3)
    login_cancel(agent)
    return {"ok": False, "error": "主機上的登入畫面 45 秒都沒出現"}


def login_code(agent, code):
    d, f = login_paths(agent)
    if not os.path.exists(f["pid"]):
        return {"ok": False, "error": "登入已經逾時或被取消了，請重新按一次「登入」"}
    write_private(f["code"], code)
    t0 = time.time()
    while time.time() - t0 < 150:
        if os.path.exists(f["result"]):
            res = json.load(open(f["result"]))
            login_cancel(agent)
            return res
        time.sleep(0.5)
    login_cancel(agent)
    return {"ok": False, "error": "送出授權碼後兩分半都沒有結果"}


def login_worker(agent):
    """Runs detached. Drives `claude setup-token` / `agy` in a pseudo-terminal 1000 columns wide,
    so URLs and the token come out on one line each."""
    import fcntl, pty, select, struct, termios
    d, f = login_paths(agent)
    write_private(f["pid"], str(os.getpid()))
    argv = [CLAUDE, "setup-token"] if agent == "claude" else [AGY]
    env = {k: v for k, v in os.environ.items() if not (k.startswith(("ANTHROPIC_", "CLAUDE")))}
    env.update(TERM="xterm-256color", COLUMNS="1000", LINES="60", BROWSER="/usr/bin/true")
    pid, fd = pty.fork()
    if pid == 0:
        fcntl.ioctl(0, termios.TIOCSWINSZ, struct.pack("HHHH", 60, 1000, 0, 0))
        os.chdir(HOME)
        os.execve(argv[0], argv, env)
    buf = ""

    def pump(seconds, until=None):
        nonlocal buf
        end = time.time() + seconds
        while time.time() < end:
            r, _, _ = select.select([fd], [], [], 0.3)
            if r:
                try:
                    chunk = os.read(fd, 65536)
                except OSError:
                    return False
                if not chunk:
                    return False
                text = chunk.decode("utf-8", "replace")
                text = re.sub(r"\x1b\[(\d*)C", lambda m: " " * int(m.group(1) or 1), text)  # Ink moves the cursor instead of printing spaces
                buf += ANSI.sub("", text).replace("\r", "\n")
            if until and until():
                return True
        return False

    def finish(res):
        write_private(f["result"], json.dumps(res, ensure_ascii=False))
        try:
            os.kill(pid, signal.SIGTERM)
            time.sleep(1)
            os.kill(pid, signal.SIGKILL)
        except OSError:
            pass
        try:
            os.remove(f["pid"])
        except OSError:
            pass
        sys.exit(0)

    def find_url():
        for m in re.finditer(r"https://[^\s\x00-\x1f]+", buf):
            if m.group(0).startswith(URL_START[agent]) and ("oauth" in m.group(0) or "auth?" in m.group(0)):
                return m.group(0)
        return None

    if agent == "gemini":
        pump(25, lambda: "login method" in buf or "Google OAuth" in buf or "Type" in buf[-400:])
        if "login method" not in buf and "Google OAuth" not in buf:
            finish({"ok": False, "error": "主機上的 Gemini 沒有出現登入選單（可能已經登入了，按「重新檢查」看看）"})
        os.write(fd, b"\r")  # 1. Google OAuth
    if not pump(30, lambda: bool(find_url())):
        finish({"ok": False, "error": "主機上沒有出現登入網址：" + buf.strip()[-200:]})
    write_private(f["url"], find_url())
    mark = len(buf)
    t0 = time.time()
    while not os.path.exists(f["code"]):  # wait for the user (10 minutes)
        pump(1)
        if time.time() - t0 > 600:
            finish({"ok": False, "error": "十分鐘內沒有收到授權碼，登入已取消"})
    code = open(f["code"]).read().strip()
    os.remove(f["code"])
    os.write(fd, code.encode() + b"\r")
    if agent == "claude":
        tok_re = re.compile(r"sk-ant-oat01-[A-Za-z0-9_-]{20,}")
        pump(90, lambda: bool(tok_re.search(buf[mark:])) or re.search(r"(?i)(invalid|error|failed)", buf[mark:]))
        m = tok_re.search(buf[mark:])
        if not m and re.search(r"(?i)(wasn.t accepted|invalid.?code|oauth error)", buf[mark:]):
            finish({"ok": False, "error": BAD_CODE})
        if not m:
            tail = [l.strip() for l in buf[mark:].splitlines() if l.strip()]
            finish({"ok": False, "error": "沒有拿到 token：" + (" / ".join(tail[-3:])[:240] or "Claude 沒有回應")})
        write_private(CLAUDE_TOKEN_FILE, m.group(0))
        r = subprocess.run([CLAUDE, "-p", "--model", "haiku", "只回覆 OK 兩個字母"], capture_output=True, text=True,
                           timeout=90, env=agent_env("claude"), cwd="/tmp", stdin=subprocess.DEVNULL)
        log("login claude: token saved, check " + ("ok" if "OK" in r.stdout else "failed"))
        finish({"ok": "OK" in r.stdout,
                "error": "" if "OK" in r.stdout else "token 存好了，但試跑失敗：" + (r.stdout + r.stderr).strip()[-200:]})
    # agy: give it time to finish, then leave and check with a fresh `agy models`
    pump(40, lambda: re.search(r"(?i)(signed in|logged in|welcome|invalid|error|failed)", buf[mark:]))
    for keys in (b"/quit\r", b"\x03", b"\x03"):
        try:
            os.write(fd, keys)
        except OSError:
            break
        pump(1.5)
    st = agent_status().get("gemini", {}).get("state")
    log("login gemini: " + str(st))
    if st == "ok":
        finish({"ok": True})
    if re.search(r"(?i)(invalid|expired|wasn.t accepted|bad request|invalid_grant)", buf[mark:]):
        finish({"ok": False, "error": BAD_CODE})
    tail = [l.strip() for l in buf[mark:].splitlines() if l.strip()]
    finish({"ok": False, "error": "Gemini 還是沒登入：" + (" / ".join(tail[-3:])[:240] or "沒有回應")})


def agy_model(started):
    """agy's stream doesn't say which model answered; its newest log does (see the laptop's adapters)."""
    try:
        if os.path.getmtime(AGY_LOG) < started - 1:
            return ""
        blob = open(AGY_LOG, encoding="utf-8", errors="replace").read()
    except OSError:
        return ""
    if "Print mode: starting" not in blob:
        return ""
    found = re.findall(r'selected model override to backend: label="([^"]+)"', blob)
    return found[-1] if found else ""


# Keep identical to WORK_STANDARD in server/adapters.py (Claude's appended system prompt).
WORK_STANDARD = ("你在 AgentRoom 裡替使用者做正式工作，不是快問快答。用你在自己 App 裡的標準做事："
                 "先看懂相關檔案與脈絡再動手；需要時用你的 skills、子代理、搜尋與工具；"
                 "改完要實際執行、測試或截圖驗證，確認做完才回報；做不到或沒驗證的部分直接說明。"
                 "不要因為在背景（非互動）模式就縮短思考或省略步驟。")


def run_turn(req, agent):
    run_id = check(req.get("run_id"), r"[a-f0-9]{8,40}", "run id")
    session = check(req.get("session"), r"[A-Za-z0-9_.:-]{0,200}", "session")
    model = check(req.get("model"), r"[A-Za-z0-9._:/@-]{0,120}", "model")
    effort = req.get("effort") or "high"  # same default as the laptop (server/adapters.py DEFAULT_EFFORT)
    if effort not in ("low", "medium", "high", "xhigh", "max"):
        fail("bad effort")
    cwd = req.get("cwd") or ""
    if agent == "hermes" and cwd.startswith("scratch:"):
        key = check(cwd[8:], r"[a-f0-9]{6,40}", "scratch id")
        cwd = os.path.join(SCRATCH, key)
        os.makedirs(cwd, exist_ok=True)
    else:
        cwd = project_dir(cwd)
        if not cwd:
            fail("folder not allowed")
    env, stdin = None, None  # None: inherit (the prompt comes straight from the laptop on stdin)
    if agent == "hermes":
        profile = check(req.get("profile"), r"(" + PROFILE_NAME + r")?", "profile")
        if profile and not os.path.isfile(os.path.join(profile_home(profile), "config.yaml")):
            fail("no such Hermes profile: " + profile)
        provider = check(req.get("provider"), r"[a-z0-9._-]{0,60}", "provider")
        argv = [HERMES]
        if profile:
            argv += ["--profile", profile]
        argv += ["chat", "--query-file", "-", "--oneshot", "--format", "stream-json", "--in", cwd, "--source", "tool"]
        if model:
            argv += ["--model", model]
            if provider:
                argv += ["--provider", provider]
        if session:
            argv += ["--resume", session]
        env = dict(os.environ, HERMES_YOLO_MODE="1")  # skip Hermes' dangerous-command approvals
    elif agent == "claude":
        # The user wants nothing blocked (2026-12-05): full access, no approval prompts.
        argv = [CLAUDE, "-p", "--output-format", "stream-json", "--verbose", "--include-partial-messages",
                "--permission-mode", "bypassPermissions", "--effort", effort,
                "--append-system-prompt", WORK_STANDARD]
        if model:
            argv += ["--model", model]
        if session:
            argv += ["--resume", session]
        env = agent_env("claude")
    elif agent == "gemini":
        prompt = sys.stdin.buffer.read(MAX_PROMPT + 1)
        if len(prompt) > MAX_PROMPT:
            fail("prompt too long")
        argv = [AGY, "--output-format", "stream-json", "--mode", "accept-edits",
                "--dangerously-skip-permissions",
                "--settings", json.dumps({"permissions": {"allow": GEMINI_ALLOW}})]
        if model:
            argv += ["--model", model]
        if not re.search(r"-(low|medium|high|xhigh|max)$", model):
            argv += ["--effort", effort]  # a model like gemini-4-x-high already carries its effort (agy refuses both)
        if session:
            argv += ["--conversation", session]
        argv += ["-p", prompt.decode("utf-8", "replace")]
        env, stdin = agent_env("gemini"), subprocess.DEVNULL
    else:
        fail("unknown agent")
    os.makedirs(RUNS, exist_ok=True)
    log(f"run {agent} run={run_id} cwd={cwd} resume={bool(session)} model={model or '-'}"
        + (f" profile={req.get('profile')}" if agent == "hermes" and req.get("profile") else ""))
    started = time.time()
    try:
        proc = subprocess.Popen(argv, cwd=cwd, start_new_session=True, env=env, stdin=stdin)  # stdout passes through
    except OSError as e:
        fail(f"{agent} not installed on the host ({e.strerror})", 127)
    pidfile = os.path.join(RUNS, run_id + ".pid")
    with open(pidfile, "w") as f:
        f.write(str(proc.pid))
    try:
        code = proc.wait()
    finally:
        try:
            os.remove(pidfile)
        except OSError:
            pass
    if agent == "gemini":
        label = agy_model(started)
        if label:
            sys.stdout.write(json.dumps({"agentroom": "model", "model": label}) + "\n")
            sys.stdout.flush()
    log(f"run {agent} run={run_id} exit={code}")
    sys.exit(code)


def main():
    raw = os.environ.get("SSH_ORIGINAL_COMMAND", "").strip()
    parts = raw.split(" ", 1)
    cmd, arg = parts[0], (parts[1] if len(parts) > 1 else "")

    if cmd == "version":
        os.execv(HERMES, [HERMES, "--version"])

    if cmd == "models":
        print(json.dumps(list_models()))
        return

    if cmd == "status":
        print(json.dumps(agent_status()))
        return

    if cmd == "browse":
        print(json.dumps(browse(decode(arg)), ensure_ascii=False))
        return

    if cmd == "mkdir":
        req = decode(arg)
        parent = browsable(req.get("path"))
        name = (req.get("name") or "").strip()
        if not parent or not re.fullmatch(r"[^/\x00-\x1f]{1,80}", name) or name.startswith(".") or name in ("..",):
            fail("bad folder name")
        new = os.path.join(parent, name)
        if why_not(new):
            fail("no new folders here")
        try:
            os.mkdir(new, 0o755)
        except FileExistsError:
            fail("folder exists")
        log("mkdir " + new)
        print(json.dumps({"path": new}, ensure_ascii=False))
        return

    if cmd == "fingerprint":
        req = decode(arg)
        p = os.path.realpath(req.get("path") or "")
        if not (inside(p, SYNC_ROOT) and os.path.isdir(p)):
            fail("folder not in the synced GitHub folder")
        print(json.dumps(fingerprint(p)))
        return

    if cmd == "put":
        req = decode(arg)
        cwd = project_dir(req.get("cwd"))
        if not cwd:
            fail("folder not allowed")
        data = sys.stdin.buffer.read(att.MAX_BYTES + 1)
        if not data or len(data) > att.MAX_BYTES:
            fail("file empty or too big")
        rec = att.save(cwd, str(req.get("name") or "file"), data)
        log(f"put {cwd}/{rec['path']} {rec['size']}")
        print(json.dumps(rec, ensure_ascii=False))
        return

    if cmd == "view":  # the laptop's preview of a project that lives only on the host
        req = decode(arg)
        cwd = project_dir(req.get("cwd"))
        if not cwd:
            fail("folder not allowed")
        parts = [x for x in str(req.get("path") or "").split("/") if x]
        if any(x.startswith(".") for x in parts):  # nothing hidden (.env, .git, .agentroom …)
            fail("not found")
        full = os.path.realpath(os.path.join(cwd, *parts))
        if not (full == cwd or inside(full, cwd)):
            fail("not found")
        kind = req.get("kind")
        if kind == "pages":  # HTML pages, shallowest first, for the address suggestions
            skip = {"node_modules", ".git", ".venv", "venv", "__pycache__", "dist-newstyle", "Pods", "DerivedData"}
            found = []
            for d, dirs, files in os.walk(cwd):
                rel_d = os.path.relpath(d, cwd)
                depth = 0 if rel_d == "." else rel_d.count(os.sep) + 1
                dirs[:] = sorted(x for x in dirs if not x.startswith(".") and x not in skip) if depth < 4 else []
                found += [(depth, os.path.normpath(os.path.join(rel_d, f))) for f in files
                          if f.lower().endswith((".html", ".htm")) and not f.startswith(".")]
                if len(found) > 240:
                    break
            found.sort(key=lambda x: (x[0], x[1] != "index.html", x[1]))
            print(json.dumps([p for _, p in found[:60]], ensure_ascii=False))
        elif os.path.isdir(full):
            try:
                names = [n for n in os.listdir(full) if not n.startswith(".")]
            except OSError:
                names = []
            listing = [[n, os.path.isdir(os.path.join(full, n))] for n in names]
            sys.stdout.buffer.write(VIEW_DIR_MARK + json.dumps(listing, ensure_ascii=False).encode())
        elif os.path.isfile(full) and os.path.getsize(full) <= att.MAX_BYTES:
            with open(full, "rb") as f:
                sys.stdout.buffer.write(f.read())
        else:
            fail("not found")
        return

    if cmd == "get":
        req = decode(arg)
        cwd = project_dir(req.get("cwd"))
        full, _ = att.resolve(cwd, str(req.get("path") or "")) if cwd else (None, None)
        if not full or os.path.getsize(full) > att.MAX_BYTES:
            fail("not found")
        with open(full, "rb") as f:
            sys.stdout.buffer.write(f.read())
        return

    if cmd == "stop":
        run_id = check(arg, r"[a-f0-9]{8,40}", "run id")
        pidfile = os.path.join(RUNS, run_id + ".pid")
        try:
            pgid = int(open(pidfile).read().strip())
            os.killpg(pgid, signal.SIGTERM)
            time.sleep(3)
            try:
                os.killpg(pgid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            log("stopped " + run_id)
        except (OSError, ValueError):
            pass
        return

    if cmd in ("login-start", "login-code", "login-cancel"):
        agent = check(decode(arg).get("agent"), r"claude|gemini", "agent")
        if cmd == "login-start":
            log("login-start " + agent)
            res = login_start(agent)
        elif cmd == "login-code":
            code = sys.stdin.read(4000).strip()
            if not re.fullmatch(r"[\x21-\x7e]{4,3000}", code):
                fail("bad code")
            log("login-code " + agent)
            res = login_code(agent, code)
        else:
            login_cancel(agent)
            res = {"ok": True}
        print(json.dumps(res, ensure_ascii=False))
        return

    if cmd in ("skills", "skill-install", "skill-remove"):
        if sp is None:
            fail("skillpack missing: run setup_host.sh again")
        if cmd == "skills":
            out = {a: sp.list_installed(a, HOME) for a in ("hermes", "claude", "gemini")}
            # each Hermes profile has its own skills folder (the "/" menu follows the project's profile)
            out["hermes_profiles"] = {n: sp.list_dir(os.path.join(profile_home(n), "skills"), categories=True)
                                      for n in profile_names() if n != "default"}
            print(json.dumps(out, ensure_ascii=False))
            return
        req = decode(arg)
        agent = check(req.get("agent"), r"claude|hermes|gemini", "agent")
        name = check(req.get("name"), sp.NAME_RE.pattern, "skill name")
        category = check(req.get("category"), r"(" + sp.CATEGORY_RE.pattern + r")?", "category")
        try:
            if cmd == "skill-install":
                data = sys.stdin.buffer.read(sp.MAX_TOTAL + 1)
                if not data or len(data) > sp.MAX_TOTAL:
                    fail("file empty or too big")
                files = sp.read_archive(data)
                res = sp.install(files, agent, HOME, name, category, SKILL_BACKUPS, str(req.get("source") or ""))
            else:
                res = sp.remove(agent, HOME, name, category, SKILL_BACKUPS)
        except sp.SkillError as e:
            fail(str(e))
        log(f"{cmd} {agent} {category}/{name} -> {res}")
        res = {k: short(v) if isinstance(v, str) else v for k, v in res.items()}
        print(json.dumps(res, ensure_ascii=False))
        return

    if cmd == "run":
        req = decode(arg)
        run_turn(req, check(req.get("agent"), r"claude|hermes|gemini", "agent"))

    if cmd == "chat":
        run_turn(decode(arg), "hermes")

    fail("command not allowed: " + cmd[:40])


if __name__ == "__main__":
    os.makedirs(BASE, exist_ok=True)
    if sys.argv[1:2] == ["--login-worker"] and sys.argv[2:3] in (["claude"], ["gemini"]):
        login_worker(sys.argv[2])  # started by login_start, never reachable over SSH (the key forces no arguments)
    main()
