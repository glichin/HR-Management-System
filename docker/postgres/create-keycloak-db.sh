#!/bin/sh
# Creates the `keycloak` role and database next to the app's own, on new and
# existing volumes (service `keycloak-db-init`). Also refuses missing or short
# secrets here, before Keycloak starts with them.
set -eu

for name in KEYCLOAK_DB_PASS KEYCLOAK_SETUP_SECRET KEYCLOAK_CLIENT_SECRET; do
  value=$(printenv "$name" || true)
  if [ "${#value}" -lt 32 ]; then
    echo "$name must be set, with at least 32 characters: openssl rand -hex 32" >&2
    exit 1
  fi
done
if [ "$PGUSER" = keycloak ]; then
  echo "DB_USER must not be keycloak: that role is for Keycloak itself" >&2
  exit 1
fi

export WEB_DB_USER=keycloak WEB_DB_NAMES=keycloak WEB_DB_CREATEDB=0
export WEB_DB_PASS="$KEYCLOAK_DB_PASS"
exec sh "$(dirname "$0")/create-web-dbs.sh"
