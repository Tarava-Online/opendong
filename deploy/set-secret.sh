#!/usr/bin/env bash
# Store one secret in deploy/secrets/<name> from hidden input: nothing is echoed, logged or
# kept in the shell history. Usage: deploy/set-secret.sh smtp_password
#
# Every run (also `placeholders`, which does nothing else) first creates secrets/bazaar_api_token
# as an EMPTY file, mode 600, when it does not exist. compose.yaml lists that file as a secret,
# and Compose may refuse every service while a listed file is missing. An empty file means
# "billing not configured" to the server, so the placeholder changes nothing until you store a
# real token with `./set-secret.sh bazaar_api_token`. secrets/media_keys gets an empty placeholder in
# the same way; ./encrypt-media.sh fills it.
set -euo pipefail
cd "$(dirname "$0")"
name="${1:-}"
case "$name" in
  smtp_password | s3_access_key | s3_secret_key | bazaar_api_token | placeholders) ;;
  *) echo "usage: $0 smtp_password|s3_access_key|s3_secret_key|bazaar_api_token|placeholders" >&2; exit 2 ;;
esac
umask 077
mkdir -p secrets
chmod 700 secrets
if [ ! -e secrets/bazaar_api_token ]; then
  : > secrets/bazaar_api_token
  chmod 600 secrets/bazaar_api_token
  echo "created an empty placeholder secrets/bazaar_api_token (billing stays off)"
fi
if [ ! -e secrets/media_keys ]; then
  : > secrets/media_keys
  chmod 644 secrets/media_keys # read inside the container; the directory is 0700
  echo "created an empty placeholder secrets/media_keys (stored files stay unencrypted)"
fi
[ "$name" != placeholders ] || exit 0
IFS= read -rs -p "Paste $name (input hidden), then Enter: " value
echo
[ -n "$value" ] || { echo "empty: nothing saved" >&2; exit 1; }
tmp="$(mktemp "secrets/.$name.XXXXXX")"
printf '%s' "$value" > "$tmp"
unset value
chmod 644 "$tmp"
mv -f "$tmp" "secrets/$name"
echo "saved secrets/$name ($(wc -c < "secrets/$name") bytes)"
