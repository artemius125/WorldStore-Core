#!/usr/bin/env bash
# Run as the v1 deployment owner. Use a protected external key file.
set -euo pipefail
umask 077
cd "${1:?absolute v1 project path}"
key=${2:?absolute file containing a random GPG passphrase}
out=${3:?absolute new encrypted archive path}
[[ $key = /* && $out = /* && ! -e $out && $(stat -c %a "$key") = 600 && $(stat -c %s "$key") -ge 32 ]]
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
snap=$(mktemp -d backups/snapshot.XXXXXXXX)
trap 'rm -rf -- "$tmp" "$snap"' EXIT
mkdir "$tmp/data" "$tmp/backups"
exec 9<private/accounts.lock
flock -s 9
docker compose exec -T api node cli.js backup /data/world.sqlite "/$snap/world.sqlite" </dev/null
mv "$snap"/world.sqlite* "$tmp/data/"
cp -a app private compose.yaml accounts.py deployed-version README.md API.md openapi.json "$tmp/"
if [[ -f .env ]]; then cp -a .env "$tmp/"; fi
# Do not create a misleading checkpoint with unfinished multipart uploads.
if [[ -d data/world.sqlite.uploads ]]; then
  [[ -z $(find data/world.sqlite.uploads -mindepth 1 -print -quit) ]] || { echo "Pending uploads" >&2; exit 1; }
  cp -a data/world.sqlite.uploads "$tmp/data/"
fi
diff -qr private "$tmp/private" >/dev/null
diff -qr app "$tmp/app" >/dev/null
flock -u 9
docker inspect -f '{{.Image}}' "$(docker compose ps -q api)" > "$tmp/IMAGE"
docker save "$(cat "$tmp/IMAGE")" > "$tmp/image.tar"
(cd "$tmp"; find . -type f ! -path ./SHA256SUMS -print0 | sort -z | xargs -0 sha256sum > SHA256SUMS)
tar -C "$tmp" -czf - . | gpg --batch --pinentry-mode loopback --passphrase-file "$key" --symmetric --cipher-algo AES256 --compress-algo none -o "$out"
