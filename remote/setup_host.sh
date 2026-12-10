#!/bin/zsh
# Run ON THE HOST. Installs the AgentRoom gate and authorizes the laptop's dedicated key,
# restricted to the laptop's Tailscale address and to the gate script only.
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
AK=~/.ssh/authorized_keys

mkdir -p $BASE/scratch $BASE/runs
# install (not cp) replaces the read-only copies when this is run again to update the gate
install -m 400 "$HERE/../server/project_folders.py" $BASE/project_folders.py
install -m 500 "$HERE/host_gate.py" $BASE/gate.py
install -m 400 "$HERE/../server/syncstate.py" $BASE/syncstate.py
install -m 400 "$HERE/../server/attachments.py" $BASE/attachments.py
install -m 400 "$HERE/../server/skillpack.py" $BASE/skillpack.py
install -m 500 "$HERE/host_login.sh" $BASE/login.sh
chmod 700 $BASE

KEYBODY=$(echo "$PUB" | awk '{print $2}')
mkdir -p -m 700 ~/.ssh
touch $AK; chmod 600 $AK
if grep -Fq "ssh-ed25519 $KEYBODY" $AK; then
  echo "key already authorized"
else
  cp $AK $AK.bak-$(date +%Y%m%d-%H%M%S)-agentroom
  echo "from=\"$LAPTOP_IP\",command=\"/usr/bin/python3 $BASE/gate.py\",no-port-forwarding,no-X11-forwarding,no-agent-forwarding,no-pty ${PUB}" >> $AK
  echo "key authorized (restricted to $LAPTOP_IP, gate only)"
fi
