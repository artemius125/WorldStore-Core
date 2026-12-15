#!/usr/bin/env bash
set -euo pipefail
umask 077
cd "$(dirname "$0")/.."
envfile=${1:?absolute path to protected env file}
[[ $envfile = /* && $(stat -c %a "$envfile") = 600 && -O $envfile ]]
# Trusted administrator-owned shell assignments only.
source "$envfile"
shift
dc(){ docker compose -p "$WS_PROJECT" --env-file "$envfile" -f infra/compose.yaml "$@"; }
admin(){
  WS_ADMIN_DATABASE_URL="postgresql://postgres:$WS_ADMIN_PASSWORD@db:5432/ws" \
    dc run -T --rm --no-deps -e WS_ADMIN_DATABASE_URL "$@"
}
db(){ dc up -d --wait db; }
init(){ db; admin api python -m infra.init; }
case ${1:-} in
  build) dc build --pull api ;;
  init) init ;;
  up) init; dc up -d --wait api ;;
  stop) dc stop api ;;
  status) dc ps ;;
  audit) dc run -T --rm --no-deps api python -m infra.audit ;;
  test)
    [[ $WS_TARGET = test && $WS_PROJECT = ws-test && $WORLDSTORE_BIND = 127.0.0.1 ]]
    init
    shift
    # Share only this disposable database's network namespace. The QA fixture
    # requires loopback and creates and drops its own databases.
    export WS_QA_ADMIN="postgresql://postgres:$WS_ADMIN_PASSWORD@127.0.0.1:5432/postgres"
    extra=()
    if [[ -n ${WS_QA_JOURNAL_DIR:-} ]]; then
      for module in journal_server worldstore_bridge; do
        file="$WS_QA_JOURNAL_DIR/$module.py"
        [[ -f $file && $file = /* ]]
        extra+=(-v "$file:/bridge/$module.py:ro")
      done
      extra+=(-e WS_QA_JOURNAL_DIR=/bridge)
    fi
    docker run --rm --network "container:$(dc ps -q db)" --read-only \
      --tmpfs /tmp:mode=1777,size=256m --cap-drop ALL --security-opt no-new-privileges \
      "${extra[@]}" -e WS_QA_ADMIN -e WS_QA_REQUIRE_VECTOR=1 "$WS_PROJECT-api" python -m pytest -p no:cacheprovider -q "$@"
    ;;
  migrate|verify)
    [[ -f $2/world.sqlite && $2 = /* ]]
    args=()
    if [[ $1 = verify ]]; then args+=(--verify-only); fi
    init
    admin -v "$2:/snapshot:ro" api python -m ws.migrate /snapshot/world.sqlite "${args[@]}"
    ;;
  backup)
    # Pass a path to an independent high-entropy key, outside the state tree.
    key=${2:?key file}
    dest=${3:?new archive path}
    [[ -f $key && $(stat -c %a "$key") = 600 && $(stat -c %s "$key") -ge 32 && ! -e $dest ]]
    tmp=$(mktemp -d)
    trap 'rm -rf -- "$tmp"' EXIT
    dc exec -T db pg_dump -U postgres -Fc ws > "$tmp/db.dump"
    dc exec -T db pg_restore -l < "$tmp/db.dump" >/dev/null
    cp "$envfile" "$tmp/state.env"
    cp -a "$WS_STATE_DIR"/{private,data} "$tmp/"
    (cd "$tmp"; find . -type f ! -path ./SHA256SUMS -print0 | sort -z | xargs -0 sha256sum > SHA256SUMS)
    tar -C "$tmp" -czf - . | gpg --batch --pinentry-mode loopback --passphrase-file "$key" --symmetric --cipher-algo AES256 --compress-algo none -o "$dest"
    ;;
  *) echo 'build | init | test | up | stop | status | audit | migrate DIR | verify DIR | backup KEY DEST' >&2; exit 2 ;;
esac
