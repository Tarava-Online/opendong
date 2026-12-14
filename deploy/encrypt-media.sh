#!/usr/bin/env bash
# Switch the encryption of stored files on for a server that has files already (ADR-0015):
# creates the media key when there is none, stops the API, encrypts every object and starts the
# API again. Uploads and the app are down meanwhile, seconds for a small server. It can be
# repeated after a failure. Back up first (deploy/README.md, "Encryption of stored files").
set -euo pipefail
cd "$(dirname "$0")"
grep -Eq '^OPENDONG_PUBLIC_URL=https://[^[:space:]]+' .env || {
  echo "set OPENDONG_PUBLIC_URL in .env first: the public HTTPS address of the API" >&2
  exit 1
}
umask 077
if [ ! -s secrets/media_keys ]; then
  openssl rand -hex 32 > secrets/.media_keys.new
  chmod 644 secrets/.media_keys.new # read inside the container; the directory is 0700
  mv -f secrets/.media_keys.new secrets/media_keys
  echo "created secrets/media_keys: copy it to a safe place outside this server"
fi
docker compose stop api
if ! docker compose run --rm --no-deps -T api python -m app.storage.encrypt </dev/null; then
  echo "not finished; the API is stopped. Run this script again, or see README.md to go back" >&2
  exit 1
fi
docker compose up -d api
echo "If you keep a mirror (backup-files.sh), move it away now and run a new one: it cannot tell files"
echo "of an older key from new ones (README.md, \"Encryption of stored files\")."
echo "done. Without secrets/media_keys no stored file can ever be opened again: keep a copy."
