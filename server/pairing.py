"""Install the restricted gate using one interactive OpenSSH login from the laptop."""
from __future__ import annotations

import os
from pathlib import Path
import shlex
import signal
import subprocess
import sys
import tarfile
import tempfile
import time


GATE_FILES = (
    "remote/setup_host.sh", "remote/host_gate.py", "remote/host_login.sh", "remote/interactive.py",
    "server/ssh_protocol.py", "server/ssh_group.py", "server/antigravity_acp.py", "server/claude_stdio.py", "server/codex_stdio.py", "server/rpc_stdio.py", "server/stream_io.py",
    "server/agent_capabilities.py", "server/antigravity_cli.py",
    "server/hermes_approval_scope.py", "server/hermes_gateway.py", "server/hermes_stdio.py",
    "server/claude_cli.py", "server/codex_cli.py", "server/codex_analysis.py", "server/review_evidence.py", "server/worktree_reviews.py", "server/worktree_editor.py", "server/handoff.py", "server/hermes_model.py", "server/hermes_worktree.py", "server/project_folders.py", "server/syncstate.py", "server/attachments.py", "server/skillpack.py",
)
# sshd supplies the observed peer address. setup_host validates it and scopes the key to it.
REMOTE_INSTALL = """set -eu
umask 077
if ! /usr/bin/xcode-select -p >/dev/null 2>&1; then
    /usr/bin/xcode-select --install || true
    exit 78
fi
stage=$(mktemp -d)
trap 'rm -rf "$stage"' EXIT
cd "$stage"
tar -xzf -
LAPTOP_IP=${SSH_CONNECTION%% *} /bin/zsh remote/setup_host.sh "$(cat laptop.pub)"
"""
LOGIN_TIMEOUT = 240


def pack_gate(root: Path, work: Path, public_key: str) -> Path:
    (work / "laptop.pub").write_text(public_key + "\n")
    path = work / "gate.tgz"
    with tarfile.open(path, "w:gz", dereference=True) as archive:
        for name in GATE_FILES:
            archive.add(root / name, arcname=name, recursive=False)
        archive.add(work / "laptop.pub", arcname="laptop.pub")
    return path


def install_args(target: str, ssh: str, known_hosts_option: str, *, prompt: bool) -> list:
    return [ssh, "-T", "-o", "BatchMode=" + ("no" if prompt else "yes"), "-o", "ConnectTimeout=12",
            "-o", "ForwardAgent=no", "-o", "ClearAllForwardings=yes", "-o", "ControlPath=none",
            "-o", "StrictHostKeyChecking=" + ("ask" if prompt else "yes"), "-o", known_hosts_option,
            "--", target, "/bin/sh -c " + shlex.quote(REMOTE_INSTALL)]


def update_gate(root: Path, target: str, public_key: str, known_hosts_option: str) -> str:
    """Reinstall the gate with the user's own SSH login, never prompting. Return why it failed, or ""."""
    with tempfile.TemporaryDirectory(prefix="AgentRoom-update-") as tmp:
        archive = pack_gate(root, Path(tmp), public_key)
        ssh = os.environ.get("AGENTROOM_SSH", "/usr/bin/ssh")
        try:
            with archive.open("rb") as stdin:
                res = subprocess.run(install_args(target, ssh, known_hosts_option, prompt=False), stdin=stdin,
                                     env=dict(os.environ, SSH_ASKPASS_REQUIRE="never"), stdout=subprocess.DEVNULL,
                                     stderr=subprocess.PIPE, timeout=90)
        except (OSError, subprocess.TimeoutExpired) as e:
            return str(e)[:200]
    return "" if res.returncode == 0 else res.stderr.decode("utf-8", "replace").strip()[-200:] or f"exit {res.returncode}"


def install_gate(root: Path, target: str, public_key: str, known_hosts_option: str):
    """Open the system Terminal so OpenSSH owns host verification and password prompts."""
    with tempfile.TemporaryDirectory(prefix="AgentRoom-pair-") as tmp:
        work = Path(tmp)
        pack_gate(root, work, public_key)
        script = work / "連接 Mac mini.command"
        ssh = os.environ.get("AGENTROOM_SSH", "/usr/bin/ssh")
        command = [sys.executable, "-B", str(Path(__file__).resolve()), tmp, target, ssh, known_hosts_option]
        script.write_text("#!/bin/zsh\nexec " + shlex.join(command) + "\n")
        script.chmod(0o700)
        subprocess.run(["open", "-a", "Terminal", str(script)], check=True, timeout=15)
        result = work / "result"
        deadline = time.monotonic() + LOGIN_TIMEOUT + 30
        while not result.exists():
            if time.monotonic() >= deadline:
                raise RuntimeError("SSH 配對已逾時。請重新連線並在筆電終端機完成登入。")
            time.sleep(0.25)
        reason = result.read_text()
        if reason != "ok":
            raise RuntimeError(reason)


def terminal_login(work: Path, target: str, ssh: str, known_hosts_option: str) -> int:
    def interrupted(signum, frame):
        raise KeyboardInterrupt

    print(f"正在連接 {target}。請依 SSH 提示確認主機或登入。", flush=True)
    reason = "SSH 配對已取消。"
    signal.signal(signal.SIGHUP, interrupted)
    try:
        with (work / "gate.tgz").open("rb") as archive:
            args = install_args(target, ssh, known_hosts_option, prompt=True)
            # stdin carries the archive. OpenSSH reads interactive answers from its controlling tty.
            res = subprocess.run(args, stdin=archive, env=dict(os.environ, SSH_ASKPASS_REQUIRE="never"),
                                 timeout=LOGIN_TIMEOUT)
            if res.returncode == 0:
                reason = "ok"
            elif res.returncode == 78:
                reason = "請在 Mac mini 完成 macOS 命令列工具安裝，再回到筆電按「連線並設定」。"
            else:
                reason = "SSH 或門衛安裝失敗。請查看終端機訊息，確認遠端登入、帳號和位址後再試。"
    except subprocess.TimeoutExpired:
        reason = "SSH 登入逾時，請重試。"
    except OSError as e:
        reason = f"無法啟動 SSH 配對：{e}"
    except KeyboardInterrupt:
        pass
    # Rename only after writing, so the service always reads a complete result.
    if work.exists():
        pending = work / "result.tmp"
        pending.write_text(reason)
        pending.replace(work / "result")
    print("門衛已安裝，請回到 AgentRoom 查看連線結果。" if reason == "ok" else reason)
    return 0 if reason == "ok" else 1


if __name__ == "__main__":
    sys.exit(terminal_login(Path(sys.argv[1]), *sys.argv[2:]))
