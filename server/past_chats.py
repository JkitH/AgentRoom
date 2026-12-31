"""Conversations the person has put away in one folder: list them, search them, read one, take one back up."""
import json
import os
from pathlib import Path
import re
import time

PARTS = ("state.json", "meetings.json", "chat.jsonl")  # the messages last, so a cut-off move never shows half a chat
NAME = re.compile(r"\d{8}-\d{6}(?:-\d{1,3})?")
MOST = 200         # conversations in one answer
FIRST_CHARS = 120
AROUND = (24, 70)  # how much to show before and after what was searched for

SUMMARIES = {}     # path -> (when it was written and its size, its summary)


def load(path):
    out = []
    try:
        with path.open(encoding="utf-8", newline="\n") as lines:
            for line in lines:
                try:
                    message = json.loads(line)
                except (ValueError, RecursionError):
                    continue
                if isinstance(message, dict):
                    out.append(message)
    except (OSError, UnicodeError):
        pass
    return out


def text_of(message):
    text = message.get("text")
    return text if isinstance(text, str) else ""


def one_line(text):
    return re.sub(r"\s+", " ", text).strip()


def summary(path, messages=None):
    info = path.stat()
    stamp = (info.st_mtime_ns, info.st_size)
    known = SUMMARIES.get(path)
    if known and known[0] == stamp:
        return known[1]
    messages = load(path) if messages is None else messages
    asked = [m for m in messages if m.get("role") == "user"]
    first = next((t for t in (one_line(text_of(m)) for m in asked) if t), "")
    who = {}
    for m in messages:
        if m.get("role") == "agent" and isinstance(m.get("agent"), str):
            who.setdefault((m["agent"], m.get("instance") or ""), {k: m[k] for k in ("agent", "instance", "instance_name", "profile") if m.get(k)})
    found = {"first": first[:FIRST_CHARS], "count": len(asked), "who": list(who.values())[:8],
             "ts": max((m["ts"] for m in messages if type(m.get("ts")) in (int, float)), default=int(info.st_mtime * 1000))}
    if len(SUMMARIES) > 2000:
        SUMMARIES.clear()
    SUMMARIES[path] = (stamp, found)
    return found


def match(messages, words):
    """A piece of the first message that holds the most of what was searched for. All of it has to be in the conversation."""
    best, missing = None, set(words)
    for message in messages:
        text = one_line(text_of(message))
        low = text.lower()  # not casefold: it can change the length, and the piece is cut by position
        here = [w for w in words if w in low]
        missing.difference_update(here)
        if here and (best is None or len(here) > best[0]):
            best = (len(here), message, text, low.index(here[0]))
    if missing or not best:
        return None
    _, message, text, at = best
    start, end = max(0, at - AROUND[0]), at + AROUND[1]
    piece = ("…" if start else "") + text[start:end] + ("…" if end < len(text) else "")
    return {"mine": message.get("role") == "user", "text": piece}


def listing(room, query=""):
    """Newest first. With a query, only the conversations that say it."""
    words = query.lower().split()[:8]
    out = []
    try:
        folders = [f for f in (Path(room) / "archive").iterdir() if NAME.fullmatch(f.name)]
    except OSError:
        return []
    for folder in folders:
        path = folder / "chat.jsonl"
        try:
            if not words:
                found = summary(path)
            else:
                messages = load(path)
                piece = match(messages, words)
                if not piece:
                    continue
                found = {**summary(path, messages), "match": piece}
        except OSError:
            continue
        if found["count"] or found["who"]:
            out.append({"id": folder.name, **found})
    return sorted(out, key=lambda c: c["ts"], reverse=True)[:MOST]


def any_kept(room):
    try:
        return any(NAME.fullmatch(f.name) and (f / "chat.jsonl").is_file() for f in (Path(room) / "archive").iterdir())
    except OSError:
        return False


def folder_of(room, chat):
    if not isinstance(chat, str) or not NAME.fullmatch(chat):
        return None
    folder = Path(room) / "archive" / chat
    return folder if (folder / "chat.jsonl").is_file() else None


def put_away(room):
    """Everything that belongs to the conversation on screen moves into a folder of its own."""
    room = Path(room)
    if not any((room / name).exists() for name in ("chat.jsonl", "state.json")):
        return None
    stamp = time.strftime("%Y%m%d-%H%M%S")
    for n in range(1000):
        folder = room / "archive" / (stamp + (f"-{n}" if n else ""))
        try:
            folder.mkdir(parents=True)
            break
        except FileExistsError:
            continue  # two within one second, or the clock went back: never over an older one
    else:
        raise OSError("no free name for the conversation")
    for name in PARTS:
        if (room / name).exists():
            os.replace(room / name, folder / name)
    return folder.name


def take_back(room, chat):
    """Put a conversation back on screen. The one there now is kept in its place."""
    folder = folder_of(room, chat)
    if not folder:
        return False
    put_away(room)
    for name in PARTS:
        if (folder / name).exists():
            os.replace(folder / name, Path(room) / name)
    try:
        folder.rmdir()
    except OSError:
        pass  # something else is in there; leave it
    SUMMARIES.pop(folder / "chat.jsonl", None)
    return True
