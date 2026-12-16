#!/usr/bin/env bash
set -euo pipefail
umask 077
cd "$(dirname "$0")/.."
envfile=${1:?absolute path to protected env file}
[[ $envfile = /* && $(stat -c %a "$envfile") = 600 && -O $envfile ]]
source "$envfile"
[[ $WS_STATE_DIR = /* && -d $WS_STATE_DIR/data && $WS_UID = "$UID" && $UID != 0 ]]
mkdir -p "$WS_STATE_DIR/integrity"
exec 9>"$WS_STATE_DIR/integrity/run.lock"
flock -n 9 || exit 0
db=$(docker compose -p "$WS_PROJECT" --env-file "$envfile" -f infra/compose.yaml ps -q db)
[[ -n $db ]]
tmp=$(mktemp "$WS_STATE_DIR/private/.integrity.XXXXXXXX")
trap 'rm -f -- "$tmp"' EXIT
export WS_ADMIN_DATABASE_URL="postgresql://postgres:$WS_ADMIN_PASSWORD@127.0.0.1:5432/ws"
docker run --rm --name "$WS_PROJECT-integrity" --network "container:$db" \
  --user "$WS_UID:$WS_GID" --read-only --memory 256m --cpus 0.5 \
  --cap-drop ALL --security-opt no-new-privileges \
  -v "$WS_STATE_DIR/data:/data:ro" -v "$WS_STATE_DIR/integrity:/integrity" \
  -e WS_ADMIN_DATABASE_URL "$WS_PROJECT-api" python -m infra.integrity > "$tmp"
[[ -s $tmp ]]
mv -f -- "$tmp" "$WS_STATE_DIR/private/integrity.json"
