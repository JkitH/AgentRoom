"""Files the user attaches to a message (screenshots, photos, PDFs, any file).

They are saved inside the project folder, in `.agentroom/files/`, because that is the one place
all three agents can open: Claude and Antigravity work in that folder on the laptop, and Hermes works in
the host's synced copy of it. `.agentroom/.gitignore` keeps them out of the project's git.
"""
from __future__ import annotations

import os
import re
import secrets
import subprocess
import time
from pathlib import Path

DIR = ".agentroom/files"
MAX_BYTES = 40 * 1024 * 1024

# images every agent can look at as-is
IMAGE_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
               ".gif": "image/gif", ".webp": "image/webp"}
# images the agents can't read directly (iPhone photos, scans): turned into JPEG on arrival
CONVERT = {".heic", ".heif", ".tif", ".tiff", ".bmp"}

REL_RE = re.compile(r"^\.agentroom/files/[^/\x00]+$")

HOW_TO_OPEN = {
    "claude": "用 Read 工具打開（Read 可以直接看圖片和 PDF）。",
    "gemini": "用你的檔案檢視工具打開（圖片可以直接看）。",
    "hermes": "圖片用 vision_analyze 工具看（直接給它檔案完整路徑），其他檔案用讀檔工具。",
}


def safe_name(name: str) -> str:
    base = os.path.basename((name or "").replace("\\", "/")).strip()
    base = re.sub(r'[\x00-\x1f/:*?"<>|]+', "_", base).lstrip(".") or "file"
    stem, ext = os.path.splitext(base)
    return (stem[:60] or "file") + ext[:12].lower()


def kind_of(path: str) -> str:
    return "image" if os.path.splitext(path)[1].lower() in IMAGE_TYPES else "file"


def save(project_path: str, name: str, data: bytes) -> dict:
    root = Path(project_path) / ".agentroom"
    d = root / "files"
    d.mkdir(parents=True, exist_ok=True)
    gi = root / ".gitignore"
    if not gi.exists():
        gi.write_text("# AgentRoom attachments; keep them out of git\n*\n", encoding="utf-8")
    shown = safe_name(name)
    # no spaces in the stored name: agents pass these paths around in commands and Markdown links
    fn = time.strftime("%Y%m%d-%H%M%S-") + secrets.token_hex(2) + "-" + re.sub(r"\s+", "_", shown)
    f = d / fn
    f.write_bytes(data)
    if f.suffix.lower() in CONVERT:
        jpg = f.with_suffix(".jpg")
        try:
            subprocess.run(["/usr/bin/sips", "-s", "format", "jpeg", str(f), "--out", str(jpg)],
                           capture_output=True, timeout=60, check=True)
            f.unlink()
            f = jpg
        except Exception:
            pass  # keep the original; agents may still manage
    rel = f"{DIR}/{f.name}"
    return {"name": shown, "path": rel, "size": f.stat().st_size, "kind": kind_of(rel)}


def valid(project_path: str, files, local: bool = True) -> list:
    """Keep only attachment records that point at a real file in this project's attachment folder.
    local=False: the folder is on the host, so only the shape of the path can be checked here
    (the host's gate checks the rest when an agent or the page opens the file)."""
    out = []
    for x in files or []:
        if not isinstance(x, dict):
            continue
        rel = str(x.get("path") or "")
        if not REL_RE.match(rel) or (local and not (Path(project_path) / rel).is_file()):
            continue
        size = (Path(project_path) / rel).stat().st_size if local else int(x.get("size") or 0)
        out.append({"name": safe_name(str(x.get("name") or os.path.basename(rel))), "path": rel,
                    "size": size, "kind": kind_of(rel)})
    return out[:20]


def prompt_note(files: list, project_path: str, agent: str, visible: bool = True) -> str:
    if not files:
        return ""
    lines = []
    for x in files:
        what = "圖片" if x["kind"] == "image" else "檔案"
        lines.append(f"- {os.path.join(project_path, x['path'])}（{what}，原檔名 {x['name']}）")
    if not visible:
        return ("【附件】使用者附了這些檔案，但它們在使用者的筆電上，你這一輪打不開：\n"
                + "\n".join(lines) + "\n需要內容的話，請使用者描述，或請 Claude / Antigravity 看完轉述。")
    return ("【附件】使用者這則訊息附了這些檔案（已存在專案資料夾裡）：\n" + "\n".join(lines)
            + "\n請先打開來看再回答：" + HOW_TO_OPEN.get(agent, "用你的讀檔工具打開。"))


def history_note(files: list, project_path: str) -> str:
    if not files:
        return ""
    return "（附件：" + "、".join(os.path.join(project_path, x["path"]) for x in files) + "）"


def resolve(project_path: str, p: str):
    """A path the page asks to show (relative to the project, absolute, or file://) → the file,
    only if it is an image inside the project folder."""
    p = (p or "").strip()
    if p.startswith("file://"):
        p = p[len("file://"):]
    real_root = os.path.realpath(project_path)
    full = os.path.realpath(p if os.path.isabs(p) else os.path.join(real_root, p))
    if not (full == real_root or full.startswith(real_root + os.sep)):
        return None, None
    ctype = IMAGE_TYPES.get(os.path.splitext(full)[1].lower())
    if not ctype or not os.path.isfile(full):
        return None, None
    return full, ctype
