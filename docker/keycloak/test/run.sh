#!/usr/bin/env bash
# Starts the production stack and checks the security settings of Keycloak.
#   bash docker/keycloak/test/run.sh
# Uses its own Compose project and random secrets, publishes no ports and
# removes its containers and volumes at the end. KEEP=1 leaves them running.
set -euo pipefail
cd "$(dirname "$0")/../../.."

project=${COMPOSE_PROJECT_NAME:-hr-kc-infra}
secret() { od -An -N32 -tx1 /dev/urandom | tr -d ' \n'; }
export APP_DOMAIN=hr.internal POSTGRES_USER=hruser APP_DB_USER=hr_web_app APP_DB_NAME=hr_web
export COMPOSE_PROFILES=app-db-postgres,keycloak-db-postgres
POSTGRES_PASSWORD=$(secret) APP_DB_PASSWORD=$(secret) KEYCLOAK_DB_PASSWORD=$(secret)
KEYCLOAK_SETUP_SECRET=$(secret) KEYCLOAK_CLIENT_SECRET=$(secret)
export POSTGRES_PASSWORD APP_DB_PASSWORD KEYCLOAK_DB_PASSWORD KEYCLOAK_SETUP_SECRET KEYCLOAK_CLIENT_SECRET
unset KEYCLOAK_RATE_LIMIT KEYCLOAK_RATE_WINDOW KEYCLOAK_PUBLIC_URL API_INTERNAL_URL COMPOSE_FILE

# --env-file: never read the .env of a real installation.
empty=docker/keycloak/test/empty.env
real=(docker compose --env-file "$empty" -p "$project" -f docker-compose.yml -f compose.prod.yml)
prod=("${real[@]}" -f docker/keycloak/test/compose.yml)
client() { local name=$1; shift; "${prod[@]}" --profile test run --rm -T "$name" "$@"; }
sql() { "${prod[@]}" exec -T -e PGPASSWORD="$2" db psql -h 127.0.0.1 -U "$1" -d "$3" -XtAc "$4"; }
step() { printf '\n=== %s\n' "$1"; }
fail() { echo "FAIL  $1"; exit 1; }

cleanup() {
  status=$?
  if [ "$status" != 0 ]; then "${prod[@]}" logs --tail 60 keycloak keycloak-setup keycloak-db-init caddy || true; fi
  if [ -z "${KEEP:-}" ]; then "${prod[@]}" --profile "*" down -v --timeout 5 >/dev/null 2>&1 || true; fi
  exit "$status"
}
trap cleanup EXIT

step "Published ports"
published=$("${real[@]}" config | sed -n 's/^ *published: "\(.*\)"/\1/p' | sort -u | xargs)
[ "$published" = "443 80" ] || fail "published ports: $published"
echo "PASS  only 80 and 443 are published"

step "A database from before Keycloak"
"${prod[@]}" up -d --quiet-pull --wait db
"${prod[@]}" run --rm -T db-init
sql "$APP_DB_USER" "$APP_DB_PASSWORD" hr_web "create table kept as select 42 as value"

step "Secrets are checked before Keycloak starts"
if KEYCLOAK_CLIENT_SECRET=short "${prod[@]}" run --rm -T db-check; then fail "a short secret was accepted"; fi
echo "PASS  a short secret stops the start"
for name in APP_DB_PASSWORD KEYCLOAK_DB_PASSWORD KEYCLOAK_SETUP_SECRET KEYCLOAK_CLIENT_SECRET; do
  if message=$(env -u "$name" "${prod[@]}" config 2>&1 >/dev/null); then fail "started without $name"; fi
  case $message in *"$name is missing a value: Set it in .env"*) ;; *) fail "unclear message: $message" ;; esac
done
echo "PASS  a missing secret is named"

step "Add Keycloak"
"${prod[@]}" up -d --build --quiet-pull --wait keycloak
[ "$(sql "$APP_DB_USER" "$APP_DB_PASSWORD" hr_web "select value from kept")" = 42 ] || fail "app data changed"
if sql keycloak "$KEYCLOAK_DB_PASSWORD" hr_web "select 1" 2>/dev/null; then fail "keycloak can open hr_web"; fi
if sql "$APP_DB_USER" "$APP_DB_PASSWORD" keycloak "select 1" 2>/dev/null; then fail "the app can open keycloak"; fi
[ "$(sql keycloak "$KEYCLOAK_DB_PASSWORD" keycloak "select rolsuper or rolcreaterole or rolcreatedb from pg_roles where rolname = current_user")" = f ] || fail "keycloak role has too many rights"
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
left=$(sql keycloak "$KEYCLOAK_DB_PASSWORD" keycloak "select count(*) from user_entity u join realm r on r.id = u.realm_id where r.name = 'master' and u.username <> 'service-account-hr-setup'")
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
