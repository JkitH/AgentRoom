"""Whether a companion tested its work after the last change, and whether it keeps failing at one thing,
from what its tools reported.
Never from what it says. Anything unclear is left unsaid: a wrong "tested" is worse than none."""
import json
import os
from pathlib import Path
import re

from danger import base, commands, operands, strip
from review_evidence import passed_count, test_runner

EDITS = {"Edit", "Write", "MultiEdit", "NotebookEdit", "write_file", "edit_file", "patch", "replace", "create_file"}
SHELLS = {"Bash", "terminal", "run_command", "run_shell_command", "command"}
# Tools that only look, or only keep the companion's own notes. Any other one may have changed something.
LOOKS = re.compile(r"(?:read|view|open|glob|grep|ls|list|search|find|notebookread|web|todo|task(?:get|list|output|create|update|stop)|bashoutput|killshell"
                   r"|exitplan|enterplan|askuser|think|skill|toolsearch|session|memory|vision)", re.I)
CODE = re.compile(r"\.(?:py|jsx?|tsx?|mjs|cjs|vue|svelte|go|rs|swift|m|mm|java|kts?|rb|php|c|h|cc|cpp|hpp|cs|dart|exs?|scala|lua|sql|sh)$", re.I)
EMPTY = re.compile(r"\b(?:ran|running|collected|executed) 0 (?:tests?|items?)\b|\bno tests? (?:files?|found|collected|to run)\b"
                   r"|^\s*(?:tests?(?: run)?:?\s+0(?: total)?|# tests 0)\s*$|\b0 (?:passed|passing|examples?)\b", re.I | re.M)
QUIET = {"--help", "-h", "--version", "--collect-only", "--co", "--list", "--list-tests", "--listTests", "--showConfig", "--dry-run", "--no-run"}
FAILED = re.compile(r"\b[1-9]\d* (?:failed|failing|failures?|errors?)\b|^FAILED\b|^not ok \d|^--- FAIL|^\s*FAIL\b|(?:failures|errors)=[1-9]|test result: FAILED", re.M)
# Everything a runner says when it is happy, with no room for a failure beside it.
PASSED = (re.compile(r"^\s*Tests?:?\s+(\d+) passed(?:,? \d+ total|\s*\(\d+\))?\s*$", re.M), re.compile(r"^\s*(\d+) passing\b", re.M),
          re.compile(r"^# pass (\d+)$", re.M), re.compile(r"^(\d+) examples?, 0 failures", re.M), re.compile(r"^\s*(\d+) passed(?: \([\d.]+m?s\))?\s*$", re.M),
          re.compile(r"^OK \((\d+) tests?", re.M))
# Shell work that may leave other files behind than the ones that were tested.
CHANGERS = {"rm", "rmdir", "unlink", "trash", "python", "python3", "node", "ruby", "perl", "php", "osascript", "tee", "mv", "cp", "patch", "prettier", "black", "gofmt", "rustfmt", "swiftformat",
            "rsync", "unzip", "tar", "eval", "source", "."}
# A script of its own, or anything named like a test, may well have been how it checked its work.
MAYBE = re.compile(r"test|spec\b|check|verif|e2e|jest|mocha|驗證|測試|测试", re.I)
SCRIPTS = re.compile(r"(?:python[\d.]*|node|deno|bun|ruby|perl|php|sh|bash|zsh|tsx|ts-node|uv|poetry)$|.*\.(?:sh|py|js|mjs|rb)$")
KEYWORDS = {"do", "then", "else", "elif", "if", "while", "until", "!", "{", "time"}
STUCK_AFTER = 3  # the same thing going wrong the same way, with no success in between
# What changes from one try to the next without meaning anything: times, addresses and throwaway paths.
NOISE = re.compile(r"\d{4}-\d\d-\d\d[T ]?|\d\d?:\d\d(?::\d\d)?(?:\.\d+)?|\d+(?:\.\d+)?\s*(?:ms|secs?|seconds?|s|m)\b|0x[0-9a-f]+|/(?:private/)?(?:tmp|var/folders)/\S+", re.I)
REFUSED = re.compile(r"使用者拒絕|user (?:doesn't want|rejected|denied)|permission to use|requires approval", re.I)
GIT_CHANGES = {"apply", "am", "checkout", "restore", "merge", "pull", "rebase", "stash", "cherry-pick", "revert", "reset", "switch", "clean"}


def is_test(words):
    """One plain command that runs tests, in the forms people and companions use."""
    if not words or QUIET.intersection(words):
        return False
    head, names = base(words[0]), operands(words)
    first, second = (names + ["", ""])[:2]
    if head in ("npm", "pnpm", "yarn", "bun"):
        if first in ("exec", "dlx", "x"):
            return is_test(names[1:])
        return first in ("test", "t") or first.startswith("test:") or (first == "run" and re.match(r"test(?:$|:)", second) is not None)
    if head in ("npx", "bunx"):
        return is_test(names)
    if head in ("jest", "vitest", "mocha", "ava", "tap", "pytest", "py.test", "tox", "nox", "rspec", "phpunit", "pest", "bats", "ctest"):
        return True
    if head in ("playwright", "cypress"):
        return first in ("test", "run")
    if re.fullmatch(r"python[\d.]*", head):
        if "-m" in words[:-1]:
            return words[words.index("-m") + 1] in ("pytest", "unittest", "tox", "nox")
        return second == "test" and base(first) == "manage.py" or re.search(r"(?:^|/)(?:run_)?tests?(?:_[\w-]+)?\.py$", first) is not None
    if head == "node":
        return "--test" in words
    if head in ("go", "swift", "cargo", "deno", "flutter", "dart", "mix", "rails", "rake", "dotnet", "composer", "lein", "sbt", "bazel"):
        return first in ("test", "nextest") or first.startswith("test:")
    if head in ("make", "just", "task", "gradle", "gradlew", "mvn", "mvnw"):
        return any(n in ("test", "tests") for n in names)
    if head == "xcodebuild":
        return "test" in names or "test-without-building" in names
    if head in ("bundle", "poetry", "uv", "pipenv", "hatch", "rye") and first in ("exec", "run"):
        return is_test(names[1:])
    if head in ("sh", "bash", "zsh") and first:
        head = base(first)
    return re.fullmatch(r"(?:run[_-])?tests?(?:[_-][\w-]+)?\.sh", head) is not None


def changes(command):
    """Whether a shell command may have changed the files that were tested."""
    words = strip(command.words)[0]
    if any(not re.match(r"/dev/|/tmp/|/private/tmp/", path) for path in command.outs):
        return True
    if not words:
        return False
    head, names = base(words[0]), operands(words)
    return (head in CHANGERS and "--version" not in words or (head == "sed" and any(w.startswith(("-i", "--in-place")) for w in words))
            or (head == "git" and bool(GIT_CHANGES.intersection(names[:1])))
            or any(w in ("--fix", "--write", "-w", "format", "fmt") for w in words[1:])
            or any(changes(inner) for inner in command.inner))


class Checked:
    """Follows one run. "passed" and "failed" hold until the files change again."""

    def __init__(self):
        self.state = None     # passed, failed, stale, unclear or None when no test was seen
        self.count = None
        self.paths = []       # files its editing tools changed
        self.maybe = False    # it ran something that could have been a test
        self.changed = False  # a change this run made that the tests have to answer for
        self.open = {}
        self.tries = {}       # what failed -> (what it said, how many times in a row)
        self.stuck = 0        # how often the same thing has failed by now, once that is worth saying
        self.on_stuck = None

    def tried(self, what, failed, said=""):
        """The same command, or the same edit, going wrong the same way again and again."""
        if failed:
            said = NOISE.sub("", said.strip())[-4000:]
            before, times = self.tries.pop(what, ("", 0))
            self.tries[what] = (said, times + 1 if said == before else 1)
            if len(self.tries) > 50:
                self.tries.pop(next(iter(self.tries)))
        else:
            self.tries.pop(what, None)
        worst = max((times for _, times in self.tries.values()), default=0)
        stuck = worst if worst >= STUCK_AFTER else 0
        if stuck != self.stuck:
            self.stuck = stuck
            if self.on_stuck:
                self.on_stuck(stuck)

    def start(self, tid, name, params):
        if name in EDITS or name in SHELLS:
            if isinstance(tid, str) and isinstance(params, dict):
                self.open[tid] = (name, params)
        elif not (isinstance(name, str) and LOOKS.match(name)):
            self.elsewhere()

    def end(self, tid, result):
        """What a tool reported. Claude leaves out the exit code of a command that went well."""
        name, params = self.open.pop(tid, (None, None)) if isinstance(tid, str) else (None, None)
        if not name:
            return
        result = result if isinstance(result, dict) else {}
        words = result.get("content") if isinstance(result.get("content"), str) else ""
        failed = bool(result.get("is_error") or result.get("error"))
        if name in EDITS:
            path = next((params[k] for k in ("file_path", "path", "notebook_path") if isinstance(params.get(k), str)), "")
            if not failed:
                self.edited(path)
            if not REFUSED.search(words):
                self.tried(path, failed, words)
            return
        code = result.get("exit_code", result.get("exitCode"))
        if type(code) is not int:
            said = re.match(r"(?:Error: )?Exit code (\d+)", words)
            code = int(said[1]) if said else 0 if name == "Bash" and not failed and "stdout" in result else None
        if result.get("interrupted") or result.get("backgroundTaskId"):
            code = None
        if result.get("bashEditDiff"):
            self.edited("")
        output = "\n".join(str(result.get(k) or "") for k in ("output", "stdout", "stderr")) + "\n" + words
        self.ran(params.get("command") or params.get("CommandLine"), code, output)

    def edited(self, path):
        self.changed = True
        if path and path not in self.paths and len(self.paths) < 200:
            self.paths.append(path)
        if self.state in ("passed", "failed"):
            self.state, self.count = "stale", None

    def elsewhere(self):
        """Something happened out of sight: a helper, or a tool that may have changed files."""
        self.state, self.count = "unclear", None

    def ran(self, command, code, output=""):
        if not isinstance(command, str):
            return
        if type(code) is int:
            said = output if isinstance(output, str) else ""
            # grep and test end with 1 and no words when there is simply nothing to find.
            self.tried(command, code != 0 and (code != 1 or bool(said.strip())), said)
        try:
            row = self.unwrap(command)
        except Exception:
            return self.elsewhere()
        output = re.sub(r"\x1b\[[0-9;]*m", "", output[-65536:] if isinstance(output, str) else "")
        rows = [strip(c.words)[0] for c in row]
        if any(words[:1] and words[0] in KEYWORDS and is_test(strip(words[1:])[0]) for words in rows):
            return self.elsewhere()  # inside a loop or a condition, the exit code says little about the test
        tests = [i for i, words in enumerate(rows) if is_test(words)]
        if not tests:
            self.maybe = self.maybe or bool(MAYBE.search(command)) or any(
                words and SCRIPTS.match(base(words[0])) for words in rows)
            if self.state in ("passed", "failed") and any(map(changes, row)):
                self.elsewhere()
            return
        at, last = tests[0], tests[-1]
        # A pipe or whatever runs next can replace the test's own result, so then only its words count.
        plain = row[at].by in ("", ";", "&&") and all(c.by == "&&" for c in row[at + 1:])
        lead = all(base((words or [""])[0]) in ("cd", "export", "set", "source", ".", "") for words in rows[:at])
        count = passed_count(test_runner(command) or "", output)
        if count is None:
            found = [m for pattern in PASSED for m in pattern.findall(output)]
            count = int(found[0]) if len(found) == 1 and int(found[0]) else None
        if FAILED.search(output) if code != 0 or not plain else False:
            self.state, self.count = "failed", None
        elif code == 0 and (plain or (count and len(tests) == 1)):
            if not count and EMPTY.search(output):
                # Go lists packages without tests alongside packages that did run them.
                if base(rows[at][0]) != "go" or not re.search(r"^ok\s+\S+\s+(?:[\d.]+s|\(cached\))\s*$", output, re.M):
                    return self.elsewhere()
            self.state, self.count = "passed", count
        elif type(code) is int and code and plain and lead and len(row) == last + 1:
            self.state, self.count = "failed", None
        else:
            return self.elsewhere()
        if any(map(changes, row[last + 1:])):
            self.elsewhere()

    @staticmethod
    def unwrap(command):
        row = commands(command)
        words = row[0].words if len(row) == 1 else []
        if len(words) == 3 and base(words[0]) in ("sh", "bash", "zsh") and re.fullmatch(r"-[a-z]*c", words[1]):
            return commands(words[2])  # how Codex wraps every command
        return row

    def verdict(self, folder=None):
        """What to say beside the reply, or nothing. Without a folder on this Mac, silence about tests says nothing."""
        if self.state in ("passed", "failed"):
            return {"state": self.state, "changed": self.changed, **({"count": self.count} if self.count else {})}
        if self.state == "stale":
            return {"state": "stale", "changed": True}
        if self.state is None and not self.maybe and folder and any(own_code(folder, p) for p in self.paths) and has_tests(folder):
            return {"state": "none", "changed": True}
        return None


def own_code(folder, path):
    """A program file of this project, not a scratch file elsewhere or something in a hidden folder."""
    root = os.path.realpath(folder)
    inside = os.path.relpath(os.path.realpath(os.path.join(root, path)), root)
    return CODE.search(inside) is not None and not any(part.startswith(".") for part in Path(inside).parts)


def has_tests(folder):
    """Whether this project has tests to run at all. Notes and web pages without any are never nagged about."""
    root = Path(folder)
    try:
        package = root / "package.json"
        if package.is_file() and package.stat().st_size < 1 << 20:
            script = (json.loads(package.read_text(encoding="utf-8")).get("scripts") or {}).get("test")
            if isinstance(script, str) and script.strip() and "no test specified" not in script:
                return True
    except (OSError, ValueError, AttributeError):
        pass  # not a package file after all
    try:
        return any((root / name).exists() for name in ("pytest.ini", "tox.ini", "conftest.py", "phpunit.xml", "Cargo.toml", "go.mod")) or any(
            next(iter((root / name).glob(kind)), None) is not None for name in ("tests", "test", "spec", "Tests")
            for kind in ("*test*", "*Test*", "*spec*", "*/*test*", "*/*Test*"))
    except OSError:
        return False
