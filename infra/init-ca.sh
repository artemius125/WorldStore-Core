#!/usr/bin/env bash
# One-time switch of a state directory to a private CA and a 90-day server leaf.
# Usage: bash infra/init-ca.sh /abs/envfile "IP:127.0.0.1,DNS:localhost"
set -euo pipefail
umask 077
cd "$(dirname "$0")/.."
envfile=${1:?absolute path to protected env file}
san=${2:?subjectAltName list, e.g. IP:127.0.0.1,DNS:localhost}
[[ $envfile = /* && $(stat -c %a "$envfile") = 600 && -O $envfile ]]
source "$envfile"
priv="$WS_STATE_DIR/private"
[[ -d $priv ]]
ref=""
[[ -f $priv/tls.key ]] && ref=$(stat -c '%u:%g' "$priv/tls.key")
stamp=$(date -u +%Y%m%dT%H%M%SZ)
tmp=$(mktemp -d "$priv/.ca-init.XXXXXXXX")
trap 'rm -rf -- "$tmp"' EXIT

if [[ ! -s $priv/ca.key || ! -s $priv/ca.crt ]]; then
  openssl req -x509 -newkey rsa:4096 -nodes -days 3650 -sha256 \
    -subj "/CN=WorldStore Private CA/O=WorldStore" \
    -addext "basicConstraints=critical,CA:TRUE,pathlen:0" \
    -addext "keyUsage=critical,keyCertSign,cRLSign" \
    -keyout "$priv/ca.key" -out "$priv/ca.crt" 2>/dev/null
  chmod 600 "$priv/ca.key" "$priv/ca.crt"
fi
if [[ -n $ref ]]; then chown "$ref" "$priv/ca.key" "$priv/ca.crt"; fi

cat > "$tmp/tls.san" <<EOF
[v3_leaf]
basicConstraints=critical,CA:FALSE
keyUsage=critical,digitalSignature,keyEncipherment
extendedKeyUsage=serverAuth
subjectAltName=$san
EOF
openssl req -new -newkey rsa:3072 -nodes -subj "/CN=localhost" \
  -keyout "$tmp/tls.key" -out "$tmp/leaf.csr" 2>/dev/null
openssl x509 -req -in "$tmp/leaf.csr" -CA "$priv/ca.crt" -CAkey "$priv/ca.key" \
  -CAserial "$priv/ca.srl" -CAcreateserial -days 90 -sha256 \
  -extfile "$tmp/tls.san" -extensions v3_leaf -out "$tmp/server.crt" 2>/dev/null
openssl verify -purpose sslserver -CAfile "$priv/ca.crt" "$tmp/server.crt" >/dev/null
chmod 600 "$tmp/tls.key" "$tmp/server.crt" "$tmp/tls.san"
if [[ -n $ref ]]; then chown "$ref" "$tmp/tls.key" "$tmp/server.crt" "$tmp/tls.san"; fi

if [[ -s $priv/server.crt || -s $priv/tls.key ]]; then
  backup="$priv/cert-backup-$stamp"
  mkdir -m 700 "$backup"
  cp -a "$priv/server.crt" "$priv/tls.key" "$backup/" 2>/dev/null || true
  if [[ -n $ref ]]; then chown -R "$ref" "$backup"; fi
fi
mv -f "$tmp/tls.san" "$priv/tls.san"
mv -f "$tmp/tls.key" "$priv/tls.key"
mv -f "$tmp/server.crt" "$priv/server.crt"
echo "CA ready: $priv/ca.crt; leaf issued until $(openssl x509 -in "$priv/server.crt" -noout -enddate | cut -d= -f2)"
