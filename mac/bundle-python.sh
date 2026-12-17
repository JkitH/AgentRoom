#!/bin/zsh
# Called by build.sh --dmg with a private build directory and a new runtime path.
set -euo pipefail
export LC_ALL=C
work=$1
dest=$2
release=20261215
version=3.13.18
python=python${version%.*}
stdlib=lib/$python
repo=astral-sh/python-build-standalone
source "${0:A:h}/download.sh"
mkdir -p "$dest/bin" "$dest/lib" "$dest/licenses"

extract_python() {
  local arch=$1 name="cpython-$version+$release-$1-apple-darwin-install_only_stripped.tar.gz"
  fetch "$name" "https://github.com/$repo/releases/download/$release/$name" "$2"
  mkdir "$work/$arch"
  # The interpreter is statically linked. Omit development tools, pip and the Tk GUI.
  tar -xzf "$cache/$name" -C "$work/$arch" --exclude 'config-*-darwin' --exclude __pycache__ \
    --exclude site-packages --exclude ensurepip --exclude idlelib --exclude tkinter \
    --exclude '_tkinter.*' --exclude 'turtle*' "python/bin/$python" "python/$stdlib"
}

extract_python aarch64 d48c41b0e03bb060c3a87e18b00e4b1947671fb0286fa6c9066e1637f40c82c8
extract_python x86_64 f42a1c210e73a27dcbecb5bafc0ef6733b5d9f2606c73fc714ecef3e3428cfc0
source_archive="python-build-standalone-$release.tar.gz"
fetch "$source_archive" "https://codeload.github.com/$repo/tar.gz/refs/tags/$release" \
  05b0f102c23732e11ebeab2a65e5e16c378cd786eaf59c4337772ec15f023fb0
tar -xzf "$cache/$source_archive" -C "$dest/licenses" --strip-components 1 "python-build-standalone-$release/LICENSE*"

arm="$work/aarch64/python"
intel="$work/x86_64/python"
cp -R "$arm/$stdlib" "$dest/lib/"
# The pure Python files are shared except for the platform build settings.
config=_sysconfigdata__darwin_darwin.py
mv "$dest/$stdlib/$config" "$dest/$stdlib/_sysconfig_arm64.py"
cp "$intel/$stdlib/$config" "$dest/$stdlib/_sysconfig_x86_64.py"
cat > "$dest/$stdlib/$config" <<'PY'
import os
if os.uname().machine == "arm64":
    from _sysconfig_arm64 import build_time_vars
else:
    from _sysconfig_x86_64 import build_time_vars
PY

lipo -create "$arm/bin/$python" "$intel/bin/$python" -output "$dest/bin/python3"
for module in "$arm/$stdlib/lib-dynload/"*.so; do
  rel="$stdlib/lib-dynload/${module:t}"
  lipo -create "$module" "$intel/$rel" -output "$dest/$rel"
done
native=("$dest/bin/python3" "$dest/$stdlib/lib-dynload/"*.so)
codesign --force --sign - "${native[@]}"
codesign --verify --strict --all-architectures "${native[@]}"
"$dest/bin/python3" -IB -c 'import ctypes, fcntl, hashlib, http.server, json, sqlite3, ssl, sys, tarfile, zipfile; print(sys.version)'
