#!/bin/zsh
# Mount, copy and eject before testing to catch absolute build paths.
set -euo pipefail
cd "${0:A:h:h}"
(cd dist && LC_ALL=C /usr/bin/shasum -a 256 -c AgentRoom-universal.dmg.sha256)
work=$(mktemp -d "${TMPDIR:-/tmp}/AgentRoom-test.XXXXXXXX")
trap 'rm -rf -- "$work"' EXIT
app="$work/測試 Apps/AgentRoom.app"
mkdir -p "$work/mount" "$work/測試 Apps" "$work/home" "$work/tests"
hdiutil attach -readonly -nobrowse -mountpoint "$work/mount" dist/AgentRoom-universal.dmg
trap 'hdiutil detach "$work/mount" && rm -rf -- "$work"' EXIT
[[ $(readlink "$work/mount/Applications") == /Applications ]]
ditto "$work/mount/AgentRoom.app" "$app"
hdiutil detach "$work/mount"
trap 'rm -rf -- "$work"' EXIT
res="$app/Contents/Resources"
codesign --verify --strict --deep --all-architectures "$app"
for exe in "$app/Contents/MacOS/AgentRoom" "$res/Python/bin/python3" "$res/Git/bin/git"; do
  for arch in arm64 x86_64; do lipo "$exe" -verify_arch $arch; done  # newer tools take one at a time
  codesign --verify --strict --all-architectures "$exe"
done

# Point the normal integration fixtures at the packaged service. Only mock the AI CLIs.
ln -s "$res/AgentRoom/server" "$work/server"
cp tests/{check_mac_bundle,test_project_locations,test_worktree_reviews,codex_peer,acp_peer}.py "$work/tests/"
profile='(version 1) (allow default)
  (deny file-read* (subpath "/opt/homebrew") (subpath "/usr/local")
    (subpath "/Library/Developer") (subpath "/Applications/Xcode.app"))
  (deny process-exec (literal "/usr/bin/git") (literal "/usr/bin/python3")
    (literal "/usr/bin/xcode-select") (literal "/usr/bin/xcrun"))'
arch=${1:-$(uname -m)}
/usr/bin/env -i HOME="$work/home" TMPDIR="$work" LANG=en_US.UTF-8 \
  PATH=/usr/bin:/bin:/usr/sbin:/sbin PYTHONDONTWRITEBYTECODE=1 \
  /usr/bin/sandbox-exec -p "$profile" /usr/bin/arch "-$arch" "$res/Python/bin/python3" -EsBu "$work/tests/check_mac_bundle.py"
codesign --verify --strict --deep --all-architectures "$app"
