#!/bin/zsh
# Build the standalone Git commands used by AgentRoom's local worktree reviews.
set -euo pipefail
export LC_ALL=C PATH=/usr/bin:/bin:/usr/sbin:/sbin
work=$1
dest=$2
min_os=$3
version=2.56.1
archive=git-$version.tar.xz
source "${0:A:h}/download.sh"
fetch "$archive" "https://www.kernel.org/pub/software/scm/git/$archive" \
  f0b0bf89264b9bd2e1c640363e7529643989da76281600473c50745cd34a607f
tar -xJf "$cache/$archive" -C "$work"
src="$work/git-$version"

# Git locates its own subcommands and templates after the user moves the app.
# Build only the local CLI with the macOS SDK, without third-party dylibs.
make -s -C "$src" -j 6 git CC=clang prefix=/usr gitexecdir=bin RUNTIME_PREFIX=YesPlease \
  CFLAGS="-Os -arch arm64 -arch x86_64 -mmacosx-version-min=$min_os" COMPUTE_HEADER_DEPENDENCIES=no \
  NO_HOMEBREW=YesPlease NO_DARWIN_PORTS=YesPlease NO_FINK=YesPlease NO_RUST=YesPlease \
  NO_GETTEXT=YesPlease NO_PERL=YesPlease NO_PYTHON=YesPlease NO_TCLTK=YesPlease \
  NO_CURL=YesPlease NO_EXPAT=YesPlease NO_OPENSSL=YesPlease
mkdir -p "$dest/bin" "$dest/share/git-core/templates/info"
cp "$src/git" "$dest/bin/git"
cp "$src/templates/description" "$dest/share/git-core/templates/"
cp "$src/templates/info/exclude" "$dest/share/git-core/templates/info/"
# Ship the exact unmodified upstream source, license and build instructions.
mkdir "$dest/source"
cp "$src/COPYING" "$dest/"
cp "$cache/$archive" "${0:A}" "${0:A:h}/download.sh" "$dest/source/"
for arch in arm64 x86_64; do lipo "$dest/bin/git" -verify_arch $arch; done  # newer tools take one at a time
codesign --force --sign - "$dest/bin/git"
codesign --verify --strict --all-architectures "$dest/bin/git"
"$dest/bin/git" --version
