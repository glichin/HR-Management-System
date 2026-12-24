#!/bin/sh
# Creates Keycloak's role and database next to the app's own, on new and
# existing volumes (service `keycloak-db-init`).
set -eu

export WEB_DB_USER="$KEYCLOAK_DB_USER" WEB_DB_PASS="$KEYCLOAK_DB_PASSWORD"
export WEB_DB_NAMES="$KEYCLOAK_DB_NAME" WEB_DB_CREATEDB=0
export WEB_DB_MARKER=databasechangelog WEB_DB_SETTING=KEYCLOAK_DB
exec sh "$(dirname "$0")/create-web-dbs.sh"
