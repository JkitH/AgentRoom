#!/bin/zsh
# Run ON THE HOST. Installs the AgentRoom gate and authorizes the laptop's dedicated key,
# restricted to the laptop's Tailscale address and to the gate script only.
#   ./setup_host.sh "<contents of the laptop's ~/.ssh/agentroom_host.pub>"
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
PUB="${1:?pass the laptop's public key line}"
LAPTOP_IP="${LAPTOP_IP:?set LAPTOP_IP to the laptop's Tailscale address, e.g. LAPTOP_IP=100.x.y.z}"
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

[[ "$PUB" == ssh-ed25519\ * ]] || { echo "not an ed25519 public key"; exit 1; }
KEYBODY=$(echo "$PUB" | awk '{print $2}')
mkdir -p -m 700 ~/.ssh
touch $AK; chmod 600 $AK
if grep -q "$KEYBODY" $AK; then
  echo "key already authorized"
else
  cp $AK $AK.bak-$(date +%Y%m%d-%H%M%S)-agentroom
  echo "from=\"$LAPTOP_IP\",command=\"/usr/bin/python3 $BASE/gate.py\",no-port-forwarding,no-X11-forwarding,no-agent-forwarding,no-pty ${PUB}" >> $AK
  echo "key authorized (restricted to $LAPTOP_IP, gate only)"
fi
