#!/usr/bin/env bash
# Restore into an unused project only. Never replace or stop a running stack.
set -euo pipefail
umask 077
archive=${1:?absolute archive path}
key=${2:?absolute key path}
state=${3:?new absolute state path}
project=${4:?unused ws-restore-* project}
port=${5:-28743}
[[ $archive = /* && $key = /* && $state =~ ^/[a-zA-Z0-9_./-]+$ && $UID != 0 ]]
[[ $project =~ ^ws-restore-[a-z0-9-]+$ && $port =~ ^[1-9][0-9]{3,4}$ ]]
[[ -z $(docker ps -aq --filter "label=com.docker.compose.project=$project") ]]
mkdir -m 700 "$state"
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
gpg --batch --pinentry-mode loopback --passphrase-file "$key" -o "$tmp/archive.tgz" -d "$archive"
tar -xzf "$tmp/archive.tgz" -C "$tmp"
(cd "$tmp"; sha256sum --quiet -c SHA256SUMS)
mv "$tmp/private" "$tmp/data" "$state/"
envfile="$state/restore.env"
grep -E '^WS_(ADMIN|DB)_PASSWORD=[a-f0-9]{64}$' "$tmp/state.env" > "$envfile"
[[ $(wc -l < "$envfile") = 2 ]]
cat >> "$envfile" <<EOF
WS_STATE_DIR=$state
WS_PROJECT=$project
WS_TARGET=runtime
WS_UID=$UID
WS_GID=$(id -g)
WORLDSTORE_BIND=127.0.0.1
WS_PORT=$port
EOF
cd "$(dirname "$0")/.."
source "$envfile"
dc(){ docker compose -p "$project" --env-file "$envfile" -f infra/compose.yaml "$@"; }
dc build api
dc up -d --wait db
export WS_ADMIN_DATABASE_URL="postgresql://postgres:$WS_ADMIN_PASSWORD@db:5432/ws"
dc run -T --rm --no-deps -e WS_ADMIN_DATABASE_URL -e WS_ROLE_ONLY=1 api python -m infra.init
dc exec -T db pg_restore --single-transaction --exit-on-error -U postgres -d ws < "$tmp/db.dump"
dc run -T --rm --no-deps -e WS_ADMIN_DATABASE_URL api python -m infra.verify_files
dc run -T --rm --no-deps api python -c 'from ws.db import check_runtime; check_runtime()'
dc up -d --wait api
