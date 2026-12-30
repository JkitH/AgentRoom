"""What the person wants every companion to remember in one folder. Only the person writes it, and it stays out of the folder."""
import hashlib
import json
from pathlib import Path
import re

from danger import SECRET_VALUE

MOST = 20
LONGEST = 200
HIDDEN = re.compile("[\u0000-\u001f\u007f\u200b-\u200f\u2028-\u202e\u2060-\u2069\ufeff]")
SECRET = re.compile(r"(?:密碼|密码|password|passwd|api[ _-]?key|secret|token|金鑰|密钥)\s*(?:是|為|为|[:：=])\s*\S{6,}", re.I)


def load(room):
    try:
        saved = json.loads((Path(room) / "notes.json").read_text("utf-8"))
        return [n for n in saved["notes"] if isinstance(n, str)][:MOST]
    except (OSError, ValueError, KeyError, TypeError):
        return []


def checked(notes):
    """The list as it will be kept, or why it can't be."""
    if not isinstance(notes, list) or any(not isinstance(n, str) for n in notes):
        raise ValueError("格式不對")
    kept = list(dict.fromkeys(n for n in (re.sub(r"\s+", " ", HIDDEN.sub(" ", n)).strip() for n in notes) if n))
    if len(kept) > MOST:
        raise ValueError(f"最多 {MOST} 件，請刪掉幾件。")
    long = next((n for n in kept if len(n) > LONGEST), None)
    if long:
        raise ValueError(f"「{long[:12]}…」太長了，一件最多 {LONGEST} 個字。")
    if any(SECRET_VALUE.search(n) or SECRET.search(n) for n in kept):
        raise ValueError("看起來有密碼或金鑰，請拿掉再存。")
    return kept


def mark(notes):
    return hashlib.sha256("\n".join(notes).encode()).hexdigest()[:12] if notes else ""


def told(notes, before=None):
    """The part of a prompt that carries them. `before` marks what this session was told, when it was told anything."""
    if before is not None and before == mark(notes):
        return ""
    if not notes:
        return "【使用者要你記住的事】\n使用者已經全部刪掉了，之前那些不用再照做。" if before else ""
    title = "【使用者要你記住的事（剛改過，以這份為準）】" if before else "【使用者要你記住的事】"
    return title + "\n" + "\n".join("- " + n for n in notes)
