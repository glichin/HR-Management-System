#!/usr/bin/env bash
# Starts the production stack with Keycloak and checks its security settings.
#   bash docker/keycloak/test/run.sh
# Uses its own Compose project and random secrets, publishes no ports and
# removes its containers and volumes at the end. KEEP=1 leaves them running.
set -euo pipefail
cd "$(dirname "$0")/../../.."

project=${COMPOSE_PROJECT_NAME:-hr-kc-infra}
secret() { od -An -N32 -tx1 /dev/urandom | tr -d ' \n'; }
export APP_DOMAIN=hr.internal DB_USER=hruser WEB_DB_USER=hr_web_app WEB_DB_NAME=hr_web
DB_PASS=$(secret) WEB_DB_PASS=$(secret) KEYCLOAK_DB_PASS=$(secret)
KEYCLOAK_SETUP_SECRET=$(secret) KEYCLOAK_CLIENT_SECRET=$(secret)
export DB_PASS WEB_DB_PASS KEYCLOAK_DB_PASS KEYCLOAK_SETUP_SECRET KEYCLOAK_CLIENT_SECRET
unset KEYCLOAK_RATE_LIMIT KEYCLOAK_RATE_WINDOW KEYCLOAK_PUBLIC_URL API_INTERNAL_URL COMPOSE_PROFILES COMPOSE_FILE

# --env-file: never read the .env of a real installation.
empty=docker/keycloak/test/empty.env
base=(docker compose --env-file "$empty" -p "$project" -f docker-compose.yml)
today=("${base[@]}" -f docker/keycloak/test/subnet.yml)
prod=("${base[@]}" -f compose.prod.yml -f compose.prod.keycloak.yml -f docker/keycloak/test/compose.yml)
client() { local name=$1; shift; "${prod[@]}" --profile test run --rm -T "$name" "$@"; }
sql() { "${prod[@]}" exec -T -e PGPASSWORD="$2" db psql -h 127.0.0.1 -U "$1" -d "$3" -XtAc "$4"; }
step() { printf '\n=== %s\n' "$1"; }
fail() { echo "FAIL  $1"; exit 1; }

cleanup() {
  status=$?
  if [ "$status" != 0 ]; then "${prod[@]}" logs --tail 60 keycloak keycloak-setup keycloak-db-init caddy || true; fi
  if [ -z "${KEEP:-}" ]; then "${prod[@]}" --profile test down -v --timeout 5 >/dev/null 2>&1 || true; fi
  exit "$status"
}
trap cleanup EXIT

step "Off by default"
for files in "" "-f compose.prod.yml"; do
  # shellcheck disable=SC2086
  if "${base[@]}" $files config | grep -i keycloak; then fail "Keycloak is in the default configuration"; fi
done
echo "PASS  no trace of Keycloak without the profile"

step "An existing installation without Keycloak"
"${today[@]}" up -d --quiet-pull --wait db
"${today[@]}" run --rm -T db-init
sql "$WEB_DB_USER" "$WEB_DB_PASS" hr_web "create table kept as select 42 as value"

step "Secrets are checked before Keycloak starts"
if KEYCLOAK_CLIENT_SECRET=short "${prod[@]}" run --rm -T keycloak-db-init; then fail "a short secret was accepted"; fi
echo "PASS  a short secret stops the start"

step "Add Keycloak to it"
"${prod[@]}" up -d --build --quiet-pull --wait keycloak
[ "$(sql "$WEB_DB_USER" "$WEB_DB_PASS" hr_web "select value from kept")" = 42 ] || fail "app data changed"
if sql keycloak "$KEYCLOAK_DB_PASS" hr_web "select 1" 2>/dev/null; then fail "keycloak can open hr_web"; fi
if sql "$WEB_DB_USER" "$WEB_DB_PASS" keycloak "select 1" 2>/dev/null; then fail "the app can open keycloak"; fi
[ "$(sql keycloak "$KEYCLOAK_DB_PASS" keycloak "select rolsuper or rolcreaterole or rolcreatedb from pg_roles where rolname = current_user")" = f ] || fail "keycloak role has too many rights"
echo "PASS  separate database and role on the existing volume"
[ -z "$("${prod[@]}" ps --format '{{range .Publishers}}{{if .PublishedPort}}{{.PublishedPort}} {{end}}{{end}}' keycloak | tr -d ' ')" ] || fail "Keycloak publishes a port"
echo "PASS  Keycloak publishes no port, 7800 included"

step "Setup, cut off again and again"
client client-a interrupted

step "Setup twice"
"${prod[@]}" run --rm -T keycloak-setup
"${prod[@]}" run --rm -T keycloak-setup

step "Restart Keycloak"
"${prod[@]}" up -d --force-recreate --no-deps --wait keycloak
left=$(sql keycloak "$KEYCLOAK_DB_PASS" keycloak "select count(*) from user_entity u join realm r on r.id = u.realm_id where r.name = 'master' and u.username <> 'service-account-hr-setup'")
[ "$left" = 0 ] || fail "$left administrator(s) left in the master realm"
echo "PASS  hr-setup is the only account in the master realm, also after a restart"

step "Changed setup secret, recovered as documented"
KEYCLOAK_SETUP_SECRET=$(secret)
if "${prod[@]}" run --rm -T --no-deps keycloak-setup; then fail "the old secret still works"; fi
"${prod[@]}" stop --timeout 10 keycloak
"${prod[@]}" run --rm -T keycloak bootstrap-admin service --optimized \
  --client-id hr-bootstrap --client-secret:env KC_BOOTSTRAP_ADMIN_CLIENT_SECRET
"${prod[@]}" up -d --wait keycloak
"${prod[@]}" run --rm -T keycloak-setup

step "Settings"
client client-a settings

step "Settings loosened by hand are put right by the next run"
client client-a drift
"${prod[@]}" run --rm -T keycloak-setup
client client-a settings

step "Through Caddy"
"${prod[@]}" up -d --build --quiet-pull --no-deps web caddy
for _ in $(seq 30); do
  if page=$("${prod[@]}" exec -T caddy wget -qO- --no-check-certificate "https://$APP_DOMAIN/" 2>/dev/null); then break; fi
  sleep 1
done
[ "${page:-}" = '"stub"' ] || fail "Caddy does not serve the app"
client client-a public
client client-a limit
client client-b unlimited

step "The app stays up without Keycloak"
"${prod[@]}" stop --timeout 5 keycloak
"${prod[@]}" exec -T caddy wget -qO- --no-check-certificate "https://$APP_DOMAIN/" | grep -q stub || fail "the app needs Keycloak"
echo "PASS  other pages are served"
