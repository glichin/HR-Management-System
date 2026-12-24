#!/bin/sh
# Prepares the server as docs/platform/deployment.md describes: Keycloak's role
# owns its database, the app's role has only the rights it needs.
set -eu
psql -v ON_ERROR_STOP=1 -v app="$APP_PASSWORD" -v keycloak="$KEYCLOAK_PASSWORD" <<'SQL'
CREATE ROLE keycloak_user LOGIN PASSWORD :'keycloak';
CREATE DATABASE "keycloak-db" OWNER keycloak_user;
REVOKE ALL ON DATABASE "keycloak-db" FROM PUBLIC;
CREATE ROLE "app@corp" LOGIN PASSWORD :'app';
CREATE DATABASE "app-db";
REVOKE ALL ON DATABASE "app-db" FROM PUBLIC;
GRANT CONNECT ON DATABASE "app-db" TO "app@corp";
\c "app-db"
GRANT USAGE, CREATE ON SCHEMA public TO "app@corp";
SQL
