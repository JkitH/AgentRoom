"""Folder picker and project path checks shared by the service and the SSH gate."""
import os

HOME = os.path.realpath(os.path.expanduser("~"))
SYNC_ROOT = os.path.realpath(os.path.join(HOME, "Documents", "GitHub"))

# Hidden folders in the home folder hold settings and keys, so they can't be projects, except
# these code folders. Nothing that contains one of SECRETS can be a project either.
HIDDEN_OK = [".hermes/skills", ".hermes/plugins", ".hermes/scripts", ".hermes/hooks"]
# This machine's owner can open more of them here, one folder per line. Installing a gate never touches the file.
ALLOWED = os.path.join(".agentroom-remote", "allowed-folders")
SECRETS = [".hermes/.env", ".hermes/auth.json", ".hermes/secrets", ".ssh", ".gnupg"]


def inside(p, root):
    return p == root or p.startswith(root + os.sep)


def hidden_ok():
    """The hidden folders that may be projects. SECRETS still wins over every one of them."""
    allowed = list(HIDDEN_OK)
    try:
        with open(os.path.join(HOME, ALLOWED), encoding="utf-8") as f:
            lines = [line.strip() for line in f]
    except (OSError, UnicodeDecodeError):
        return allowed
    for line in lines:
        rel = line[2:] if line.startswith("~/") else line
        parts = rel.split("/")
        # A folder inside a hidden one, spelled out. Never all of ~/.config, nor AgentRoom's own.
        if (len(parts) > 1 and parts[0].startswith(".") and parts[0] != ".agentroom-remote"
                and not {"", ".", ".."} & set(parts)):
            allowed.append(rel)
    return allowed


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
    if top.startswith(".") and not any(inside(rel, ok) for ok in hidden_ok()):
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
    if p != HOME and why_not(p) and not any(inside(os.path.join(HOME, ok), p) for ok in hidden_ok()):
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


def browse(path, *, remote=False):
    p = browsable(path)
    if not p:
        raise ValueError("folder not allowed")
    dirs = []
    allowed = hidden_ok()
    try:
        names = sorted(os.listdir(p), key=lambda n: n.lower())
    except OSError:
        names = []
    for n in names:
        full = os.path.join(p, n)
        if n.startswith(".") and not any(inside(os.path.join(HOME, ok), os.path.realpath(full)) or
                                         inside(os.path.realpath(full), os.path.join(HOME, ok)) for ok in allowed):
            continue
        if not os.path.isdir(full):
            continue
        real = os.path.realpath(full)
        if not browsable(real):
            continue
        dirs.append({"name": n, "git": is_git(real), "synced": remote and inside(real, SYNC_ROOT), "ok": not why_not(real)})
        if len(dirs) >= 500:
            break
    places = [("GitHub（同步到筆電）" if remote else "GitHub", SYNC_ROOT),
              ("projects", os.path.join(HOME, "projects")), ("apps", os.path.join(HOME, "apps")), ("家目錄", HOME)]
    parent = os.path.dirname(p) if p != HOME else None
    return {"path": p, "short": short(p), "parent": parent, "ok": not why_not(p), "why": why_not(p),
            "synced": remote and inside(p, SYNC_ROOT), "git": is_git(p), "dirs": dirs,
            "places": [{"name": n, "path": x} for n, x in places if browsable(x)], "label": ""}
