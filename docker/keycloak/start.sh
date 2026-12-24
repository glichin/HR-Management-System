#!/bin/bash
# Turns the KEYCLOAK_DB_* settings into Keycloak's own, then runs kc.sh.
set -euo pipefail

# The modes mean the same in the JDBC driver as in libpq. Without a CA of its
# own, verify-full trusts the public ones, as web and api do.
query="sslmode=$KEYCLOAK_DB_SSLMODE"
case $KEYCLOAK_DB_SSLMODE in
  disable | prefer | require) ;;
  verify-full) query+="&sslrootcert=${KEYCLOAK_DB_SSL_CA:-/etc/pki/ca-trust/extracted/pem/tls-ca-bundle.pem}" ;;
  *) echo "KEYCLOAK_DB_SSLMODE must be disable, prefer, require or verify-full" >&2; exit 1 ;;
esac
export KC_DB_URL="jdbc:postgresql://$KEYCLOAK_DB_HOST:$KEYCLOAK_DB_PORT/$KEYCLOAK_DB_NAME?$query"
# Keycloak replaces ${...} and $$ in a value, unless a backslash is before the $.
export KC_DB_USERNAME="${KEYCLOAK_DB_USER//$/\\$}"
export KC_DB_PASSWORD="${KEYCLOAK_DB_PASSWORD//$/\\$}"
exec /opt/keycloak/bin/kc.sh "$@"
