#!/bin/zsh
# Run ON THE LAPTOP. Makes the dedicated key for reaching Hermes on the host, writes the
# default settings, and builds AgentRoom.app (which runs the service itself while open).
# Then authorize the printed key on the host with remote/setup_host.sh.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")" && pwd)"
DATA=~/Library/Application\ Support/AgentRoom
HOST_SSH="${HOST_SSH:?set HOST_SSH=user@host-tailscale-ip, e.g. HOST_SSH=me@100.x.y.z ./install.sh}"
mkdir -p ~/Library/Logs/AgentRoom "$DATA"

# Hermes lives on the host: dedicated key + default settings, first install only.
if [[ ! -f ~/.ssh/agentroom_host ]]; then
  ssh-keygen -q -t ed25519 -N "" -C "agentroom@$(hostname -s)" -f ~/.ssh/agentroom_host
fi
if [[ ! -f "$DATA/config.json" ]]; then
  /usr/bin/python3 - "$DATA/config.json" "$HOST_SSH" "$HOME" <<'EOF'
import json, sys
path, host, home = sys.argv[1:4]
user = host.split("@")[0]
cfg = {"agents": {"hermes": {"remote": host, "ssh_key": "~/.ssh/agentroom_host"}},
       "path_map": [[f"{home}/Documents/GitHub", f"/Users/{user}/Documents/GitHub"]]}
json.dump(cfg, open(path, "w"), indent=2)
EOF
fi

"$ROOT/mac/build.sh"
echo
echo "主機需要授權這把鑰匙（在主機上執行 remote/setup_host.sh \"<下面這行>\"）："
cat ~/.ssh/agentroom_host.pub
