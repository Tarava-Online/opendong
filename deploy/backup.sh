#!/usr/bin/env bash
# Daily database backup for deploy/compose.yaml: a custom-format pg_dump, kept KEEP_DAYS days.
# Run from cron, e.g. `15 3 * * * /path/to/deploy/backup.sh /path/to/backups`.
set -euo pipefail
cd "$(dirname "$0")"
. ./backup-lib.sh
dest="${1:?usage: backup.sh <backup directory>}"
keep_days="${KEEP_DAYS:-14}"
umask 077
mkdir -p "$dest"
check_plain "$dest"
file="$dest/opendong-$(date -u +%Y%m%dT%H%M%SZ).dump$suffix"
trap 'rm -f "$file.part"' EXIT
docker compose exec -T postgres pg_dump -U postgres -d opendong -Fc </dev/null | seal > "$file.part"
mv "$file.part" "$file"
find "$dest" \( -name 'opendong-*.dump' -o -name 'opendong-*.dump.age' \) -type f -mtime +"$keep_days" -delete
