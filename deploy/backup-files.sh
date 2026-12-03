#!/usr/bin/env bash
# Daily backup of the shared files of events for deploy/compose.yaml: one incremental mirror in
# <backup directory>/files, whose deleted files are kept KEEP_DAYS days. It runs a one-off api
# container as the calling user. Run from cron after the database dump, e.g.
# `45 3 * * * /path/to/deploy/backup-files.sh /path/to/backups`.
# `--force-empty` accepts a bucket without any shared file while the mirror holds some.
set -euo pipefail
cd "$(dirname "$0")"
dest="${1:?usage: backup-files.sh <backup directory> [--force-empty]}"
keep_days="${KEEP_DAYS:-14}"
umask 077
mkdir -p "$dest/files"
mirror="$(cd "$dest/files" && pwd)"
docker compose run --rm --no-deps -T --user "$(id -u):$(id -g)" \
  -v "$mirror:/mirror" -e "KEEP_DAYS=$keep_days" \
  api python -m app.storage.mirror /mirror "${@:2}" </dev/null
