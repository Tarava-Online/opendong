#!/bin/sh
# First start of an empty database volume only: the two roles of server/README.md
# ("Database roles"). The passwords come from the compose secrets and reach psql on stdin,
# never on a command line. deploy/make-secrets.sh generates them as hex, so no quoting is
# needed.
set -eu
owner_pw="$(cat /run/secrets/db_owner_password)"
app_pw="$(cat /run/secrets/db_app_password)"
case "$owner_pw$app_pw" in
  *[!0-9a-f]*) echo "10-roles.sh: role passwords must be lowercase hex" >&2; exit 1 ;;
esac
psql -v ON_ERROR_STOP=1 --username postgres --dbname opendong <<SQL
\set owner_pw '$owner_pw'
\set app_pw '$app_pw'
CREATE ROLE opendong_owner LOGIN PASSWORD :'owner_pw' NOSUPERUSER NOBYPASSRLS;
CREATE ROLE opendong_app LOGIN PASSWORD :'app_pw' NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE;
GRANT USAGE, CREATE ON SCHEMA public TO opendong_owner;
GRANT USAGE ON SCHEMA public TO opendong_app;
SQL
