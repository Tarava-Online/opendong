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

# Before anything is created: a server that already has data must not get a media key by accident
# (its stored files are plain until ./encrypt-media.sh has run).
new_server=yes
[ ! -e secrets/jwt_private_key ] || new_server=no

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
# Before jwt_private_key, which marks a server that is already set up. An empty placeholder of
# set-secret.sh does not count as a key.
if [ "$new_server" = yes ]; then
  [ -s secrets/media_keys ] || rm -f secrets/media_keys
  put media_keys "$(hex)"
else
  put media_keys ""
fi
put jwt_private_key "$(openssl genpkey -algorithm ed25519)"

# Connection URLs for the services of compose.yaml, built from the passwords above.
put database_url "postgresql://opendong_app:$(cat secrets/db_app_password)@postgres:5432/opendong"
put migration_database_url \
  "postgresql://opendong_owner:$(cat secrets/db_owner_password)@postgres:5432/opendong"
put redis_url "redis://:$(cat secrets/redis_password)@redis:6379/0"

echo "secrets ready in $(pwd)/secrets ($(ls secrets | wc -l) files)"
