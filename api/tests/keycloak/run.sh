#!/bin/sh
# Starts the Keycloak for tests/test_keycloak_e2e.py on port 8080. Throwaway:
# in-memory database, test realm, no real secrets.
set -eu
here=$(cd "$(dirname "$0")" && pwd)
docker run -d --name "${KEYCLOAK_CONTAINER:-hr-api-test-keycloak}" \
  -p 127.0.0.1:8080:8080 --add-host api:host-gateway \
  -e KC_BOOTSTRAP_ADMIN_USERNAME=admin -e KC_BOOTSTRAP_ADMIN_PASSWORD=test-only \
  -e KC_HTTP_RELATIVE_PATH=/auth \
  -e KC_HOSTNAME=http://localhost:8080/auth -e KC_HOSTNAME_BACKCHANNEL_DYNAMIC=true \
  -v "$here/hr-realm.json:/opt/keycloak/data/import/hr-realm.json:ro" \
  quay.io/keycloak/keycloak:26.8.4@sha256:d6fa62cdbf02f731d58ecc23d26dc90d3696a7bd839d6452189ad19b454bb165 \
  start-dev --import-realm
curl --silent --show-error --fail --output /dev/null \
  --retry 60 --retry-delay 2 --retry-all-errors \
  http://localhost:8080/auth/realms/hr/.well-known/openid-configuration
