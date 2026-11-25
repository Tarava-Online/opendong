#!/usr/bin/env bash
# Generate the random secrets of deploy/compose.yaml into deploy/secrets/ (untracked).
# Existing files are kept, so running it again is safe. Nothing is printed.
# Not generated here: smtp_password (your mail provider), s3_access_key and s3_secret_key
# (created by Garage, see deploy/README.md). Store those with deploy/set-secret.sh.
set -euo pipefail
cd "$(dirname "$0")"
umask 077
mkdir -p secrets
chmod 700 secrets

hex() { openssl rand -hex 32; }

put() { # name value: write once, readable inside the containers (the directory is 0700)
  local file="secrets/$1"
  [ -e "$file" ] && return 0
  printf '%s' "$2" > "$file"
  chmod 644 "$file"
}

for name in postgres_password db_owner_password db_app_password redis_password \
  garage_rpc_secret garage_admin_token invite_code_key; do
  put "$name" "$(hex)"
done
put jwt_private_key "$(openssl genpkey -algorithm ed25519)"

# Connection URLs for the services of compose.yaml, built from the passwords above.
put database_url "postgresql://opendong_app:$(cat secrets/db_app_password)@postgres:5432/opendong"
put migration_database_url \
  "postgresql://opendong_owner:$(cat secrets/db_owner_password)@postgres:5432/opendong"
put redis_url "redis://:$(cat secrets/redis_password)@redis:6379/0"

echo "secrets ready in $(pwd)/secrets ($(ls secrets | wc -l) files)"
