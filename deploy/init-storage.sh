#!/usr/bin/env bash
# One-time Garage setup for deploy/compose.yaml: single-node layout, the private bucket and
# the API's key pair. The key pair goes straight into deploy/secrets/ and is not printed.
# Usage (garage running): deploy/init-storage.sh [capacity, default 20G]
set -euo pipefail
cd "$(dirname "$0")"
capacity="${1:-20G}"
bucket="opendong-media"
key_name="opendong-api"
g() { docker compose exec -T garage /garage "$@" </dev/null; }

if [ -s secrets/s3_access_key ] && [ -s secrets/s3_secret_key ]; then
  echo "secrets/s3_access_key and s3_secret_key exist: nothing to do"
  exit 0
fi

node="$(g status | awk '/^[0-9a-f]{16}/ {print $1; exit}')"
[ -n "$node" ] || { echo "no Garage node found (is the garage service up?)" >&2; exit 1; }
if g layout show | grep -q "No nodes currently have a role"; then
  g layout assign -z dc1 -c "$capacity" "$node" >/dev/null
  g layout apply --version 1 >/dev/null
fi
g bucket info "$bucket" >/dev/null 2>&1 || g bucket create "$bucket" >/dev/null

umask 077
out="$(g key create "$key_name")"
key_id="$(printf '%s\n' "$out" | awk -F': *' '/^Key ID/ {print $2; exit}')"
secret="$(printf '%s\n' "$out" | awk -F': *' '/^Secret key/ {print $2; exit}')"
unset out
[ -n "$key_id" ] && [ -n "$secret" ] || { echo "could not read the new key pair" >&2; exit 1; }
g bucket allow --read --write "$bucket" --key "$key_id" >/dev/null
printf '%s' "$key_id" > secrets/s3_access_key
printf '%s' "$secret" > secrets/s3_secret_key
unset secret
chmod 644 secrets/s3_access_key secrets/s3_secret_key
echo "bucket $bucket ready; key pair saved in secrets/ (not printed)"
