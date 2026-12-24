#!/bin/sh
# Starts the Keycloak for tests/test_keycloak_e2e.py: the image, database and
# setup job of docker-compose.yml, in a Compose project of its own. Throwaway
# secrets, never a real installation's .env.
#   KEYCLOAK_PORT (8080) and E2E_API_PORT (8000) change the ports.
set -eu
root=$(cd "$(dirname "$0")/../../.." && pwd)
cd "$root"
export KEYCLOAK_PORT="${KEYCLOAK_PORT:-8080}"
unset KEYCLOAK_PUBLIC_URL COMPOSE_FILE COMPOSE_PROFILES
export DB_USER=hruser DB_PASS=test-only WEB_DB_PASS=test-only
export KEYCLOAK_DB_PASS=test-only-database-password-0123456789
export KEYCLOAK_SETUP_SECRET=test-only-setup-secret-0123456789abc
export KEYCLOAK_CLIENT_SECRET=test-only-client-secret-0123456789
export BETTER_AUTH_URL="http://localhost:${E2E_API_PORT:-8000}"
export API_INTERNAL_URL="http://host.docker.internal:${E2E_API_PORT:-8000}"
compose() {
  docker compose --env-file docker/keycloak/test/empty.env \
    -p "${COMPOSE_PROJECT_NAME:-hr-api-test}" \
    -f docker-compose.yml -f api/tests/keycloak/compose.yml --profile keycloak "$@"
}
if [ $# -gt 0 ]; then
  compose "$@"
else
  compose up -d --build --quiet-pull --wait keycloak
  compose run --rm -T keycloak-setup
fi
