#!/bin/zsh
# Finder entry point. Leave the installer open while macOS installs any missing tools.
set -eu
cd -- "${0:A:h}"
if ! xcode-select -p >/dev/null 2>&1; then
  echo "請在 macOS 視窗安裝命令列工具。完成後此視窗會繼續安裝 CoMons。"
  xcode-select --install
  until xcode-select -p >/dev/null 2>&1; do sleep 3; done
fi
if pgrep -u "$UID" -x "CoMons|AgentRoom" >/dev/null; then
  echo "請等目前的工作完成，然後在 CoMons 按 ⌘Q。退出後這裡會繼續安裝。"
  while pgrep -u "$UID" -x "CoMons|AgentRoom" >/dev/null; do sleep 1; done
fi
echo "正在安裝 CoMons…"
unset HOST_SSH
./install.sh
open "$HOME/Applications/CoMons.app"
echo "CoMons 已開啟，可以關閉這個視窗。"
