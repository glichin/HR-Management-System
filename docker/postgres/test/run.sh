#!/usr/bin/env bash
# Runs the stack with both databases on a server of their own, then checks the
# other combinations, the SSL modes and the upgrade from v1.0.x:
#   bash docker/postgres/test/run.sh
# Uses its own Compose projects, images and passwords. It stops its containers at
# the end but deletes nothing, and prints the command for that. Needs openssl,
# Python, and no volumes of an earlier run.
set -euo pipefail
cd "$(dirname "$0")/../../.."
# Git Bash on Windows must not rewrite paths that are meant for containers.
export MSYS_NO_PATHCONV=1

project=${COMPOSE_PROJECT_NAME:-hr-own-pg}
export WEB_PORT=${WEB_PORT:-3301} KEYCLOAK_PORT=${KEYCLOAK_PORT:-8380} POSTGRES_PORT=${POSTGRES_PORT:-5742}
export BETTER_AUTH_URL=http://localhost:$WEB_PORT
unset COMPOSE_FILE COMPOSE_PROFILES KEYCLOAK_PUBLIC_URL API_INTERNAL_URL ${!APP_DB_@} ${!KEYCLOAK_DB_@}

step() { printf '\n=== %s\n' "$1"; }
pass() { echo "PASS  $1"; }
fail() { echo "FAIL  $1"; exit 1; }
work=$(mktemp -d)
if command -v cygpath >/dev/null; then work=$(cygpath -m "$work"); fi
export TEST_TLS=$work/tls
mkdir "$TEST_TLS"

# Every run reads a real .env file, because its quoting is part of the test.
env_file=$work/default.env
compose() {
  docker compose --env-file "$env_file" -p "$project" -f docker-compose.yml -f docker/postgres/test/compose.yml "$@"
}
outside() { compose exec -T outside psql -U postgres -XtAc "$2" -d "$1"; }
built_in() { compose exec -T db psql -U "$1" -XtAc "$3" -d "$2"; }

cleanup() {
  status=$?
  if [ "$status" != 0 ]; then compose --profile "*" logs --tail 60 || true; fi
  compose --profile "*" stop --timeout 5 >/dev/null 2>&1 || true
  echo "To delete containers and volumes: docker compose -p PROJECT down -v (${project%-upgrade}, ${project%-upgrade}-upgrade)"
  exit "$status"
}
trap cleanup EXIT

# .env.example, filled in. Arguments replace or add lines.
write_env() { # FILE LINE...
  local file=$1 line name
  shift
  tr -d '\r' <.env.example >"$file.part"
  for line in "$@"; do
    name=${line%%=*}
    grep -q "^$name=" "$file.part" || fail "$name is not in .env.example"
    LINE=$line awk -v name="$name" 'index($0, name "=") == 1 { print ENVIRON["LINE"]; next } { print }' "$file.part" >"$file"
    cp "$file" "$file.part"
  done
  cat >>"$file" <<'SQL'
OUTSIDE_PASSWORD=outside-admin
OUTSIDE_APP_PASSWORD='p@s:/?#[]%41&=+ "\${x}$$y'
OUTSIDE_KEYCLOAK_PASSWORD='k@s:/?#[]%41&=+ "\${x}$$y'
SQL
}
secrets=(
  KEYCLOAK_SETUP_SECRET=test-only-keycloak-setup-secret-000
  KEYCLOAK_CLIENT_SECRET=test-only-keycloak-client-secret-00
  "BETTER_AUTH_URL=$BETTER_AUTH_URL"
)
built_in_app=(POSTGRES_PASSWORD=admin-password APP_DB_PASSWORD=app-password)
built_in_keycloak=(POSTGRES_PASSWORD=admin-password KEYCLOAK_DB_PASSWORD=keycloak-password)
outside_app=(APP_DB_HOST=outside.test APP_DB_NAME=app-db APP_DB_USER=app@corp APP_DB_SSLMODE=require
  "APP_DB_PASSWORD='p@s:/?#[]%41&=+ \"\\\${x}\$\$y'")
outside_keycloak=(KEYCLOAK_DB_HOST=outside.test KEYCLOAK_DB_NAME=keycloak-db KEYCLOAK_DB_USER=keycloak_user KEYCLOAK_DB_SSLMODE=require
  "KEYCLOAK_DB_PASSWORD='k@s:/?#[]%41&=+ \"\\\${x}\$\$y'")

write_env "$work/default.env" "${secrets[@]}" "${built_in_app[@]}" "${built_in_keycloak[@]}"
write_env "$work/both.env" "${secrets[@]}" "${outside_app[@]}" "${outside_keycloak[@]}"
write_env "$work/app-outside.env" "${secrets[@]}" "${outside_app[@]}" "${built_in_keycloak[@]}"
write_env "$work/keycloak-outside.env" "${secrets[@]}" "${built_in_app[@]}" "${outside_keycloak[@]}"

step "What starts"
starts() { # ENV EXPECTED
  env_file=$work/$1.env
  local services
  services=$(compose config --services | sed -n -E '/^(db|db-init|keycloak-db-init)$/p' | sort | xargs)
  [ "$services" = "$2" ] || fail "$1: $services"
  pass "$1: ${services:-no built-in database}"
}
starts default "db db-init keycloak-db-init"
starts both ""
starts app-outside "db keycloak-db-init"
starts keycloak-outside "db db-init"

step "A server with TLS"
openssl req -x509 -newkey rsa:2048 -nodes -days 2 -subj /CN=test-ca \
  -keyout "$TEST_TLS/ca.key" -out "$TEST_TLS/own-ca.pem" 2>/dev/null
openssl req -newkey rsa:2048 -nodes -subj /CN=outside.test \
  -keyout "$TEST_TLS/server.key" -out "$TEST_TLS/server.csr" 2>/dev/null
printf 'subjectAltName=DNS:outside.test\n' >"$TEST_TLS/san"
openssl x509 -req -in "$TEST_TLS/server.csr" -CA "$TEST_TLS/own-ca.pem" -CAkey "$TEST_TLS/ca.key" \
  -CAcreateserial -days 2 -extfile "$TEST_TLS/san" -out "$TEST_TLS/server.pem" 2>/dev/null
# Hosting companies hand out files with several CAs. Ours is the second one.
openssl req -x509 -newkey rsa:2048 -nodes -days 2 -subj /CN=another-ca \
  -keyout "$TEST_TLS/another.key" -out "$TEST_TLS/another.pem" 2>/dev/null
cat "$TEST_TLS/another.pem" "$TEST_TLS/own-ca.pem" >"$TEST_TLS/ca.pem"
chmod 755 "$work" "$TEST_TLS"
chmod 644 "$TEST_TLS"/*
env_file=$work/both.env
compose up -d --quiet-pull --wait outside

step "Both databases outside, sslmode require"
compose build --quiet
compose run --rm -T web-migrate
# A login as v1.0.x left it. The password is "a first password".
outside app-db "
  WITH e AS (INSERT INTO employees (first_name, last_name, updated_at) VALUES ('Vera', 'Old', now()) RETURNING id),
  u AS (INSERT INTO users (id, name, email, email_is_placeholder, username, display_username, role, employee_id, updated_at)
    SELECT 'vera', 'Vera Old', 'vera@users.invalid', true, 'vera', 'vera', 'EMPLOYEE', id, now() FROM e RETURNING id)
  INSERT INTO accounts (id, account_id, provider_id, user_id, password, updated_at)
    SELECT 'vera', id, 'credential', id,
      '\$argon2id\$v=19\$m=19456,t=2,p=1\$Fyn3DGO+zIFfz6XrszZOZA\$GTSMaOQW40lzre5D6zDSrrND0YOhWhvzOCvwUdPc/9s', now() FROM u" >/dev/null
compose up -d --wait web
running=$(compose ps -a --services | sort | xargs)
case " $running " in *" db "* | *"db-init"*) fail "the built-in database was used: $running" ;; esac
pass "the built-in database is not there"
compose logs import-users | grep -q "1 created" || fail "the import did not run"
pass "the login of v1.0.x is imported"
rights=$(outside postgres "SELECT bool_or(rolsuper OR rolcreatedb OR rolcreaterole) FROM pg_roles WHERE rolname IN ('app@corp', 'keycloak_user')")
[ "$rights" = f ] || fail "the roles have more rights than documented"
pass "no superuser is needed"
printf 'A-good-pass1' | compose exec -T api python -m hr_api.create_admin --username boss --password-stdin
python=python3
"$python" -c "" 2>/dev/null || python=python
sign_in() { "$python" -I docker/postgres/test/sign_in.py "$BETTER_AUTH_URL" "$@"; }
sign_in vera "a first password"
sign_in boss A-good-pass1

step "The same with verify-full"
write_env "$work/verify.env" "${secrets[@]}" "${outside_app[@]}" "${outside_keycloak[@]}" \
  APP_DB_SSLMODE=verify-full "APP_DB_SSL_CA=$TEST_TLS/ca.pem" \
  KEYCLOAK_DB_SSLMODE=verify-full "KEYCLOAK_DB_SSL_CA=$TEST_TLS/ca.pem"
env_file=$work/verify.env
compose up -d --wait web
sign_in boss A-good-pass1

step "Settings that cannot work are refused before anything starts"
compose stop --timeout 5 web api keycloak
refuses() { # MESSAGE LINE...
  local message=$1 output
  shift
  write_env "$work/wrong.env" "${secrets[@]}" "${outside_app[@]}" "${outside_keycloak[@]}" "$@"
  env_file=$work/wrong.env
  if output=$(compose up --no-build --no-log-prefix db-check --exit-code-from db-check 2>&1); then fail "accepted: $*"; fi
  case $output in *"$message"*) pass "$message" ;; *) fail "unclear message for $*: $output" ;; esac
}
refuses "APP_DB_HOST=localhost is the container itself" APP_DB_HOST=localhost
refuses 'APP_DB_SSLMODE must be disable, prefer, require or verify-full, not "verify_full"' APP_DB_SSLMODE=verify_full
refuses "APP_DB_SSL_CA is only used with APP_DB_SSLMODE=verify-full" "APP_DB_SSL_CA=$TEST_TLS/ca.pem"
refuses "KEYCLOAK_DB_SSLMODE=require is for databases outside this stack" KEYCLOAK_DB_HOST=postgres KEYCLOAK_DB_NAME=keycloak
refuses "POSTGRES_PASSWORD must be set for the built-in database" APP_DB_HOST=postgres APP_DB_SSLMODE=prefer
refuses "the built-in database is not switched on" APP_DB_HOST=postgres COMPOSE_PROFILES=
refuses "The app and Keycloak need two databases" KEYCLOAK_DB_NAME=app-db
refuses "KEYCLOAK_SETUP_SECRET must have at least 32 characters" KEYCLOAK_SETUP_SECRET=short
refuses "APP_DB: cannot use the database at outside.test:5432" APP_DB_PASSWORD=wrong
refuses "APP_DB: cannot use the database at nowhere.test:5432" APP_DB_HOST=nowhere.test
refuses "no encryption" APP_DB_SSLMODE=disable
refuses "certificate verify failed" KEYCLOAK_DB_SSLMODE=verify-full
outside app-db 'REVOKE CREATE ON SCHEMA public FROM "app@corp"' >/dev/null
refuses 'GRANT USAGE, CREATE ON SCHEMA public TO "app@corp"'
outside app-db 'GRANT CREATE ON SCHEMA public TO "app@corp"' >/dev/null

step "App built in, Keycloak outside"
env_file=$work/keycloak-outside.env
compose run --rm -T web-migrate
[ "$(built_in postgres postgres "SELECT string_agg(datname, ' ' ORDER BY datname) FROM pg_database WHERE NOT datistemplate")" = "app postgres" ] ||
  fail "unexpected databases"
pass "only the app's database is in the built-in container"

step "SSL modes mean the same in every driver"
# The built-in database gets the same password, so one run tests both servers.
write_env "$work/same.env" "${secrets[@]}" "${built_in_app[@]}" "${outside_keycloak[@]}" "${outside_app[@]:4}"
env_file=$work/same.env
compose run --rm -T db-init
env_file=$work/app-outside.env
here=$PWD
if command -v cygpath >/dev/null; then here=$(cygpath -m "$here"); fi
modes() { compose run --rm -T --no-deps -v "$here/docker/postgres/test:/test:ro" -v "$TEST_TLS:/tls:ro" "$@"; }
modes web-migrate node /test/modes.mjs
modes -e PYTHONPATH=/app import-users python /test/modes.py

step "Upgrade from v1.0.x"
compose --profile "*" stop --timeout 5 >/dev/null 2>&1
project=$project-upgrade
names_the_change() { # MESSAGE LINE...
  printf '%s\n' DB_USER=hruser DB_PASS=old-admin WEB_DB_PASS=old-app BETTER_AUTH_SECRET=x "${@:2}" >"$work/old.env"
  env_file=$work/old.env
  if message=$(compose config 2>&1 >/dev/null); then fail "a .env of v1.0.x is accepted"; fi
  case $message in *"$1"*) pass "a .env of v1.0.x is refused: $1" ;; *) fail "$message" ;; esac
}
# Some versions of Compose name only the first missing setting.
names_the_change "Upgrading from v1.0.x?"
names_the_change "WEB_DB_PASS is APP_DB_PASSWORD" KEYCLOAK_DB_PASSWORD=x "${secrets[@]}"

old_names=(POSTGRES_USER=hruser POSTGRES_PASSWORD=old-admin APP_DB_USER=hr_web_app APP_DB_NAME=hr_web APP_DB_PASSWORD=old-app)
write_env "$work/mapped.env" "${secrets[@]}" "${built_in_keycloak[@]}" "${old_names[@]}"
env_file=$work/mapped.env
# The roles and databases v1.0.x made, with its tables.
compose run --rm -T web-migrate >/dev/null
built_in hruser hr_web "INSERT INTO departments (name, updated_at) VALUES ('Kept', now())" >/dev/null
state() { built_in hruser postgres "SELECT string_agg(datname || ':' || datdba::regrole, ' ' ORDER BY datname) FROM pg_database"; }
before=$(state)
keeps() { # MESSAGE LINE...
  local message=$1 output
  shift
  write_env "$work/wrong.env" "${secrets[@]}" "${built_in_keycloak[@]}" "${old_names[@]}" "$@"
  env_file=$work/wrong.env
  if output=$(compose run --rm -T db-init 2>&1); then fail "accepted: $*"; fi
  case $output in *"$message"*) ;; *) fail "unclear message for $*: $output" ;; esac
  env_file=$work/mapped.env
  [ "$(state)" = "$before" ] || fail "changed the databases: $*"
  pass "$message"
}
keeps "Set APP_DB_NAME=hr_web and APP_DB_USER=hr_web_app" APP_DB_NAME=app APP_DB_USER=app
keeps "set APP_DB_USER=hr_web_app" APP_DB_USER=app
env_file=$work/wrong.env
if output=$(compose run --rm -T web-migrate 2>&1); then fail "the migrations ran after a failed db-init"; fi
case $output in *'"db-ready" didn'*) pass "a failed db-init stops the start" ;; *) fail "$output" ;; esac
keeps "called DB_USER (default hruser) and DB_PASS" POSTGRES_USER=postgres
env_file=$work/mapped.env
compose run --rm -T db-init
compose run --rm -T web-migrate >/dev/null
[ "$(built_in hruser hr_web "SELECT name FROM departments")" = Kept ] || fail "the data is gone"
pass "with the old values under the new names the data is there"
