#!/bin/zsh
# Builds AgentRoom.app with swiftc (Command Line Tools are enough) and installs it to ~/Applications.
# Build output goes to ~/Library/Caches so nothing binary lands in the Resilio-synced folder.
set -euo pipefail
SRC="$(cd "$(dirname "$0")" && pwd)"
ROOT=${SRC:h}
OUT=~/Library/Caches/AgentRoom-build
mkdir -p $OUT
APP=$OUT/AgentRoom.app

if [[ ! -f $OUT/AppIcon.icns ]]; then
  swiftc -O "$SRC/make_icon.swift" -o $OUT/make_icon -framework Cocoa
  $OUT/make_icon $OUT/icon_1024.png
  ICONSET=$OUT/AppIcon.iconset
  rm -rf $ICONSET; mkdir -p $ICONSET
  for s in 16 32 128 256 512; do
    sips -z $s $s $OUT/icon_1024.png --out $ICONSET/icon_${s}x${s}.png >/dev/null
    d=$((s * 2)); sips -z $d $d $OUT/icon_1024.png --out $ICONSET/icon_${s}x${s}@2x.png >/dev/null
  done
  iconutil -c icns $ICONSET -o $OUT/AppIcon.icns
fi

rm -rf $APP
mkdir -p $APP/Contents/MacOS $APP/Contents/Resources
swiftc -O "$SRC/AgentRoom.swift" -o $APP/Contents/MacOS/AgentRoom -framework Cocoa -framework WebKit -framework UserNotifications -framework ServiceManagement
cp "$SRC/Info.plist" $APP/Contents/Info.plist
RUNTIME="$APP/Contents/Resources/AgentRoom"
mkdir -p "$RUNTIME"/{server,web,remote}
cp "$ROOT"/server/*.py "$RUNTIME/server/"
cp "$ROOT"/web/{index.html,app.js,project-policy.js,custom-agents.js,i18n.js,style.css} "$RUNTIME/web/"
cp "$ROOT"/remote/{setup_host.sh,host_gate.py,host_login.sh} "$RUNTIME/remote/"
cp $OUT/AppIcon.icns $APP/Contents/Resources/AppIcon.icns
KC=~/Library/Keychains/agentroom-signing.keychain-db
if SHA=$(zsh "$SRC/signing.sh") && [[ -n "$SHA" ]] && codesign --force --sign "$SHA" --keychain $KC $APP 2>/dev/null; then
  echo "signed with AgentRoom Local Signing ($SHA)"
else
  echo "stable signing unavailable, using ad-hoc (macOS may ask for Documents access again)"
  codesign --force --sign - $APP
fi

mkdir -p ~/Applications
rm -rf ~/Applications/AgentRoom.app
cp -R $APP ~/Applications/AgentRoom.app
echo "installed ~/Applications/AgentRoom.app"
