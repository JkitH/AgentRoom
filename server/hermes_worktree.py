"""Confine native Hermes to runtime state and, for editing, its assigned checkout.

This launcher confines the native CLI or Python gateway.
The caller supplies only server-resolved paths, never a command from the client.
"""
import ctypes
from functools import lru_cache
import json
import os
from pathlib import Path
import platform
import subprocess
import sys


def linux_rules(paths):
    # Landlock ABI 3 added truncate. Require it before starting a workspace writer.
    if platform.machine() not in ("aarch64", "arm64", "x86_64"):
        raise ValueError("這個架構暫不支援 Hermes worktree 寫入隔離。")
    libc = ctypes.CDLL(None, use_errno=True)
    def checked(result):
        if result < 0:
            raise OSError(ctypes.get_errno(), "Linux 核心或容器未開放 Landlock 寫入隔離")
        return result
    create, add, restrict = 444, 445, 446
    if checked(libc.syscall(create, 0, 0, 1)) < 3:
        raise ValueError("Hermes worktree 需要 Landlock ABI 3。")
    write_file = 1 << 1
    truncate = 1 << 14
    # REMOVE_DIR through REFER, plus WRITE_FILE and TRUNCATE.
    rights = write_file | sum(1 << bit for bit in range(4, 15))
    rules = ctypes.c_uint64(rights)
    fd = checked(libc.syscall(create, ctypes.byref(rules), ctypes.sizeof(rules), 0))
    class PathRule(ctypes.Structure):
        _pack_ = 1
        _fields_ = [("access", ctypes.c_uint64), ("parent", ctypes.c_int32)]
    try:
        for path in paths:
            target = os.open(path, os.O_PATH | os.O_CLOEXEC)
            try:
                rule = PathRule(rights if Path(path).is_dir() else write_file | truncate, target)
                checked(libc.syscall(add, fd, 1, ctypes.byref(rule), 0))
            finally:
                os.close(target)
        checked(libc.prctl(38, 1, 0, 0, 0))  # PR_SET_NO_NEW_PRIVS
        checked(libc.syscall(restrict, fd, 0))
    finally:
        os.close(fd)


@lru_cache(maxsize=1)
def available():
    if sys.platform == "darwin":
        return os.access("/usr/bin/sandbox-exec", os.X_OK)
    if sys.platform == "linux":
        return subprocess.run([sys.executable, "-I", "-B", __file__, "--probe"],
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0
    return False


def state_home(state):
    return Path(state or os.environ.get("HERMES_HOME") or "~/.hermes").expanduser().resolve()


def readonly_error(cwd, state):
    root, home = Path(cwd).resolve(), state_home(state)
    if (home.is_relative_to(root) or (home / "tmp").resolve().is_relative_to(root)
            or (sys.platform == "linux" and root.is_relative_to(home))):
        return "Hermes 的執行資料與專案目錄重疊，無法保證專案唯讀。"
    return None


def command(argv, cwd, state="", *, readonly=False):
    mode = "--readonly" if readonly else "--worktree"
    return [sys.executable, "-I", "-B", __file__, mode, cwd, state, *argv]


def launch(cwd, state, argv, *, readonly):
    root = Path(cwd).resolve()
    home = state_home(state)
    error = readonly_error(cwd, state) if readonly else None
    if error:
        raise ValueError(error)
    os.environ.pop("HERMES_YOLO_MODE", None)
    os.environ.update(TERMINAL_CWD=str(root), HERMES_WRITE_SAFE_ROOT=os.devnull if readonly else str(root), PYTHONDONTWRITEBYTECODE="1")
    # The private temporary directory is inside Hermes state, outside the reviewed files.
    home.mkdir(mode=0o700, parents=True, exist_ok=True)
    temp = home / "tmp"
    temp.mkdir(mode=0o700, exist_ok=True)
    os.environ["TMPDIR"] = str(temp)
    paths = [home, Path(os.devnull)]
    if not readonly:
        paths.append(root)
    if sys.platform == "darwin":
        locations = " ".join("(subpath " + json.dumps(str(p), ensure_ascii=False) + ")" for p in paths)
        profile = "(version 1)(allow default)(deny file-write*)(allow file-write* " + locations + ")"
        if readonly:
            profile += "(deny file-write* (subpath " + json.dumps(str(root), ensure_ascii=False) + "))"
        argv = ["/usr/bin/sandbox-exec", "-p", profile, *argv]
    elif sys.platform == "linux":
        linux_rules(paths)
    else:
        raise ValueError("這台機器不支援 Hermes worktree 寫入隔離。")
    os.execvp(argv[0], argv)


if __name__ == "__main__":
    if sys.argv[1:] == ["--probe"]:
        linux_rules([])
    elif sys.argv[1] in ("--readonly", "--worktree"):
        launch(sys.argv[2], sys.argv[3], sys.argv[4:], readonly=sys.argv[1] == "--readonly")
    else:
        sys.exit("unknown Hermes isolation mode")
