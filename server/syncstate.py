"""Fingerprint of a project folder, used to tell when Resilio Sync has caught up.

Both machines compute the same fingerprint (relative path, size, and a content hash for
files up to 2 MB); when the two digests match, the folders hold the same files.
Folders that are usually huge or machine-specific are skipped, as are the files Resilio's
default IgnoreList skips.
"""
from __future__ import annotations

import fnmatch
import hashlib
import os

SKIP_DIRS = {".git", ".sync", "node_modules", ".venv", "venv", "__pycache__", ".next", ".cache",
             ".mypy_cache", ".pytest_cache", ".gradle", "Pods", "DerivedData", ".build"}
IGNORE = [".DS_Store", "._*", "*.tmp", "*~", "~*", "*.part", "*.filepart", "*.swp", "*.swo", "*.swn",
          "*.crdownload", ".~lock.*", "*.!sync", "Icon\r", "Thumbs.db", "desktop.ini", ".SyncID",
          ".SyncIgnore", ".SyncArchive", ".TemporaryItems", ".Trashes", ".fseventsd", ".Spotlight-V100"]
HASH_LIMIT = 2 * 1024 * 1024
MAX_FILES = 30000


def ignored(name: str) -> bool:
    return any(fnmatch.fnmatchcase(name, p) for p in IGNORE)


def fingerprint(root: str) -> dict:
    h = hashlib.sha1()
    count = 0
    truncated = False
    root = os.path.realpath(root)
    for dp, dns, fns in os.walk(root):
        dns[:] = sorted(d for d in dns if d not in SKIP_DIRS and not ignored(d))
        for f in sorted(fns):
            if ignored(f):
                continue
            p = os.path.join(dp, f)
            try:
                st = os.lstat(p)
            except OSError:
                continue
            if not os.path.isfile(p) or os.path.islink(p):
                continue
            rel = os.path.relpath(p, root)
            if st.st_size <= HASH_LIMIT:
                try:
                    with open(p, "rb") as fh:
                        ch = hashlib.sha1(fh.read()).hexdigest()[:16]
                except OSError:
                    continue
            else:
                ch = "big"
            h.update(f"{rel}\0{st.st_size}\0{ch}\n".encode("utf-8", "surrogateescape"))
            count += 1
            if count >= MAX_FILES:
                truncated = True
                break
        if truncated:
            break
    return {"digest": h.hexdigest(), "count": count, "truncated": truncated}
