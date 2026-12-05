#!/usr/bin/env bash
# Store one secret in deploy/secrets/<name> from hidden input: nothing is echoed, logged or
# kept in the shell history. Usage: deploy/set-secret.sh smtp_password
set -euo pipefail
cd "$(dirname "$0")"
name="${1:-}"
case "$name" in
  smtp_password | s3_access_key | s3_secret_key | bazaar_api_token) ;;
  *) echo "usage: $0 smtp_password|s3_access_key|s3_secret_key|bazaar_api_token" >&2; exit 2 ;;
esac
umask 077
mkdir -p secrets
chmod 700 secrets
IFS= read -rs -p "Paste $name (input hidden), then Enter: " value
echo
[ -n "$value" ] || { echo "empty: nothing saved" >&2; exit 1; }
tmp="$(mktemp "secrets/.$name.XXXXXX")"
printf '%s' "$value" > "$tmp"
unset value
chmod 644 "$tmp"
mv -f "$tmp" "secrets/$name"
echo "saved secrets/$name ($(wc -c < "secrets/$name") bytes)"
