#!/usr/bin/env bash
# Weekly cron: renew the leaf if it has fewer than 20 days left, then restart API.
# Usage: bash infra/renew-cert.sh /abs/envfile
set -euo pipefail
umask 077
cd "$(dirname "$0")/.."
envfile=${1:?absolute path to protected env file}
[[ $envfile = /* && $(stat -c %a "$envfile") = 600 && -O $envfile ]]
source "$envfile"
priv="$WS_STATE_DIR/private"
ca="$priv/ca.crt" cakey="$priv/ca.key" crt="$priv/server.crt" key="$priv/tls.key" san="$priv/tls.san"
[[ -s $ca && -s $cakey && -s $crt && -s $key && -s $san ]]
if openssl x509 -in "$crt" -noout -checkend $((20 * 86400)) >/dev/null 2>&1; then
  exit 0
fi
tmp=$(mktemp -d "$priv/.renew.XXXXXXXX")
maint="$WS_STATE_DIR/maintenance"
created=0
cleanup() {
  rm -rf -- "$tmp"
  if [[ $created = 1 ]]; then rm -f -- "$maint"; fi
}
trap cleanup EXIT
ref=$(stat -c '%u:%g' "$key")
openssl req -new -newkey rsa:3072 -nodes -subj "/CN=localhost" \
  -keyout "$tmp/tls.key" -out "$tmp/leaf.csr" 2>/dev/null
openssl x509 -req -in "$tmp/leaf.csr" -CA "$ca" -CAkey "$cakey" \
  -CAserial "$priv/ca.srl" -CAcreateserial -days 90 -sha256 \
  -extfile "$san" -extensions v3_leaf -out "$tmp/server.crt" 2>/dev/null
openssl verify -purpose sslserver -CAfile "$ca" "$tmp/server.crt" >/dev/null
chmod 600 "$tmp/tls.key" "$tmp/server.crt"
if [[ $(id -u) = 0 ]]; then chown "$ref" "$tmp/tls.key" "$tmp/server.crt"; fi
if [[ ! -e $maint ]]; then touch "$maint"; created=1; fi
mv -f "$tmp/tls.key" "$key"
mv -f "$tmp/server.crt" "$crt"
bash infra/ws.sh "$envfile" stop
bash infra/ws.sh "$envfile" up
echo "certificate renewed until $(openssl x509 -in "$crt" -noout -enddate | cut -d= -f2)"
