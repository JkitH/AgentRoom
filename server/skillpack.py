"""Skills: read a skill bundle (zip / tar / folder), find the skills in it, install or remove them.

A skill is a folder with a SKILL.md (YAML frontmatter with `name` and `description`). Each agent
looks for them in its own place:

  Claude   ~/.claude/skills/<name>/
  Antigravity   ~/.gemini/config/skills/<name>/          (agy's global customization root)
  Hermes   ~/.hermes/skills/<category>/<name>/

The laptop's service (server/agentroom.py) and the host's gate (remote/host_gate.py) both use this file,
so the checks are the same on both machines. Nothing is ever deleted: a skill that gets replaced
or removed is moved into a backup folder first. Runs on the system Python 3.9.
"""
from __future__ import annotations

import io
import json
import os
import re
import secrets
import shutil
import stat
import tarfile
import time
import zipfile

MAX_TOTAL = 50 * 1024 * 1024   # whole bundle, unpacked
MAX_FILE = 20 * 1024 * 1024
MAX_FILES = 3000
NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
CATEGORY_RE = re.compile(r"[a-z0-9][a-z0-9._-]{0,39}")
HERMES_SKILL_LIMIT = 5000      # Hermes prunes a SKILL.md longer than this when it compresses its context
CATEGORY = "comons"  # for Hermes skills that name none ("agentroom" before the rename)
MARK = ".agentroom-skill.json"  # where CoMons notes the source of a skill it installed
SKIP_PARTS = {"__MACOSX", ".git", "node_modules", "__pycache__", ".DS_Store"}

AGENT_DIRS = {
    "codex": (".agents", "skills"),
    "claude": (".claude", "skills"),
    "gemini": (".gemini", "config", "skills"),
    "hermes": (".hermes", "skills"),
}


class SkillError(Exception):
    pass


# ------------------------------------------------------------------ reading a bundle

def _clean(name: str) -> str | None:
    """A safe relative path inside the bundle, or None for things to skip. Raises on tricks."""
    name = (name or "").replace("\\", "/")
    if name.startswith("/") or re.match(r"^[A-Za-z]:", name):
        raise SkillError("壓縮檔裡有絕對路徑，不安全")
    parts = [p for p in name.split("/") if p not in ("", ".")]
    if any(p == ".." for p in parts):
        raise SkillError("壓縮檔裡有 ../ 路徑，不安全")
    if not parts or any(p in SKIP_PARTS for p in parts) or parts[-1].startswith("._"):
        return None
    if any("\x00" in p or len(p) > 255 for p in parts):
        raise SkillError("壓縮檔裡有奇怪的檔名")
    return "/".join(parts)


class _Budget:
    def __init__(self):
        self.total = 0
        self.count = 0

    def take(self, size: int):
        self.count += 1
        self.total += size
        if size > MAX_FILE:
            raise SkillError(f"有單一檔案超過 {MAX_FILE // 1024 // 1024} MB")
        if self.count > MAX_FILES:
            raise SkillError(f"檔案太多（上限 {MAX_FILES} 個）")
        if self.total > MAX_TOTAL:
            raise SkillError(f"解開後超過 {MAX_TOTAL // 1024 // 1024} MB")


def read_archive(data: bytes) -> dict:
    """{relative path: bytes} from a .zip / .skill / .tar(.gz). Links and devices are left out."""
    files = {}
    budget = _Budget()
    if data[:4] == b"PK\x03\x04" or data[:4] == b"PK\x05\x06":
        try:
            z = zipfile.ZipFile(io.BytesIO(data))
        except zipfile.BadZipFile:
            raise SkillError("zip 檔壞掉了")
        for info in z.infolist():
            if info.is_dir():
                continue
            kind = stat.S_IFMT(info.external_attr >> 16)
            if kind and kind != stat.S_IFREG:
                continue  # symlinks and the like (many zips carry no file type at all: those are files)
            rel = _clean(info.filename)
            if rel is None:
                continue
            budget.take(info.file_size)
            files[rel] = z.read(info)
        return files
    try:
        t = tarfile.open(fileobj=io.BytesIO(data), mode="r:*")
    except tarfile.TarError:
        raise SkillError("看不懂這個檔案：請給 .zip、.skill 或 .tar.gz")
    with t:
        for m in t:
            if not m.isfile():
                continue
            rel = _clean(m.name)
            if rel is None:
                continue
            budget.take(m.size)
            f = t.extractfile(m)
            files[rel] = f.read() if f else b""
    return files


def read_folder(path: str) -> dict:
    """{relative path: bytes} from a folder on this machine (links are not followed)."""
    files = {}
    budget = _Budget()
    root = os.path.realpath(path)
    for d, dirs, names in os.walk(root):
        dirs[:] = sorted(x for x in dirs if x not in SKIP_PARTS and not os.path.islink(os.path.join(d, x)))
        for n in sorted(names):
            full = os.path.join(d, n)
            if os.path.islink(full) or not os.path.isfile(full):
                continue
            rel = _clean(os.path.relpath(full, root))
            if rel is None:
                continue
            budget.take(os.path.getsize(full))
            with open(full, "rb") as f:
                files[rel] = f.read()
    return files


def strip_top(files: dict) -> dict:
    """Drop one folder level that everything sits in (GitHub's owner-repo-sha/ in its archives)."""
    tops = {p.split("/", 1)[0] for p in files}
    if len(tops) == 1 and all("/" in p for p in files):
        return {p.split("/", 1)[1]: b for p, b in files.items()}
    return files


def subset(files: dict, root: str) -> dict:
    if not root:
        return dict(files)
    pre = root.rstrip("/") + "/"
    return {p[len(pre):]: b for p, b in files.items() if p.startswith(pre)}


# ------------------------------------------------------------------ SKILL.md

def frontmatter(text: str) -> dict:
    """The top-level keys of a SKILL.md's YAML frontmatter (enough YAML for name / description)."""
    m = re.match(r"\A﻿?---[ \t]*\r?\n(.*?)\r?\n---[ \t]*(\r?\n|\Z)", text, re.S)
    if not m:
        return {}
    out = {}
    lines = m.group(1).splitlines()
    i = 0
    while i < len(lines):
        km = re.match(r"^([A-Za-z_][\w-]*):[ \t]*(.*)$", lines[i])
        i += 1
        if not km:
            continue
        key, val = km.group(1), km.group(2).strip()
        block = []
        while i < len(lines) and (lines[i].startswith((" ", "\t")) or not lines[i].strip()):
            block.append(lines[i])
            i += 1
        if val[:1] in ("|", ">"):
            body = [b.strip() for b in block]
            val = ("\n" if val[0] == "|" else " ").join(body).strip()
        elif not val and block:
            out[key + "/"] = "\n".join(block)  # a nested mapping, kept raw (e.g. metadata)
            continue
        else:
            if block and not val.startswith(("[", "{")):
                val = " ".join([val] + [b.strip() for b in block if b.strip()])
            if len(val) >= 2 and val[0] == val[-1] and val[0] in "\"'":
                val = val[1:-1]
        out[key] = val
    return out


def hermes_category(fm: dict) -> str:
    cat = fm.get("category", "")
    if not cat:
        m = re.search(r"^\s+category:\s*['\"]?([a-z0-9._-]+)", fm.get("metadata/", ""), re.M)
        cat = m.group(1) if m else ""
    return cat if CATEGORY_RE.fullmatch(cat or "") else ""


def find_skills(files: dict, fallback_name: str = "") -> list:
    """The skills in a bundle: every folder with a SKILL.md that isn't inside another skill."""
    roots = sorted({os.path.dirname(p) for p in files if os.path.basename(p) == "SKILL.md"},
                   key=lambda r: (r.count("/"), r))
    keep = []
    for r in roots:
        if not any(r == k or r.startswith(k + "/") for k in keep if k) and "" not in keep:
            keep.append(r)
    out = []
    for r in keep:
        sub = subset(files, r)
        text = sub["SKILL.md"].decode("utf-8", "replace")
        fm = frontmatter(text)
        folder = os.path.basename(r) or fallback_name
        name = fm.get("name", "").strip()
        if not NAME_RE.fullmatch(name):
            name = re.sub(r"[^A-Za-z0-9._-]+", "-", folder or name).strip("-._")[:64]
        warn = []
        if not fm:
            warn.append("SKILL.md 沒有開頭的 name / description 設定，agent 可能不知道何時該用它")
        elif not fm.get("description"):
            warn.append("SKILL.md 沒有 description，agent 可能不知道何時該用它")
        if not NAME_RE.fullmatch(name or ""):
            warn.append("找不到可用的名稱")
            name = ""
        scripts = sorted(p for p in sub if p.endswith((".sh", ".py", ".js", ".mjs", ".ts", ".rb", ".pl"))
                         or sub[p][:2] == b"#!")
        out.append({"root": r, "name": name, "description": fm.get("description", "")[:600],
                    "category": hermes_category(fm), "files": len(sub), "bytes": sum(len(b) for b in sub.values()),
                    "chars": len(text), "scripts": scripts[:30], "warn": warn})
    return out


# ------------------------------------------------------------------ transport between machines

def pack(files: dict) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as t:
        for rel in sorted(files):
            data = files[rel]
            info = tarfile.TarInfo(rel)
            info.size = len(data)
            info.mode = 0o755 if data[:2] == b"#!" else 0o644
            info.mtime = int(time.time())
            t.addfile(info, io.BytesIO(data))
    return buf.getvalue()


# ------------------------------------------------------------------ installed skills

def skills_root(agent: str, home: str) -> str:
    return os.path.join(home, *AGENT_DIRS[agent])


def target_dir(agent: str, home: str, name: str, category: str = "") -> str:
    if agent not in AGENT_DIRS:
        raise SkillError("不認識這個 agent")
    if not NAME_RE.fullmatch(name or ""):
        raise SkillError(f"skill 名稱不行：{name!r}")
    root = skills_root(agent, home)
    if agent == "hermes":
        category = category or CATEGORY
        if not CATEGORY_RE.fullmatch(category):
            raise SkillError("分類名稱只能用小寫英文、數字和 . _ -")
        return os.path.join(root, category, name)
    return os.path.join(root, name)


def _backup(path: str, backup_root: str, label: str) -> str:
    dest = os.path.join(backup_root, time.strftime("%Y%m%d-%H%M%S") + "-" + secrets.token_hex(2), label)
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    shutil.move(path, dest)
    return dest


def install(files: dict, agent: str, home: str, name: str, category: str, backup_root: str,
            source: str = "") -> dict:
    """Write one skill (files rebased at its folder) into the agent's skills folder."""
    if "SKILL.md" not in files:
        raise SkillError("這個資料夾裡沒有 SKILL.md")
    if agent == "hermes" and category in ("", CATEGORY) and os.path.lexists(target_dir(agent, home, name, "agentroom")):
        category = "agentroom"
    dest = target_dir(agent, home, name, category)
    parent = os.path.dirname(dest)
    os.makedirs(parent, exist_ok=True)
    tmp = os.path.join(parent, f".{name}.agentroom-{secrets.token_hex(3)}")
    try:
        for rel, data in files.items():
            if rel == MARK:
                continue
            full = os.path.join(tmp, *rel.split("/"))
            if not os.path.realpath(full).startswith(os.path.realpath(tmp) + os.sep):
                raise SkillError("路徑不安全：" + rel)
            os.makedirs(os.path.dirname(full), exist_ok=True)
            with open(full, "wb") as f:
                f.write(data)
            os.chmod(full, 0o755 if data[:2] == b"#!" else 0o644)
        with open(os.path.join(tmp, MARK), "w", encoding="utf-8") as f:
            json.dump({"source": source[:500], "installed": time.strftime("%Y-%m-%d %H:%M:%S"),
                       "by": "CoMons"}, f, ensure_ascii=False, indent=1)
        backup = ""
        if os.path.lexists(dest):
            label = f"{agent}-{category}-{name}" if agent == "hermes" else f"{agent}-{name}"
            backup = _backup(dest, backup_root, label)
        os.replace(tmp, dest)
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    return {"path": dest, "replaced": bool(backup), "backup": backup}


def remove(agent: str, home: str, name: str, category: str, backup_root: str) -> dict:
    dest = target_dir(agent, home, name, category)
    if not os.path.lexists(dest):
        raise SkillError("找不到這個 skill")
    if not os.path.islink(dest) and not os.path.isfile(os.path.join(dest, "SKILL.md")):
        raise SkillError("這不是 skill 資料夾（沒有 SKILL.md），不動它")
    label = f"{agent}-{category}-{name}" if agent == "hermes" else f"{agent}-{name}"
    return {"backup": _backup(dest, backup_root, label)}


def _describe(d: str, name: str, category: str = "") -> dict | None:
    md = os.path.join(d, "SKILL.md")
    if not os.path.isfile(md):
        return None
    try:
        with open(md, encoding="utf-8", errors="replace") as f:
            text = f.read(200000)
    except OSError:
        return None
    fm = frontmatter(text)
    item = {"name": name, "title": fm.get("name", "") if fm.get("name", "") != name else "",
            "description": fm.get("description", "")[:300], "category": category,
            "link": os.path.islink(d), "chars": len(text), "source": "",
            "rel": f"{category}/{name}" if category else name}
    try:
        with open(os.path.join(d, MARK), encoding="utf-8") as f:
            item["source"] = json.load(f).get("source", "")
    except (OSError, ValueError):
        pass
    return item


def list_installed(agent: str, home: str) -> dict:
    out = list_dir(skills_root(agent, home), categories=agent == "hermes")
    if agent == "claude":  # skills the Claude app syncs from claude.ai: synced/<bucket>/<name>/ (Claude loads them too)
        have = {x["name"].lower() for x in out["skills"]}
        sroot = os.path.join(skills_root(agent, home), "synced")
        try:
            buckets = sorted(os.listdir(sroot))
        except OSError:
            buckets = []
        for b in buckets:
            bd = os.path.join(sroot, b)
            if b.startswith(".") or not os.path.isdir(bd):
                continue
            for x in list_dir(bd)["skills"]:
                if x["name"].lower() not in have:
                    have.add(x["name"].lower())
                    out["skills"].append({**x, "rel": f"synced/{b}/{x['name']}", "synced": True})
        out["skills"].sort(key=lambda x: (x.get("synced", False), x["category"], x["name"].lower()))
    return out


def list_dir(root: str, categories: bool = False) -> dict:
    """The skills in one skills folder (with categories: also one level of category folders)."""
    out = {"dir": root, "skills": [], "categories": []}
    try:
        names = sorted(os.listdir(root), key=str.lower)
    except OSError:
        return out
    for n in names:
        d = os.path.join(root, n)
        if n.startswith(".") or not os.path.isdir(d):
            continue
        item = _describe(d, n)
        if item:
            out["skills"].append(item)
        elif categories:  # a category folder
            out["categories"].append(n)
            try:
                subs = sorted(os.listdir(d), key=str.lower)
            except OSError:
                continue
            for s in subs:
                if not s.startswith("."):
                    item = _describe(os.path.join(d, s), s, n)
                    if item:
                        out["skills"].append(item)
    return out
