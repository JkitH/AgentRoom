#!/bin/zsh
# Default: build for this Mac and install in ~/Applications.
# --dmg: build a universal app with private Python and Git, without installing it.
set -euo pipefail
SRC="$(cd "$(dirname "$0")" && pwd)"
ROOT=${SRC:h}
case "${1:-}" in
  "") OUT=~/Library/Caches/AgentRoom-build ;;
  --dmg)
    OUT=$(mktemp -d "${TMPDIR:-/tmp}/CoMons-dmg.XXXXXXXX")
    trap 'rm -rf -- "$OUT"' EXIT
    ;;
  *) echo "Usage: $0 [--dmg]" >&2; exit 2 ;;
esac
mkdir -p $OUT
APP=$OUT/CoMons.app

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
SWIFT_ARGS=(-O "$SRC/AgentRoom.swift" -framework Cocoa -framework WebKit -framework UserNotifications -framework ServiceManagement)
if [[ ${1:-} == --dmg ]]; then
  MIN_OS=$(/usr/libexec/PlistBuddy -c 'Print :LSMinimumSystemVersion' "$SRC/Info.plist")
  for arch in arm64 x86_64; do
    swiftc "${SWIFT_ARGS[@]}" -D BUNDLED_PYTHON -target "$arch-apple-macosx$MIN_OS" -o "$OUT/CoMons-$arch"
  done
  lipo -create "$OUT/CoMons-arm64" "$OUT/CoMons-x86_64" -output "$APP/Contents/MacOS/CoMons"
else
  swiftc "${SWIFT_ARGS[@]}" -o "$APP/Contents/MacOS/CoMons"
fi
cp "$SRC/Info.plist" $APP/Contents/Info.plist
RUNTIME="$APP/Contents/Resources/CoMons"
mkdir -p "$RUNTIME"/{server,web,remote}
cp "$ROOT"/server/*.py "$RUNTIME/server/"
cp "$ROOT"/web/*.{html,css,js} "$RUNTIME/web/"
cp "$ROOT"/remote/{setup_host.sh,host_gate.py,host_login.sh,interactive.py} "$RUNTIME/remote/"
cp $OUT/AppIcon.icns $APP/Contents/Resources/AppIcon.icns
if [[ ${1:-} == --dmg ]]; then
  zsh "$SRC/bundle-python.sh" "$OUT" "$APP/Contents/Resources/Python"
  zsh "$SRC/bundle-git.sh" "$OUT" "$APP/Contents/Resources/Git" "$MIN_OS"
  cp "$ROOT/LICENSE" "$APP/Contents/Resources/LICENSE.txt"
  codesign --force --sign - "$APP"
  codesign --verify --deep --strict --all-architectures "$APP"
  # Keep this asset name stable for GitHub's releases/latest/download URL.
  DMG=CoMons-universal.dmg
  mkdir -p "$OUT/image" "$ROOT/dist"
  mv "$APP" "$OUT/image/"
  ln -s /Applications "$OUT/image/Applications"
  cp "$SRC/dmg-readme.txt" "$OUT/image/安裝說明 Read Me.txt"
  hdiutil create -volname CoMons -fs HFS+ -format UDZO -imagekey zlib-level=9 -srcfolder "$OUT/image" "$OUT/$DMG"
  hdiutil verify "$OUT/$DMG"
  mv -f "$OUT/$DMG" "$ROOT/dist/$DMG"
  (cd "$ROOT/dist" && LC_ALL=C /usr/bin/shasum -a 256 "$DMG" > "$DMG.sha256")
  echo "Built $ROOT/dist/$DMG"
  exit 0
fi

KC=~/Library/Keychains/agentroom-signing.keychain-db
if SHA=$(zsh "$SRC/signing.sh") && [[ -n "$SHA" ]] && codesign --force --sign "$SHA" --keychain $KC $APP 2>/dev/null; then
  echo "signed with AgentRoom Local Signing ($SHA)"
else
  echo "stable signing unavailable, using ad-hoc (macOS may ask for Documents access again)"
  codesign --force --sign - $APP
fi

mkdir -p ~/Applications
rm -rf ~/Applications/CoMons.app ~/Applications/AgentRoom.app  # the old name
cp -R $APP ~/Applications/CoMons.app
echo "installed ~/Applications/CoMons.app"
