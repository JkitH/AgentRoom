#!/bin/zsh
# Run ON THE HOST. Installs the AgentRoom gate and authorizes the laptop's dedicated key,
# restricted to the laptop's observed SSH address and to the gate script only.
#   ./setup_host.sh "<contents of the laptop's ~/.ssh/agentroom_host.pub>"
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
PUB="${1:?pass the laptop's public key line}"
LAPTOP_IP="${LAPTOP_IP:?set LAPTOP_IP to the laptop's Tailscale address, e.g. LAPTOP_IP=100.x.y.z}"
/usr/bin/python3 - "$LAPTOP_IP" "$PUB" <<'PYTHON'
import ipaddress, re, sys
try:
    ipaddress.ip_address(sys.argv[1])
except ValueError:
    sys.exit("LAPTOP_IP 請填筆電實際的 Tailscale IP")
if not re.fullmatch(r"ssh-ed25519 [A-Za-z0-9+/]+=*(?: [^\r\n]*)?", sys.argv[2]):
    sys.exit("請提供筆電產生的單行 ed25519 公鑰")
PYTHON
BASE=~/.agentroom-remote

mkdir -p $BASE/scratch $BASE/runs
# Invalidate old interactive channels before replacing any of their dependencies.
rm -f "$BASE/approval-id"
install -m 400 "$HERE/interactive.py" "$BASE/interactive.py"
for module in ssh_protocol ssh_group antigravity_acp claude_stdio codex_stdio rpc_stdio stream_io hermes_approval_scope hermes_gateway hermes_stdio; do
    install -m 400 "$HERE/../server/$module.py" "$BASE/$module.py"
done
# install (not cp) replaces the read-only copies when this is run again to update the gate
install -m 400 "$HERE/../server/project_folders.py" $BASE/project_folders.py
install -m 400 "$HERE/../server/agent_capabilities.py" $BASE/agent_capabilities.py
install -m 400 "$HERE/../server/worktree_reviews.py" $BASE/worktree_reviews.py
install -m 400 "$HERE/../server/worktree_editor.py" $BASE/worktree_editor.py
install -m 400 "$HERE/../server/review_evidence.py" $BASE/review_evidence.py
install -m 400 "$HERE/../server/codex_analysis.py" $BASE/codex_analysis.py
install -m 400 "$HERE/../server/codex_cli.py" $BASE/codex_cli.py
install -m 400 "$HERE/../server/antigravity_cli.py" $BASE/antigravity_cli.py
install -m 400 "$HERE/../server/claude_cli.py" $BASE/claude_cli.py
install -m 400 "$HERE/../server/hermes_worktree.py" $BASE/hermes_worktree.py
install -m 400 "$HERE/../server/hermes_model.py" $BASE/hermes_model.py
install -m 400 "$HERE/../server/handoff.py" $BASE/handoff.py
install -m 500 "$HERE/host_gate.py" $BASE/gate.py
install -m 400 "$HERE/../server/syncstate.py" $BASE/syncstate.py
install -m 400 "$HERE/../server/attachments.py" $BASE/attachments.py
install -m 400 "$HERE/../server/skillpack.py" $BASE/skillpack.py
install -m 500 "$HERE/host_login.sh" $BASE/login.sh
chmod 700 $BASE

# Replace only the managed entry for this dedicated key. Serialize two simultaneous
# pairings so retries preserve other keys and converge on the current source IP.
/usr/bin/python3 - "$LAPTOP_IP" "$PUB" "$BASE/gate.py" <<'PYTHON'
import fcntl, os, re, shlex, sys, tempfile
from pathlib import Path

ip, public_key, gate = sys.argv[1:]
ssh_dir = Path.home() / ".ssh"
ssh_dir.mkdir(mode=0o700, exist_ok=True)
path = (ssh_dir / "authorized_keys").resolve()
identity = " ".join(public_key.split()[:2])
command = "/usr/bin/python3 " + shlex.quote(gate)
quoted_command = command.replace("\\", "\\\\").replace('"', '\\"')
options = f'command="{quoted_command}",no-port-forwarding,no-X11-forwarding,no-agent-forwarding,no-pty'
entry = f'from="{ip}",{options} {identity} agentroom'
managed = re.compile(rb'^from="[^",]+",' + re.escape((options + " " + identity).encode()) + rb'(?=\s|$)')

def uses_key(line):
    # Only parse up to the key body. OpenSSH treats everything after it as a free-form comment.
    fields = shlex.shlex(line.decode("utf-8", "surrogateescape"), posix=True)
    fields.whitespace_split = True
    fields.commenters = ""
    try:
        kind = next(fields, "")
        if kind.startswith("#"):
            return False
        if kind != "ssh-ed25519":
            kind = next(fields, "")
        return kind == "ssh-ed25519" and next(fields, "") == key_body
    except ValueError:
        return False

key_body = identity.split()[1]
os.umask(0o077)
with (ssh_dir / "agentroom-setup.lock").open("a") as lock:
    fcntl.flock(lock, fcntl.LOCK_EX)
    old = path.read_bytes() if path.exists() else b""
    lines = old.splitlines(keepends=True)
    new_lines = []
    seen = False
    for line in lines:
        if not uses_key(line):
            new_lines.append(line)
            continue
        if not managed.match(line):
            sys.exit("這把 SSH 金鑰已有其他用途，請為 AgentRoom 設定專用金鑰")
        if not seen:
            new_lines.append(entry.encode() + b"\n")
            seen = True
    if not seen:
        if new_lines and not new_lines[-1].endswith(b"\n"):
            new_lines.append(b"\n")
        new_lines.append(entry.encode() + b"\n")
    new = b"".join(new_lines)
    if new != old:
        if old:
            with tempfile.NamedTemporaryFile(prefix="authorized_keys.bak-agentroom-", dir=ssh_dir, delete=False) as backup:
                backup.write(old)
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as temp:
            temp.write(new)
        os.replace(temp.name, path)
    path.chmod(0o600)
    import uuid
    stamp = Path(gate).with_name("approval-id")
    with tempfile.NamedTemporaryFile(dir=stamp.parent, delete=False) as temp:
        temp.write(uuid.uuid4().hex.encode())
    os.replace(temp.name, stamp)
    print(f"key authorized (restricted to {ip}, gate only)")
PYTHON
