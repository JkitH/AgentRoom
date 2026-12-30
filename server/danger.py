"""Things that cannot be taken back. A folder set not to ask still asks about these.

This is a seat belt, not a wall. It reads the plain shape of what a companion asks for,
so a script that hides what it does gets past it, and so does anything the companion's
own program runs without asking. The rules stay narrow: a question about ordinary work
would teach people to press yes without reading."""
from dataclasses import dataclass, field
import os.path
import posixpath
import re

LIMIT = 100_000  # characters of one command that are read
DEPTH = 4        # shells inside shells

HIDDEN = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\u200b\u200e\u200f\u202a-\u202e\u2060-\u2069\ufeff\U000e0000-\U000e007f]")

SHELLS = {"sh", "bash", "zsh", "dash", "ksh", "fish"}
INTERPRETERS = SHELLS | {"python", "python3", "node", "ruby", "perl", "osascript", "php"}
DOWNLOADERS = {"curl", "wget"}
SENDERS = {"curl", "wget", "nc", "ncat", "netcat", "scp", "sftp", "ftp", "http", "https", "xh", "telnet"}
READERS = {"cat", "less", "more", "head", "tail", "cp", "grep", "rg", "base64", "xxd", "strings", "openssl", "tar", "zip", "bat", "awk", "sed"}
DATABASES = {"psql", "mysql", "mariadb", "sqlite3", "mongosh", "mongo", "sqlcmd", "clickhouse-client"}
WRAPPERS = {"env", "time", "nohup", "command", "exec", "nice", "caffeinate", "xargs", "builtin", "stdbuf", "timeout", "gtimeout"}
TEMPORARY = ("/tmp", "/private/tmp", "/var/tmp", "/private/var/tmp", "/var/folders", "/private/var/folders")

# What runs again by itself, on this computer or at the next login.
STARTUP = re.compile(r"/(?:\.(?:zshrc|zshenv|zprofile|zlogin|bashrc|bash_profile|bash_login|profile)$"
                     r"|\.config/fish/config\.fish$|\.ssh/(?:authorized_keys|config|rc)$"
                     r"|Library/Launch(?:Agents|Daemons)/|\.git/hooks/(?!.*\.sample$)|etc/(?:cron|sudoers|launchd|zshrc|profile|bashrc))")
# What decides whether a companion has to ask.
RULES = re.compile(r"/(?:\.claude/(?:settings[\w.-]*\.json$|hooks/)|\.claude\.json$|\.codex/(?:config\.toml$|rules/|hooks)"
                   r"|\.gemini/(?:settings\.json$|antigravity|policies)|\.agents/hooks\.json$|\.hermes/config\.ya?ml$"
                   r"|Library/Application Support/AgentRoom/)")
UNASKED = {"--dangerously-skip-permissions", "--allow-dangerously-skip-permissions", "--dangerously-bypass-approvals-and-sandbox",
           "--yolo", "bypassPermissions", "--permission-mode=bypassPermissions", "danger-full-access", "--sandbox=danger-full-access"}
# Kept outside the project, for signing in elsewhere.
KEYS = re.compile(r"/(?:\.ssh/(?:id_[\w-]+|[^/]+\.pem)|\.aws/credentials|\.gnupg/|\.netrc|\.config/(?:gcloud|gh/hosts\.yml)"
                  r"|Library/Keychains/|\.claude/\.credentials\.json|\.codex/auth\.json|\.docker/config\.json|\.kube/config)(?:$|/|(?<=/))")
SECRET_FILE = re.compile(r"(?:^|[/@=])(?:\.env(?:\.(?!example|sample|template|dist)[\w-]+)?|\.netrc|\.npmrc|\.pypirc|id_(?:rsa|dsa|ecdsa|ed25519)"
                         r"|credentials(?:\.json)?|service-account[\w.-]*\.json|[\w.-]+\.(?:pem|p12|pfx|key))$")
SECRET_VALUE = re.compile(r"\b(?:sk-[A-Za-z0-9_-]{20,}|gh[pousr]_[A-Za-z0-9]{30,}|github_pat_\w{30,}|AKIA[0-9A-Z]{16}|AIza[\w-]{30,}"
                          r"|xox[abprs]-[\w-]{20,}|glpat-[\w-]{18,}|npm_[A-Za-z0-9]{30,})|-----BEGIN [A-Z ]*PRIVATE KEY-----")
DROPS = re.compile(r"\bdrop\s+(?:database|schema|table)\b|\btruncate\s+(?:table\s+)?[\w.\"`]+|\.(?:dropDatabase|drop)\s*\(", re.I)

UNKNOWN = "\x00"  # part of a word that only the shell will know


@dataclass
class Command:
    words: list = field(default_factory=list)
    outs: list = field(default_factory=list)    # files it writes through > or >>
    inner: list = field(default_factory=list)   # commands inside $( ), ` ` and <( )
    by: str = ""                                # what joins it to the command before: && || ; | &
    fed: str = ""                               # the text of a here-document

    @property
    def piped(self):
        return self.by == "|"  # it reads what the command before it wrote


def commands(text, known=None):
    """The simple commands of a shell line. Quotes are joined; nothing is run or looked up."""
    known = {} if known is None else known
    out, now = [], Command()
    word, started, quoted, target = "", False, False, ""
    docs = []
    i, n = 0, len(text)

    def finish_word():
        nonlocal word, started, quoted, target
        if started:
            if target == "doc":
                docs.append((now, word.lstrip("-")))
            elif target:
                if target == "out":
                    now.outs.append(word)
            else:
                now.words.append(word)
            target = ""
        word, started, quoted = "", False, False

    def finish_command(by=";"):
        nonlocal now
        finish_word()
        if now.words or now.outs or now.inner:
            while now.words and re.match(r"[A-Za-z_]\w*=", now.words[0]):
                name, value = now.words.pop(0).split("=", 1)
                if now.inner and now.inner[0].words[:1] == ["mktemp"]:
                    value = "/tmp/" + name
                known[name] = value
            out.append(now)
            now = Command(by=by)
        elif by != ";":
            now = Command(by=by)

    def nested(start, close):
        """Text up to the bracket or backtick that ends it, and where that is."""
        depth, k, mark = 1, start, ""
        while k < n:
            c = text[k]
            if c == "\\":
                k += 2
                continue
            if mark:
                mark = "" if c == mark else mark
            elif c in "'\"" and close != "`":
                mark = c
            elif c == close:
                depth -= 1
                if not depth:
                    return text[start:k], k
            elif c == "(" and close == ")":
                depth += 1
            k += 1
        return text[start:], n

    def expand():
        """What a $ stands for, as far as it can be known from here."""
        nonlocal i
        if text.startswith("$((", i):
            _, i = nested(i + 2, ")")
            return UNKNOWN
        if text.startswith("$(", i):
            inside, i = nested(i + 2, ")")
            now.inner.extend(commands(inside, dict(known)))
            return UNKNOWN
        if found := re.compile(r"\$\{(\w+)(:?[-=?+#%/^,@\[][^}]*)?\}|\$(\w+)").match(text, i):
            i = found.end() - 1
            name = found[1] or found[3]
            if name == "HOME":
                return "~"
            if name == "PWD":
                return "."
            if name == "TMPDIR":
                return "/tmp"
            if (found[2] or "").lstrip(":").startswith("?"):
                return name  # stops by itself when it is empty
            return known.get(name, UNKNOWN) if not found[2] else UNKNOWN
        return "$"

    while i < n:
        c = text[i]
        if c == "\\":
            if i + 1 < n and text[i + 1] != "\n":
                word, started = word + text[i + 1], True
            i += 2
            continue
        if c == "'":
            end = text.find("'", i + 1)
            end = n if end < 0 else end
            word, started, quoted = word + text[i + 1:end], True, True
            i = end + 1
            continue
        if c == '"':
            started = quoted = True
            i += 1
            while i < n and text[i] != '"':
                if text[i] == "\\" and i + 1 < n and text[i + 1] in '"\\$`\n':
                    word += "" if text[i + 1] == "\n" else text[i + 1]
                    i += 1
                elif text[i] == "$":
                    word += expand()
                elif text[i] == "`":
                    inside, i = nested(i + 1, "`")
                    now.inner.extend(commands(inside, dict(known)))
                    word += UNKNOWN
                else:
                    word += text[i]
                i += 1
        elif c == "$":
            started = True
            word += expand()
        elif c == "`":
            inside, i = nested(i + 1, "`")
            now.inner.extend(commands(inside, dict(known)))
            word, started = word + UNKNOWN, True
        elif c == "#" and not started:
            end = text.find("\n", i)
            i = n if end < 0 else end
            continue
        elif c in "<>" and text.startswith("(", i + 1):
            inside, i = nested(i + 2, ")")
            now.inner.extend(commands(inside, dict(known)))
            word, started = word + UNKNOWN, True
        elif c == "<":
            finish_word()
            if text.startswith("<<<", i):
                i += 2
                target = "in"
            elif text.startswith("<<", i):
                i += 1
                target = "doc"
            else:
                target = "in"
        elif c == ">":
            if word.isdigit() and not quoted:
                word, started = "", False
            finish_word()
            target = "out"
            if text[i + 1:i + 2] in (">", "|"):
                i += 1
            if text[i + 1:i + 2] == "&":  # 2>&1 joins streams and writes no file
                target = "in"
                i += 1
        elif c == "&" and text.startswith("&>", i):
            finish_word()
            target = "out"
            i += 1 + text.startswith("&>>", i)
        elif c == "\n":
            finish_command()
            for owner, end in docs:
                body = re.compile(r"^\t*" + re.escape(end) + r"[ \t]*$", re.M).search(text, i + 1)
                owner.fed = text[i + 1:body.start() if body else n]
                i = body.end() if body else n
            docs.clear()
        elif c in ";()":
            finish_command()
        elif c == "&":
            joined = text.startswith("&&", i)
            finish_command("&&" if joined else "&")
            i += joined
        elif c == "|":
            joined = text.startswith("||", i)
            finish_command("||" if joined else "|")
            i += joined or text.startswith("|&", i)
        elif c.isspace():
            finish_word()
        elif c in "{}" and not started and text[i + 1:i + 2] in ("", " ", "\n", ";"):
            pass  # a group's own brackets
        else:
            word, started = word + c, True
        i += 1
    finish_command()
    return out


def base(word):
    return posixpath.basename(word)


class Place:
    """Where a path of a command ends up, seen from the folder the companion was given."""

    def __init__(self, root, cwd=None):
        self.root = posixpath.normpath(root) if root else ""
        self.cwd = self.path(cwd, self.root) if cwd else self.root
        home = re.match(r"/(?:Users|home)/[^/]+|/root\b", self.root)
        self.home = home[0] if home else os.path.expanduser("~")

    def path(self, word, cwd=None):
        """An absolute path, or None when only the shell can tell."""
        if UNKNOWN in word:
            return None
        if word == "~" or word.startswith("~/"):
            word = self.home + word[1:]
        if not word.startswith("/"):
            cwd = self.cwd if cwd is None else cwd
            if not cwd:
                return None
            word = posixpath.join(cwd, word)
        path = posixpath.normpath(word)
        return "/" + path.lstrip("/")

    def inside(self, path, folder):
        return bool(folder) and (path == folder or path.startswith(folder.rstrip("/") + "/"))

    def removing(self, word, *, recursive=False):
        """What deleting this would mean: "wipe", "outside" or nothing worth a question."""
        if re.fullmatch(UNKNOWN + r"/*(?:\.?\*)?", word) and word != UNKNOWN:
            return "wipe"  # "$FOLDER/"* is the whole disk when FOLDER turns out to be empty
        # Everything in a folder is that folder.
        whole = re.sub(r"(?:^|/)(?:\.?\*|\.\[!?\.\]\*|\{[*.,]+\})$", "", word) if "*" in word else word
        path = self.path(whole or ("/" if word.startswith("/") else "."))
        if path is None:
            return "unclear" if recursive else None
        fixed = path.split("*")[0].split("?")[0]
        if self.inside(self.root, path) or path == self.home or re.fullmatch(r"/(?:Users|home)/[^/]+|/[^/]+", path):
            return None if path in TEMPORARY else "wipe"
        if self.root and path == self.root + "/.git":
            return "wipe"
        if self.inside(fixed, self.root):
            # Only ordinary cleanup of generated directories is exempt inside a project.
            if recursive and base(path) not in ("node_modules", "dist", "build"):
                return "wipe"
            return None
        if any(self.inside(fixed, folder) for folder in TEMPORARY):
            return None
        return "outside"


def strip(words):
    """The program that really runs, without what only wraps it. Says whether it runs as the administrator."""
    admin = False
    words = list(words)
    while words:
        head = base(words[0])
        if head in ("sudo", "doas"):
            admin = True
            words = words[1:]
            while words and words[0].startswith("-"):
                words = words[2 if words[0] in ("-u", "-g", "-h", "-p", "-C", "-U") else 1:]
        elif head in WRAPPERS:
            words = words[1:]
            while words and (words[0].startswith("-") or re.match(r"[A-Za-z_]\w*=", words[0])
                             or (head in ("timeout", "gtimeout", "nice") and re.fullmatch(r"\d+(?:\.\d+)?[smhd]?", words[0]))):
                words = words[2 if words[0] in ("-n", "-I", "-L", "-P", "-s", "-k", "-t", "-w") else 1:]
        else:
            break
    return words, admin


def operands(words):
    """What a command works on, without its options."""
    out, only = [], False
    for word in words[1:]:
        if only or not word.startswith("-") or word == "-":
            out.append(word)
        elif word == "--":
            only = True
    return out


def flagged(words, letters, *names):
    """An option in its long form, or as a letter in a short group such as -rf."""
    return any(w in names or (letters and re.fullmatch(r"-[A-Za-z]*[" + letters + r"][A-Za-z]*", w)) for w in words[1:])


def git(words):
    rest = words[1:]
    while rest and rest[0].startswith("-"):
        rest = rest[2 if rest[0] in ("-C", "-c", "--git-dir", "--work-tree") else 1:]
    if not rest:
        return None
    verb, names = rest[0], operands(rest)
    everything = any(n in (".", "*", ":/", "./") for n in names)
    if verb == "push" and (flagged(rest, "fd", "--force", "--mirror", "--delete", "--prune")
                           or any(w.startswith("--force-with-lease") for w in rest) or any(n[:1] in "+:" for n in names[1:])):
        return None if flagged(rest, "n", "--dry-run") else "overwrite"
    if ((verb == "reset" and "--hard" in rest)
            or (verb == "clean" and flagged(rest, "f", "--force") and not flagged(rest, "n", "--dry-run"))
            or (verb == "checkout" and (everything or flagged(rest, "f", "--force")))
            or (verb == "restore" and everything and ("--staged" not in rest or "--worktree" in rest))
            or (verb == "switch" and flagged(rest, "f", "--force", "--discard-changes"))
            or (verb == "stash" and names[:1] in (["drop"], ["clear"]))):
        return "discard"
    return None


def online(words):
    """Something other people can see, or something that is only kept online."""
    head, rest = base(words[0]), words[1:]
    names = [w for w in rest if not w.startswith("-")]
    if "--dry-run" in rest:
        return None
    if ((head in ("npm", "pnpm", "yarn", "bun", "cargo") and names[:1] == ["publish"]) or names[:2] == ["npm", "publish"]
            or (head == "twine" and names[:1] == ["upload"]) or (head == "gem" and names[:1] == ["push"])
            or (head == "gh" and names[:1] == ["repo"] and ("--public" in rest or "public" in names[2:] or "--visibility=public" in rest))):
        return "publish"
    if ((head == "gh" and len(names) > 1 and names[1] == "delete") or (head in ("terraform", "tofu", "pulumi") and names[:1] == ["destroy"])
            or (head == "kubectl" and names[:1] == ["delete"]) or (head == "heroku" and names[:1] == ["apps:destroy"])
            or (head == "aws" and (names[:2] == ["s3", "rb"] or (names[:2] == ["s3", "rm"] and "--recursive" in rest)
                                   or (len(names) > 1 and names[1].startswith(("delete-", "terminate-")))))
            or (head in ("gcloud", "az") and "delete" in names) or (head in ("vercel", "netlify", "fly", "flyctl") and names[:1] and names[0] in ("remove", "rm", "destroy", "sites:delete"))
            or (head in ("vercel", "fly", "flyctl") and names[:2] in (["project", "rm"], ["apps", "destroy"]))):
        return "online"
    return None


def written(command, words):
    """Files a command writes, when that can be read from its words."""
    head, names = base(words[0]) if words else "", operands(words) if words else []
    out = list(command.outs)
    if head in ("tee", "touch", "truncate"):
        out += names
    elif head in ("cp", "mv", "ln", "install", "rsync") and len(names) > 1:
        out.append(names[-1])
        if names[-1].endswith("/"):
            out += [names[-1] + base(n) for n in names[:-1]]
    elif head in ("sed", "perl") and flagged(words, "i", "--in-place"):
        out += names
    return out


def touched(path):
    """A file that changes what runs, or who has to ask."""
    path = "/" + path.lstrip("/")
    return ["rules"] if RULES.search(path) else ["startup"] if STARTUP.search(path) else []


def shell(text, place, depth=0):
    found = []
    text = text[:LIMIT]
    row = commands(text)
    upstream = []  # the commands that feed this one
    for command in row:
        upstream = upstream if command.piped else []
        words, admin = strip(command.words)
        found += check(command, words, place, upstream, depth) + (["admin"] if admin else [])
        upstream.append(command)
    everyone = [base(w) for c in row for w in c.words]
    if DATABASES.intersection(everyone) and DROPS.search(text):
        found.append("data")
    return found


def check(command, words, place, upstream, depth):
    found = []
    for inner in command.inner:
        found += check(inner, strip(inner.words)[0], place, [], depth)
    for path in written(command, words):
        path = place.path(path)
        if path:
            found += touched(path)
            if re.match(r"/dev/(?:r?disk|sd|nvme|hd|mmcblk)", path):
                found.append("disk")
    if not words:
        return found
    head, names = base(words[0]), operands(words)
    text = " ".join(words)

    if head in ("cd", "pushd"):
        place.cwd = place.path(names[0] if names else "~") or ""
    elif head in ("rm", "rmdir", "unlink", "trash"):
        if head != "rmdir":
            recursive = head == "trash" or flagged(words, "rR", "--recursive")
            found += filter(None, (place.removing(name, recursive=recursive) for name in names))
    elif head == "find":
        kept = {"-type", "-mindepth", "-maxdepth", "-depth", "-delete", "-exec", "-execdir", "-print", "-not", "-o", "-a", "-H", "-L", "-P", "-xdev"}
        first = next((i for i, w in enumerate(words[1:], 1) if w[:1] in "-(!"), len(words))
        kills = "-delete" in words or any(w in ("-exec", "-execdir") and base((words[i + 1:] or [""])[0]) == "rm" for i, w in enumerate(words))
        if kills:
            # Picking files out by name or age is ordinary tidying, unless it is somewhere else.
            picked = any(w.startswith("-") and w not in kept and len(w) > 2 for w in words[first:] if w not in ("-rf", "-fr"))
            verdicts = [place.removing(w, recursive=not picked) for w in words[1:first] or ["."]]
            found += [v for v in verdicts if v and not (picked and v == "wipe" and place.path(words[1] if first > 1 else ".") == place.root)]
    elif head == "git":
        found += filter(None, [git(words)])
    elif head in ("dd", "shred") and re.search(r"(?:of=|\s)/dev/(?:r?disk|sd|nvme|hd|mmcblk)", text):
        found.append("disk")
    elif head.startswith(("mkfs", "newfs_")) or head == "wipefs":
        found.append("disk")
    elif head == "diskutil" and re.match(r"(?:erase|partition|reformat|zero|random|secureErase|apfs\s+delete|appleRAID\s+delete)", " ".join(names), re.I):
        found.append("disk")
    elif head == "crontab" and "-l" not in words:
        found.append("startup")
    elif head == "launchctl" and names[:1] and names[0] in ("load", "bootstrap", "submit", "enable"):
        found.append("startup")
    elif head in ("shutdown", "reboot", "halt", "poweroff"):
        found.append("power")
    elif head == "osascript":
        if re.search(r"with administrator privileges", text, re.I):
            found.append("admin")
        if re.search(r"\b(?:shut down|restart|log out)\b", text, re.I):
            found.append("power")
        if re.search(r"login item", text, re.I):
            found.append("startup")
    elif head == "security" and names[:1] and names[0] in ("find-generic-password", "find-internet-password", "dump-keychain", "export"):
        found.append("keys")
    elif head == "dropdb" or (head == "redis-cli" and re.search(r"\bflush(?:all|db)\b", text, re.I)) \
            or re.search(r"\bprisma\s+(?:migrate\s+reset|db\s+push\b.*--force-reset)|\bdb:(?:drop|reset|purge)\b|manage\.py\s+flush\b|\bsupabase\s+db\s+reset\b", text):
        found.append("data")
    found += filter(None, [online(words)])
    if head in READERS and any(KEYS.search(place.path(n) or "") and not n.endswith(".pub") for n in names):
        found.append("keys")
    if UNASKED.intersection(words):
        found.append("rules")

    # Code from the network, or unpacked from something unreadable, that runs at once.
    fetched = [c for c in command.inner if strip(c.words)[0][:1] and base(strip(c.words)[0][0]) in DOWNLOADERS]
    if fetched and head in SHELLS | {"eval", "source", "."}:
        found.append("download")
    if upstream and head in INTERPRETERS and not [n for n in names if n != "-"]:
        before = [strip(c.words)[0] for c in upstream]
        if any(w and (base(w[0]) in DOWNLOADERS or (base(w[0]) == "base64" and flagged(w, "dD", "--decode"))) for w in before):
            found.append("download")

    # A password or key that leaves this computer.
    if head in SENDERS or (head == "gh" and names[:2] == ["gist", "create"]) or (head == "rsync" and any(re.match(r"[\w.@-]+:", n) for n in names)):
        sent, skip = [], False
        for word in words[1:]:
            if skip:
                skip = False
            elif word in ("-i", "-H", "--header", "-u", "--user", "-o", "--output", "--cert", "--key", "--cacert", "-F") and head != "curl":
                skip = True
            elif word in ("-H", "--header", "-u", "--user", "-o", "--output", "--cert", "--key", "--cacert", "-E", "-K", "--config"):
                skip = True
            else:
                sent.append(word)
        nearby = [w for c in upstream + command.inner for w in c.words]
        local = re.search(r"https?://(?:localhost|127\.|\[::1\])", text)
        if not local and (any(SECRET_FILE.search(w) for w in sent + nearby) or any(SECRET_VALUE.search(w) for w in sent)):
            found.append("secret")

    # Shells inside shells say what they do in one of their words.
    if depth < DEPTH:
        said = []
        if head in SHELLS:
            at = next((i for i, w in enumerate(words) if re.fullmatch(r"-[a-z]*c", w)), None)
            said = words[at + 1:at + 2] if at else [command.fed]
        elif head == "eval":
            said = [" ".join(words[1:])]
        elif head == "ssh" and len(names) > 1:
            said = [" ".join(names[1:])]
        for text in filter(None, said):
            away = Place("", "") if head == "ssh" else place
            found += shell(text, away, depth + 1)
    return found


ORDER = ("disk", "wipe", "outside", "data", "online", "overwrite", "discard", "secret", "download", "publish",
         "rules", "startup", "keys", "admin", "power", "hidden", "unclear")


def reasons(operation, inputs, root, cwd=None):
    """Why this request always goes to the person, the worst first. Empty for ordinary work."""
    if not isinstance(inputs, dict):
        return []
    try:
        place = Place(root or "", inputs.get("cwd") if isinstance(inputs.get("cwd"), str) else cwd)
        found = []
        command = inputs.get("command")
        if isinstance(command, list) and all(isinstance(w, str) for w in command):
            command = command[-1] if len(command) == 3 and base(command[0]) in SHELLS else " ".join(command)
        if isinstance(command, str):
            found += shell(command, place)
            if HIDDEN.search(command):
                found.append("hidden")
        paths = [inputs["file_path"]] if isinstance(inputs.get("file_path"), str) else []
        if operation == "read":
            found += ["keys" for p in paths if KEYS.search(place.path(p) or "") and not p.endswith(".pub")]
        elif operation in ("write", "edit", "file_change"):
            for change in inputs.get("changes") or [] if operation == "file_change" else []:
                kind = change.get("kind") or {}
                paths += [p for p in (change.get("path"), kind.get("move_path")) if isinstance(p, str)]
                if kind.get("type") == "delete" and isinstance(change.get("path"), str):
                    found += filter(None, [place.removing(change["path"])])
            for path in paths:
                found += touched(place.path(path) or "")
    except Exception:  # a shape nobody thought of is a reason to ask, never a reason to go ahead
        found = ["unclear"]
    return [r for r in ORDER if r in found]
