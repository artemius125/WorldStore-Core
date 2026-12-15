#!/usr/bin/env bash
set -euo pipefail
umask 077
set -C
envfile=${1:?absolute env path}
state=${2:?absolute new state path}
[[ $envfile = /* && ! -e $envfile && $state =~ ^/[a-zA-Z0-9_./-]+$ && $UID != 0 ]]
mkdir -m 700 "$state"
mkdir "$state"/{private,data}
openssl req -x509 -newkey rsa:3072 -nodes -days 30 -subj /CN=localhost \
  -addext subjectAltName=IP:127.0.0.1,DNS:localhost \
  -keyout "$state/private/tls.key" -out "$state/private/server.crt" 2>/dev/null
openssl rand -hex 32 > "$state/private/owner.token"
openssl rand -hex 32 > "$state/private/journal.sha256"
cat > "$envfile" <<EOF
WS_PROJECT=ws-test
WS_TARGET=test
WS_STATE_DIR=$state
WS_UID=$UID
WS_GID=$(id -g)
WS_ADMIN_PASSWORD=$(openssl rand -hex 32)
WS_DB_PASSWORD=$(openssl rand -hex 32)
WORLDSTORE_BIND=127.0.0.1
WS_PORT=18743
EOF
