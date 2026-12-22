"""Check local editor handoffs without crawling the project or logging file content."""
import hashlib
import os
from pathlib import Path
import stat
import tempfile


MAX_FILE = 1024 * 1024
MAX_TOTAL = 8 * MAX_FILE


def read(path):
    """None denotes a missing file, including a not-yet-created target."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    except FileNotFoundError:
        return None
    try:
        meta = os.fstat(fd)
        if not stat.S_ISREG(meta.st_mode) or meta.st_size > MAX_FILE:
            raise ValueError
        with os.fdopen(fd, "rb", closefd=False) as f:
            content = f.read(MAX_FILE + 1)
        if len(content) > MAX_FILE:
            raise ValueError
        return content
    finally:
        os.close(fd)


def digest(content):
    return None if content is None else hashlib.sha256(content).hexdigest()


def changed_span(old, new):
    """Bound a change by the common prefix/suffix. This stays linear on repeated lines."""
    lo, end = 0, min(len(old), len(new))
    while lo < end and old[lo] == new[lo]:
        lo += 1
    tail = 0
    while tail < end - lo and old[-1-tail] == new[-1-tail]:
        tail += 1
    return lo, len(old) - tail, len(new) - tail


class Handoff:
    def __init__(self, cwd, previous):
        self.root = Path(cwd).resolve()
        self.before = {}
        self.cards = {}
        self.changed = set()
        self.skipped = set()
        self.size = 0
        self.stale = False
        for name in previous:
            self.capture(name)

    def path(self, raw):
        p = Path(os.path.abspath(self.root / raw))
        if (p == self.root or not p.is_relative_to(self.root) or p.parent.resolve() != p.parent
                or ".git" in p.relative_to(self.root).parts or p.is_symlink()):
            raise ValueError
        return p

    def capture(self, raw, *, done=False, card=None):
        try:
            path = self.path(raw)
            name = str(path.relative_to(self.root))
            if done:
                if name not in self.before and len(self.before.keys() | self.changed) >= 128:
                    raise ValueError
                self.changed.add(name)
                return
            if card is None and name in self.before:
                return
            if name not in self.before and len(self.before) >= 128:
                raise ValueError
            value = read(path)
            if name not in self.before:
                if self.size + len(value or b"") > MAX_TOTAL:
                    raise ValueError
                self.before[name] = value
                self.size += len(value or b"")
            if card:
                self.cards.setdefault(card, {})[name] = digest(value)
        except (OSError, RuntimeError, ValueError, TypeError):
            self.skipped.add(str(raw)[:250])

    def requested(self, record):
        info = record["tool_input"]
        if record["operation_type"] in ("edit", "write"):
            self.capture(info.get("file_path"), card=record["approval_id"])
        elif record["operation_type"] == "file_change":
            for item in info.get("changes", []):
                self.capture(item["path"], card=record["approval_id"])

    def current(self, aid):
        for name, expected in self.cards.get(aid, {}).items():
            try:
                if digest(read(self.path(name))) == expected:
                    continue
            except (OSError, RuntimeError, ValueError):
                pass
            self.stale = True
            return False
        return not self.stale

    def finish(self, previous, backup):
        """Keep prior edits available for review if a subsequent writer removes them."""
        changes, conflicts = [], []
        for name in sorted(self.before.keys() | self.changed):
            try:
                value = read(self.path(name))
            except (OSError, RuntimeError, ValueError):
                self.skipped.add(name)
                continue
            before = self.before.get(name)
            if name in self.before and value == before:
                continue
            changes.append(name)
            old = (before or b"").splitlines(keepends=True)
            new = (value or b"").splitlines(keepends=True)
            start, stop, end = changed_span(old, new)
            prior = previous.get(name)
            if prior:
                # A manual edit between turns is also worth protecting.
                lo, hi = prior["span"] if prior["digest"] == digest(before) else (0, len(old))
                if (start < hi and stop > lo and stop > start) or before is None or value is None:
                    saved = ""
                    if before is not None:
                        try:
                            backup.mkdir(mode=0o700, parents=True, exist_ok=True)
                            with tempfile.NamedTemporaryFile(dir=backup, suffix=Path(name).suffix,
                                                             delete=False) as f:
                                f.write(before)
                                saved = f.name
                        except OSError:
                            self.skipped.add(name)
                    conflicts.append(dict(path=name, backup=saved))
                if stop <= lo:
                    lo, hi = lo + end - stop, hi + end - stop
                start, end = min(start, lo), min(len(new), max(end, hi))
            previous[name] = dict(digest=digest(value), span=[start, end])
        return changes, conflicts
