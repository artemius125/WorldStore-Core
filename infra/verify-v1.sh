#!/usr/bin/env bash
set -euo pipefail
umask 077
archive=${1:?archive}
key=${2:?key file}
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
gpg --batch --pinentry-mode loopback --passphrase-file "$key" -o "$tmp/archive.tgz" -d "$archive"
tar -xzf "$tmp/archive.tgz" -C "$tmp"
(cd "$tmp"; sha256sum -c --quiet SHA256SUMS)
image=$(cat "$tmp/IMAGE")
if ! docker image inspect "$image" >/dev/null 2>&1; then
  docker load -i "$tmp/image.tar" >/dev/null
fi
docker run --rm --network none --read-only --cap-drop ALL --user "$(id -u):$(id -g)" \
  -v "$tmp/app:/app:ro" -v "$tmp/data:/data" -v "$tmp/private:/private:ro" \
  -w /app "$image" node cli.js check /data/world.sqlite
