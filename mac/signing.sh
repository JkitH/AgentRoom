#!/bin/zsh
# Prints the SHA-1 of a stable local code-signing identity for AgentRoom, creating it on first use.
# Why: macOS remembers the "Documents folder" permission per signature. An ad-hoc signature changes
# on every rebuild (so macOS asks again); a fixed self-signed identity keeps the permission.
# The identity lives in its own keychain file (not your login keychain), unlocked with a random
# password stored next to AgentRoom's data. It can only sign; nothing trusts it for anything else.
set -euo pipefail
DATA=~/Library/Application\ Support/AgentRoom
KC=~/Library/Keychains/agentroom-signing.keychain-db
PWF="$DATA/signing-pass"
NAME="AgentRoom Local Signing"
mkdir -p "$DATA"

if [[ ! -f $KC ]]; then
  umask 077
  /usr/bin/openssl rand -hex 24 > "$PWF"
  PW=$(cat "$PWF")
  TMP=$(mktemp -d)
  cat > $TMP/req.cnf <<EOF
[req]
distinguished_name=dn
x509_extensions=ext
prompt=no
[dn]
CN=$NAME
[ext]
basicConstraints=critical,CA:false
keyUsage=critical,digitalSignature
extendedKeyUsage=critical,codeSigning
EOF
  /usr/bin/openssl req -x509 -newkey rsa:2048 -nodes -days 3650 -config $TMP/req.cnf \
    -keyout $TMP/key.pem -out $TMP/cert.pem 2>/dev/null
  /usr/bin/openssl pkcs12 -export -inkey $TMP/key.pem -in $TMP/cert.pem -name "$NAME" \
    -out $TMP/id.p12 -passout pass:$PW 2>/dev/null
  OLDLIST=(${(f)"$(security list-keychains -d user | sed -e 's/^ *"//' -e 's/"$//')"})
  security create-keychain -p "$PW" $KC
  security list-keychains -d user -s "${OLDLIST[@]}"   # keep it out of the normal keychain list
  security set-keychain-settings $KC          # no auto-lock
  security import $TMP/id.p12 -k $KC -P "$PW" -f pkcs12 -T /usr/bin/codesign >/dev/null
  security set-key-partition-list -S apple-tool:,apple:,codesign: -s -k "$PW" $KC >/dev/null
  rm -rf $TMP
fi

security unlock-keychain -p "$(cat "$PWF")" $KC
security find-certificate -c "$NAME" -Z $KC | awk '/SHA-1 hash:/{print $3; exit}'
