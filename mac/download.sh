# Shared by the two DMG bundlers. Verify the cache on every build.
cache=${AGENTROOM_DOWNLOAD_CACHE:-${AGENTROOM_PYTHON_CACHE:-$HOME/Library/Caches/AgentRoom-build/downloads}}
mkdir -p "$cache"

fetch() {
  local name=$1 url=$2 sha=$3 file="$cache/$1"
  if [[ ! -f "$file" ]]; then
    /usr/bin/curl -fsSL --retry 2 --proto '=https' "$url" -o "$work/$name"
    file="$work/$name"
  fi
  if [[ $(/usr/bin/shasum -a 256 < "$file") != "$sha  -" ]]; then
    echo "SHA-256 mismatch for $file" >&2
    exit 1
  fi
  if [[ "$file" != "$cache/$name" ]]; then
    mv "$file" "$cache/$name"
  fi
}
