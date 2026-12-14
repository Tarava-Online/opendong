#!/usr/bin/env bash
# Daily backup of the object store (receipt and avatar images) for deploy/compose.yaml: an
# uncompressed tar of every object, kept KEEP_DAYS days. The api container must be running.
# Run from cron, e.g. `30 3 * * * /path/to/deploy/backup-objects.sh /path/to/backups`.
set -euo pipefail
cd "$(dirname "$0")"
. ./backup-lib.sh
dest="${1:?usage: backup-objects.sh <backup directory>}"
keep_days="${KEEP_DAYS:-14}"
umask 077
mkdir -p "$dest"
check_plain "$dest"
file="$dest/opendong-objects-$(date -u +%Y%m%dT%H%M%SZ).tar$suffix"
trap 'rm -f "$file.part"' EXIT
docker compose exec -T api python -m app.storage.backup </dev/null | seal > "$file.part"
# Even an empty bucket gives a tar with an end marker, so an empty file is a failure.
[ -s "$file.part" ] || { echo "backup-objects.sh: no output" >&2; exit 1; }
# An encrypted tar cannot be listed here; a failed run has already stopped the script.
[ -n "$suffix" ] || tar -tf "$file.part" >/dev/null
mv "$file.part" "$file"
# Reached only after a successful run (set -e).
find "$dest" -maxdepth 1 \( -name 'opendong-objects-*.tar' -o -name 'opendong-objects-*.tar.age' \) \
  -type f -mtime +"$keep_days" -delete
