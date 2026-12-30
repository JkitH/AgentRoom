#!/usr/bin/python3
"""AgentRoom gate on the host.

The laptop's AgentRoom logs in with a dedicated SSH key whose authorized_keys entry
forces this script. Whatever command the laptop asks for arrives in SSH_ORIGINAL_COMMAND,
and only these are allowed:

  version                  hermes --version (health check)
  models                   which models and profiles Hermes may be switched to (read-only; see list_models)
  status                   check installed agents and their SSH approval support
  approval-probe           verify the selected agent handshake and return the current pairing
  run-interactive <b64>    one built-in agent turn with SSH approvals
  browse <b64 json>        list the subfolders of a folder, to pick a project   {"path"}
  mkdir <b64 json>         make a new project folder                            {"path","name"}
  fingerprint <b64 json>   folder fingerprint, to wait for Resilio Sync         {"path"}
  run / chat               legacy single-agent verbs are refused
  group-probe              verify the pairing supports restricted parallel turns
  run-group <b64 json>     one reader or one separately approved writer
  worktree-review <b64>    prepare worktrees, inspect snapshots or apply a review decision
  stop-analysis <run_id>   cancel an individual parallel turn, including during SSH startup
  put <b64 json>           save an attachment into a project, file on stdin     {"cwd","name"}
  get <b64 json>           send back an image inside a project                  {"cwd","path"}
  stop <run_id>            stop a running turn
  login-start <b64 json>   start Claude's / Antigravity's sign-in on the host, returns the sign-in URL  {"agent"}
  login-code <b64 json>    finish it with the code the sign-in page showed (code on stdin)    {"agent"}
  login-cancel <b64 json>  give up a sign-in that was started                                 {"agent"}
  skills                   the skills installed for Hermes / Claude / Antigravity on the host (read-only)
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
import shutil
import signal
import subprocess
import sys
import time

HOME = os.path.realpath(os.path.expanduser("~"))
BASE = os.path.join(HOME, ".agentroom-remote")
SCRATCH = os.path.join(BASE, "scratch")
RUNS = os.path.join(BASE, "runs")
HERMES = os.path.join(HOME, ".local", "bin", "hermes")
CLAUDE = os.path.join(HOME, ".local", "bin", "claude")
AGY_LOG = os.path.join(HOME, ".gemini", "antigravity-cli", "cli.log")
CLAUDE_TOKEN_FILE = os.path.join(BASE, "claude-token")  # optional: `claude setup-token` output
HERMES_HOME = os.path.join(HOME, ".hermes")
LOG = os.path.join(BASE, "gate.log")
MAX_PROMPT = 4 * 1024 * 1024

sys.path.insert(0, BASE)
from agent_capabilities import AGENTS, GATE_FLAGS, GATE_VERSION, SSH_APPROVAL_AGENTS, supports
import antigravity_cli
import worktree_reviews as wt
import claude_cli
import codex_cli
import handoff
import hermes_model
import hermes_worktree
try:
    import ssh_group
except (ImportError, SyntaxError):
    ssh_group = None
try:
    import interactive
except (ImportError, SyntaxError):
    interactive = None  # an incomplete upgrade can still browse and re-pair
from project_folders import SYNC_ROOT, browse, browsable, inside, project_dir, short, why_not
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
AGY = shutil.which("agy") or os.path.join(HOME, ".local", "bin", "agy")

VIEW_DIR_MARK = b"\x00agentroom-dir\n"  # starts a folder listing in `view` replies (the laptop checks it)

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


def refuse_folder(path):
    """Before a turn starts. The exit code tells AgentRoom that nothing ran."""
    from ssh_protocol import FOLDER_REFUSED
    log("folder: " + repr(path)[:300])
    fail("folder not allowed", FOLDER_REFUSED)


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


def default_route(home=HERMES_HOME):
    route = hermes_model.config_route(home)
    return route.get("model", ""), route.get("provider", "")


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


def list_models(current_only=False):
    model, provider = default_route()
    if current_only:
        return {"default": {"model": model, "provider": provider}, "profiles": list_profiles(),
                "active_profile": active_profile()}
    out = [{"model": x, "provider": "ollama-cloud", "group": "ollama"} for x in ollama_models()]
    out += [{"model": x, "provider": "omlx-local", "group": "local", "size_gb": gb} for x, gb in local_models()]
    out += [{"model": x, "provider": "anthropic", "group": "paid"} for x in anthropic_models()]
    return {"default": {"model": model, "provider": provider}, "models": out,
            "profiles": list_profiles(), "active_profile": active_profile()}


def agent_env(agent):
    """Claude and Antigravity run on their own logins (the subscription), never on an API key that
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


def hermes_env(profile):
    env = agent_env("hermes")
    env.pop("HERMES_YOLO_MODE", None)
    env["HERMES_HOME"] = profile_home(profile)
    return env


def profile_signature(home):
    result = []
    for name in ("config.yaml", "profile.yaml"):
        try:
            stat = os.stat(os.path.join(home, name))
            result.append((stat.st_dev, stat.st_ino, stat.st_mtime_ns))
        except FileNotFoundError:
            result.append(None)
    return result


def valid_profile(name, use_default):
    if not (isinstance(name, str) and re.fullmatch(PROFILE_NAME, name) and type(use_default) is bool):
        return False
    if use_default and name != active_profile():
        return False
    home = profile_home(name)
    return (os.path.realpath(home) == home and name in profile_names()
            and any(p["name"] == name and not p["internal"] for p in list_profiles()))


def claude_logged_in():
    try:
        r = subprocess.run([CLAUDE, "auth", "status"], capture_output=True, text=True, timeout=25,
                           env=agent_env("claude"), stdin=subprocess.DEVNULL)
        return json.loads(r.stdout).get("loggedIn") is True
    except (OSError, subprocess.SubprocessError, ValueError, AttributeError):
        return False


def interactive_status(agent, *, probe=True, profile="default"):
    if not interactive or agent not in SSH_APPROVAL_AGENTS:
        return None
    try:
        if agent == "claude":
            if not os.access(CLAUDE, os.X_OK) or (probe and not claude_cli.catalog(
                    CLAUDE, agent_env(agent), probe_approval=True)):
                return None
        elif agent == "hermes":
            if not interactive.hermes_command(HERMES, hermes_env(profile), probe=probe):
                return None
        elif agent == "gemini":
            if (not interactive.antigravity_acp or not shutil.which(AGY)
                    or (probe and not interactive.antigravity_acp.probe(AGY, agent_env(agent)))):
                return None
        else:
            binary = codex_cli.executable()
            if not binary or (probe and not interactive.codex_stdio.probe(binary, agent_env(agent))):
                return None
        return interactive.capability(BASE)
    except (OSError, ValueError, KeyError):
        return None


def group_status():
    try:
        if interactive and ssh_group and hasattr(wt, "launch_info"):
            return interactive.capability(BASE)
    except (OSError, ValueError):
        pass
    return None


def agent_status():
    out = {"codex": codex_cli.status(codex_cli.executable(), agent_env("codex"))}
    if out["codex"]["state"] == "ok":
        out["codex"]["ssh_approval"] = interactive_status("codex")
    if not os.path.exists(CLAUDE):
        out["claude"] = {"state": "missing"}
    else:
        ok = claude_logged_in()
        out["claude"] = {"state": "ok" if ok else "login"}
        if ok:
            out["claude"].update(claude_cli.catalog(CLAUDE, agent_env("claude")))
            info = out["claude"]["ssh_approval"] = interactive_status("claude")
            out["claude"]["can_delegate"] = bool(info and info == out["codex"].get("ssh_approval"))
    agy = antigravity_cli.status(shutil.which(AGY), agent_env("gemini"))
    if agy["state"] == "ok":
        agy["ssh_approval"] = interactive_status("gemini")
    if "model_list" in agy:
        agy["models"] = agy.pop("model_list")
    out["gemini"] = agy
    out["hermes"] = {"state": "ok" if os.access(HERMES, os.X_OK) else "missing"}
    if out["hermes"]["state"] == "ok":
        out["hermes"].update(ssh_approval=interactive_status("hermes"), scratch_root=SCRATCH)
    group = group_status()
    for agent, status in out.items():
        status["group_approval"] = group
        status.update({GATE_FLAGS[op]: True for op in AGENTS[agent]["capabilities"]})
    isolation = hermes_isolation() if out["hermes"]["state"] == "ok" else ""
    for op in AGENTS["hermes"]["capabilities"]:
        out["hermes"][GATE_FLAGS[op]] = bool(isolation)
    if out["hermes"]["state"] == "ok" and hermes_worktree.available() and not isolation:
        out["hermes"]["unconfined"] = True
    return out


def hermes_isolation(profile="default"):
    """How an unattended Hermes turn is kept to one folder on this host, or "" when nothing does."""
    kind = interactive.hermes_isolation(HERMES, hermes_env(profile)) if interactive else ""
    return "" if kind == "process" and not hermes_worktree.available() else kind


def group_agent(req, operation):
    agent = req.get("agent")
    if not supports(agent, operation):
        fail("agent does not support " + operation)
    return agent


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
            finish({"ok": False, "error": "主機上的 Antigravity 沒有出現登入選單（可能已經登入了，按「重新檢查」看看）"})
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
    finish({"ok": False, "error": "Antigravity 還是沒登入：" + (" / ".join(tail[-3:])[:240] or "沒有回應")})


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


def run_turn(req, agent, analysis=False, workspace=None, direct=False, controlled=False, group=None, files_only=False):
    run_id = check(req.get("run_id"), r"[a-f0-9]{8,40}", "run id")
    session = check(req.get("session"), r"[A-Za-z0-9_.:-]{0,200}", "session")
    model_pattern = r"[A-Za-z0-9._:/@-]{0,120}" + (r"(?:\[1m\])?" if agent == "claude" else "")
    model = check(req.get("model"), model_pattern, "model")
    effort = req.get("effort", "" if agent == "codex" else "high")
    allowed_efforts = ("", "low", "medium", "high", "xhigh", "max")
    if agent == "codex":
        allowed_efforts += ("none", "minimal", "ultra")
    if effort not in allowed_efforts:
        fail("bad effort")
    cwd = req.get("cwd") or ""
    if agent == "hermes" and controlled and req.get("scratch_id"):
        key = check(req["scratch_id"], r"[a-f0-9]{6,40}", "scratch id")
        if cwd != os.path.join(SCRATCH, key) or os.path.realpath(cwd) != cwd:
            fail("invalid scratch folder")
        os.makedirs(cwd, exist_ok=True, mode=0o700)
    else:
        cwd = workspace[0] if workspace else project_dir(cwd)
        if not cwd:
            refuse_folder(req.get("cwd"))
    env = None
    profile_current = None
    if agent == "hermes" and controlled:
        profile = req.get("profile")
        use_default = req.get("use_default")
        if not valid_profile(profile, use_default) or model or effort:
            fail("invalid Hermes profile or override")
        env = hermes_env(profile)
        env["TERMINAL_CWD"] = cwd
        argv = interactive.hermes_command(HERMES, env, probe=False)
        if not argv:
            fail("Hermes approval gateway unavailable")
        home = profile_home(profile)
        signature = profile_signature(home)

        def profile_current():
            return ((not use_default or active_profile() == profile)
                    and os.path.realpath(home) == home and profile_signature(home) == signature)
    elif agent == "hermes":
        if not analysis:
            fail("Hermes requires an updated AgentRoom client with SSH approvals")
        profile = check(req.get("profile"), r"(" + PROFILE_NAME + r")?", "profile")
        if profile != "default" and not os.path.isfile(os.path.join(profile_home(profile), "config.yaml")):
            fail("no such Hermes profile: " + profile)
        provider = check(req.get("provider"), r"[a-z0-9._-]{0,60}", "provider")
        env = hermes_env(profile)
        if files_only:
            turn = {"cwd": cwd, "session": session, "profile": profile, "model": model, "provider": provider}
            argv = interactive.hermes_files_only(HERMES, env, turn, write=bool(workspace or direct))
        else:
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
            argv = hermes_worktree.command(argv, cwd, HERMES_HOME, readonly=not (workspace or direct))
    elif agent == "codex":
        binary = codex_cli.executable()
        if not binary:
            fail("Codex CLI is not installed")
        if controlled:
            argv = [binary, "app-server"]
        elif analysis:
            argv = codex_cli.command(binary, session, model, effort, analysis, bool(workspace) or direct)
        else:
            fail("Codex requires an updated AgentRoom client with SSH approvals")
        env = agent_env("codex")
    elif agent == "claude":
        argv = [CLAUDE, "-p", "--output-format", "stream-json", "--verbose", "--include-partial-messages"]
        if analysis:
            argv += claude_cli.analysis_flags(cwd if workspace or direct else None)
        elif controlled:
            argv += ["--permission-mode", "default", "--input-format", "stream-json",
                     "--permission-prompt-tool", "stdio"]
            argv += handoff.flags(WORK_STANDARD, req.get("allow_handoff") is True)
        else:
            fail("Claude requires an updated AgentRoom client with SSH approvals")
        argv += claude_cli.reasoning_flags(effort, req.get("ultracode"))
        if model:
            argv += ["--model", model]
        if session:
            argv += ["--resume", session]
        env = agent_env("claude")
    elif agent == "gemini" and controlled:
        argv, env = [AGY, "acp", "--stdio"], agent_env(agent)
    elif agent == "gemini":
        if not analysis:
            fail("Antigravity requires an updated AgentRoom client with SSH approvals")
        argv = [AGY, "--output-format", "stream-json"]
        argv += antigravity_cli.permission_flags(analysis, bool(workspace))
        if model:
            argv += ["--model", model]
        if not re.search(r"-(low|medium|high|xhigh|max)$", model):
            argv += ["--effort", effort or "high"]  # a model like gemini-4-x-high already carries its effort
        if session:
            argv += ["--conversation", session]
        env = agent_env("gemini")
    else:
        fail("unknown agent")
    if group:
        # A files-only Hermes turn runs in the gateway. Its bridge needs time to withdraw it there.
        return ssh_group.run(req, argv, env, cwd, MAX_PROMPT, workspace, *group, grace=12 if files_only else 0)
    os.makedirs(RUNS, exist_ok=True)
    if controlled:
        try:
            sys.exit(interactive.run(req, argv, env, cwd, BASE, MAX_PROMPT, profile_current=profile_current, log=log))
        except (EOFError, OSError, ValueError, TypeError, KeyError, RecursionError) as exc:
            log("interrupted " + agent + " run=" + req["run_id"] + " " + type(exc).__name__)
            fail("interactive session interrupted or invalid")
    fail("approval channel required")


def run_group(req):
    """Validate the paired project, hold a writer lease until the child exits."""
    fields = {"run_id", "agent", "model", "effort", "session", "cwd", "channel", "capability",
              "group", "profile", "use_default", "checkout"}
    if req.get("agent") == "claude":
        fields.add("ultracode")
    op = req.get("group")
    if (set(req) - fields or op not in GATE_FLAGS or req.get("session") != ""
            or not req.get("capability") or group_status() != req["capability"]):
        fail("group approval unavailable")
    agent = group_agent(req, op)
    project = project_dir(req.get("cwd"))
    if not project or project != req["cwd"]:
        refuse_folder(req.get("cwd"))
    rid = check(req["run_id"], r"[0-9a-f]{16}", "run id")
    root = os.stat(project)
    profile = req["profile"]
    files_only = False
    if agent == "hermes":
        if not valid_profile(profile, req["use_default"]):
            fail("Hermes profile unavailable")
        isolation = hermes_isolation(profile)
        if not isolation:
            fail("Hermes cannot be kept to one folder")
        files_only = isolation == "session"
        signature = profile_signature(profile_home(profile))
    elif profile:
        fail("unexpected profile")
    if op != "worktree" and req["checkout"] != {}:
        fail("unexpected checkout")
    launched = False

    def mark_started():
        nonlocal launched
        launched = True

    def execute(workspace):
        cwd = workspace[0] if workspace else project
        directory = os.stat(cwd)

        def current(full):
            try:
                if (group_status() != req["capability"] or project_dir(project) != project
                        or not os.path.samestat(root, os.stat(project)) or os.path.realpath(cwd) != cwd
                        or not os.path.samestat(directory, os.stat(cwd))):
                    return False
                if agent == "hermes" and (signature != profile_signature(profile_home(profile))
                        or (req["use_default"] and profile != active_profile())
                        or (full and not valid_profile(profile, req["use_default"]))):
                    return False
                if full and workspace:
                    info = wt.launch_info(BASE, project, rid)
                    if info != req["checkout"] or info["cwd"] != cwd:
                        return False
                    wt.check_writer(BASE, project, rid, info["base"], check_target=True)
                if full and op == "direct" and wt.repository(project)["committed"]:
                    return False
                return True
            except (OSError, wt.ReviewError):
                return False

        if not current(True):
            fail("group target changed")
        return run_turn(req, agent, analysis=True, workspace=workspace, direct=op == "direct",
                        group=(current, agy_model, mark_started), files_only=files_only)

    if op != "worktree":
        return execute(None)
    leased = False
    try:
        with wt.writer(BASE, project, rid, agent) as workspace:
            leased = True
            return execute(workspace)
    finally:
        if leased and not launched:
            wt.review(BASE, project, rid, "info", cancel_unstarted=True)


def main():
    raw = os.environ.get("SSH_ORIGINAL_COMMAND", "").strip()
    parts = raw.split(" ", 1)
    cmd, arg = parts[0], (parts[1] if len(parts) > 1 else "")

    if cmd == "version":
        os.execv(HERMES, [HERMES, "--version"])

    if cmd == "models":
        print(json.dumps(list_models(current_only=arg == "current")))
        return

    if cmd == "status":
        print(json.dumps(dict(agent_status(), gate_version=GATE_VERSION)))
        return

    if cmd == "approval-probe":
        req = decode(arg)
        agent = check(req.get("agent"), "|".join(SSH_APPROVAL_AGENTS), "agent")
        if agent == "hermes":
            profile = req.get("profile")
            ok = valid_profile(profile, req.get("use_default"))
            print(json.dumps(interactive_status(agent, profile=profile) if ok else None))
            return
        if agent == "gemini":
            logged_in = antigravity_cli.status(shutil.which(AGY), agent_env(agent))["state"] == "ok"
        elif agent == "claude":
            logged_in = claude_logged_in()
        else:
            logged_in = codex_cli.status(codex_cli.executable(), agent_env(agent), models=False)["state"] == "ok"
        print(json.dumps(interactive_status(agent) if logged_in else None))
        return

    if cmd == "run-interactive":
        req = decode(arg)
        if not isinstance(req, dict):
            fail("invalid interactive request")
        agent = check(req.get("agent"), "|".join(SSH_APPROVAL_AGENTS), "agent")
        fields = {"run_id", "agent", "model", "effort", "session", "cwd", "channel", "capability"}
        if agent == "claude":
            fields.update(("ultracode", "allow_handoff"))
        elif agent == "hermes":
            fields.update(("profile", "use_default", "scratch_id"))
        if set(req) - fields or not interactive_status(agent, probe=False):
            fail("interactive mode unavailable")
        run_turn(req, agent, controlled=True)

    if cmd == "browse":
        try:
            listing = browse(decode(arg).get("path"), remote=True)
        except ValueError as e:
            fail(str(e))
        print(json.dumps(listing, ensure_ascii=False))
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

    if cmd in ("stop", "stop-analysis"):
        run_id = check(arg, r"[a-f0-9]{8,40}", "run id")
        pidfile = os.path.join(RUNS, run_id + ".pid")
        if cmd == "stop-analysis":
            # The cancel SSH connection can arrive before the run connection publishes its PID.
            os.makedirs(RUNS, exist_ok=True)
            for entry in os.scandir(RUNS):
                if entry.name.endswith(".cancel"):
                    try:
                        if entry.stat().st_mtime < time.time() - 86400:
                            os.unlink(entry.path)
                    except FileNotFoundError:
                        pass
            open(os.path.join(RUNS, run_id + ".cancel"), "a").close()
        try:
            booted = time.time() - time.clock_gettime(getattr(time, "CLOCK_BOOTTIME", time.CLOCK_MONOTONIC))
            if os.path.getmtime(pidfile) < booted - 60:  # that run died with the restart, its number may be reused
                os.unlink(pidfile)
                return
            pgid = int(open(pidfile).read().strip())
            if cmd == "stop-analysis":
                os.killpg(pgid, signal.SIGKILL)
                return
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
            out = {a: sp.list_installed(a, HOME) for a in ("hermes", "claude", "gemini", "codex")}
            # each Hermes profile has its own skills folder (the "/" menu follows the project's profile)
            out["hermes_profiles"] = {n: sp.list_dir(os.path.join(profile_home(n), "skills"), categories=True)
                                      for n in profile_names() if n != "default"}
            print(json.dumps(out, ensure_ascii=False))
            return
        req = decode(arg)
        agent = check(req.get("agent"), r"claude|hermes|gemini|codex", "agent")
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

    if cmd == "group-probe":
        print(json.dumps(group_status()))
        return

    if cmd == "run-group":
        try:
            return run_group(decode(arg))
        except (EOFError, OSError, ValueError, TypeError, KeyError, RecursionError):
            fail("group session interrupted or invalid")

    if cmd == "worktree-review":
        req = decode(arg)
        project = project_dir(req.get("cwd"))
        if not project:
            fail("folder not allowed")
        try:
            if "capability" in req and (not req["capability"] or req["capability"] != group_status()):
                fail("group pairing changed")
            action = req.get("action")
            if action == "prepare":
                if not req.get("capability") or project != req["cwd"]:
                    fail("group approval required")
                result = wt.prepare(BASE, project, req.get("ids"), req.get("source"))
                for entry in result.values():
                    entry.update(wt.launch_info(BASE, project, entry["id"]))
            elif action in ("repo", "init"):
                result = wt.repository(project, initialize=action == "init")
            elif action == "cancel-unstarted" and req.get("capability"):
                result = wt.review(BASE, project, req.get("rid"), "info", cancel_unstarted=True)
            elif action in ("info", "diff", "merge", "discard"):
                result = wt.review(BASE, project, req.get("rid"), action, commit=req.get("commit"), path=req.get("path"))
            else:
                fail("unknown worktree action")
            print(json.dumps(result))
        except (OSError, wt.ReviewError) as exc:
            fail(str(exc))
        return

    if cmd in ("run", "chat", "worktree-run", "direct-edit", "analyze"):
        fail("this operation requires an updated AgentRoom client with SSH approvals")
    fail("command not allowed: " + cmd[:40])


if __name__ == "__main__":
    os.makedirs(BASE, exist_ok=True)
    if sys.argv[1:2] == ["--login-worker"] and sys.argv[2:3] in (["claude"], ["gemini"]):
        login_worker(sys.argv[2])  # started by login_start, never reachable over SSH (the key forces no arguments)
    try:
        main()
    except Exception as exc:
        if os.environ.get("SSH_ORIGINAL_COMMAND", "").startswith("run-"):  # A turn that ended without a word.
            import traceback
            at = traceback.extract_tb(exc.__traceback__)[-1]
            log(f"crashed: {type(exc).__name__} at {os.path.basename(at.filename)}:{at.lineno}")
        raise
