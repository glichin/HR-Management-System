#!/bin/sh
# Service `db-check`, which runs before everything else: refuses database
# settings that cannot work, and signs in to databases outside this stack once.
# It only reads. With the argument "built-in" it is service `db-ready`, which signs
# in to the built-in database after the db-init jobs.
set -eu

failed=
problem() { echo "- $*" >&2; failed=1; }
value() { printenv "$1" || true; }
stop_if_failed() {
  if [ -n "$failed" ]; then
    echo "Nothing was started or changed. Correct .env and start again (docs/platform/deployment.md)." >&2
    exit 1
  fi
}

check() { # PREFIX PROFILE
  host=$(value "$1_HOST") port=$(value "$1_PORT") name=$(value "$1_NAME") user=$(value "$1_USER")
  mode=$(value "$1_SSLMODE") ca=$(value "$1_SSL_CA")

  case $host in
    postgres) ;;
    localhost | 127.*) problem "$1_HOST=$host is the container itself. Use an address that containers can reach, or \"postgres\" for the built-in database." ;;
    db) problem "$1_HOST: the built-in database is called \"postgres\"." ;;
    '' | *[!A-Za-z0-9._-]*) problem "$1_HOST must be a host name or an IPv4 address." ;;
  esac
  case $port in
    '' | *[!0-9]* | ??????*) problem "$1_PORT must be a port number." ;;
  esac
  case $name in
    '' | *[!A-Za-z0-9_.-]*) problem "$1_NAME may only have letters, digits, dots, hyphens and underscores." ;;
  esac
  [ -n "$user" ] || problem "$1_USER must be set."
  [ -n "$(value "$1_PASSWORD")" ] || problem "$1_PASSWORD must be set."
  case $mode in
    disable | prefer | require | verify-full) ;;
    *) problem "$1_SSLMODE must be disable, prefer, require or verify-full, not \"$mode\"." ;;
  esac
  if [ -n "$ca" ]; then
    if [ "$mode" != verify-full ]; then
      problem "$1_SSL_CA is only used with $1_SSLMODE=verify-full. The other modes do not check certificates."
    elif ! grep -q 'BEGIN CERTIFICATE' "$ca"; then
      problem "$1_SSL_CA must be a certificate file in PEM format that every user can read (chmod 644)."
    fi
  fi

  if [ "$host" = postgres ]; then
    built_in=1
    [ "$port" = 5432 ] || problem "$1_PORT must be 5432 for the built-in database. POSTGRES_PORT is the port on your own machine."
    case $name$user in
      *[!A-Za-z0-9_]*) problem "$1_NAME and $1_USER may only have letters, digits and underscores for the built-in database." ;;
    esac
    [ "$user" != "$POSTGRES_USER" ] || problem "$1_USER must not be the administrator (POSTGRES_USER=$POSTGRES_USER)."
    case $mode in
      require | verify-full) problem "$1_SSLMODE=$mode is for databases outside this stack. The built-in one has no TLS: its connections stay inside Docker. Use prefer." ;;
    esac
    case ",$COMPOSE_PROFILES," in
      *",$2,"* | *",*,"*) ;;
      *) problem "$1_HOST=postgres, but the built-in database is not switched on. Add the COMPOSE_PROFILES line of .env.example to .env, below the database settings." ;;
    esac
  fi
}

connect() { # PREFIX
  host=$(value "$1_HOST")
  if [ "$host" = postgres ] && [ "$where" = outside ]; then return; fi
  if [ "$host" != postgres ] && [ "$where" = built-in ]; then return; fi
  ca=$(value "$1_SSL_CA")
  export PGHOST="$host" PGCONNECT_TIMEOUT=10 PGSSLROOTCERT=
  PGPORT=$(value "$1_PORT") PGDATABASE=$(value "$1_NAME") PGUSER=$(value "$1_USER")
  PGPASSWORD=$(value "$1_PASSWORD") PGSSLMODE=$(value "$1_SSLMODE")
  export PGPORT PGDATABASE PGUSER PGPASSWORD PGSSLMODE
  if [ "$PGSSLMODE" = verify-full ]; then PGSSLROOTCERT=${ca:-system}; fi

  if ! answer=$(psql -XtA -F ' ' -v ON_ERROR_STOP=1 -c "
      SELECT current_setting('server_version_num')::int / 10000, pg_is_in_recovery(),
             has_schema_privilege('public', 'USAGE') AND has_schema_privilege('public', 'CREATE')" 2>&1); then
    problem "$1: cannot use the database at $PGHOST:$PGPORT. $answer"
    return
  fi
  # shellcheck disable=SC2086 # three words
  set -- "$1" $answer
  [ "$2" -ge 14 ] || problem "$1: PostgreSQL 14 or newer is needed, this server has version $2."
  [ "$3" = f ] || problem "$1: this server is a read-only replica."
  [ "$4" = t ] || problem "$1: $PGUSER may not create tables. As the owner of the database: GRANT USAGE, CREATE ON SCHEMA public TO \"$PGUSER\";"
  if [ -z "$failed" ]; then echo "$1: signed in at $PGHOST:$PGPORT, PostgreSQL $2, sslmode $PGSSLMODE"; fi
}

where=${1:-outside}
if [ "$where" = built-in ]; then
  connect APP_DB
  connect KEYCLOAK_DB
  if [ -n "$failed" ]; then
    echo "The built-in database is not set up for these settings. The reason is in: docker compose logs db-init keycloak-db-init" >&2
    exit 1
  fi
  exit 0
fi

built_in=
check APP_DB app-db-postgres
check KEYCLOAK_DB keycloak-db-postgres

if [ -n "$built_in" ] && [ -z "$POSTGRES_PASSWORD" ]; then
  problem "POSTGRES_PASSWORD must be set for the built-in database."
fi
if [ "$APP_DB_HOST:$APP_DB_PORT" = "$KEYCLOAK_DB_HOST:$KEYCLOAK_DB_PORT" ]; then
  [ "$APP_DB_NAME" != "$KEYCLOAK_DB_NAME" ] || problem "The app and Keycloak need two databases: APP_DB_NAME and KEYCLOAK_DB_NAME are the same."
  if [ "$APP_DB_HOST" = postgres ] && [ "$APP_DB_USER" = "$KEYCLOAK_DB_USER" ]; then
    problem "APP_DB_USER and KEYCLOAK_DB_USER must differ for the built-in database."
  fi
fi
for name in KEYCLOAK_SETUP_SECRET KEYCLOAK_CLIENT_SECRET; do
  secret=$(value "$name")
  [ "${#secret}" -ge 32 ] || problem "$name must have at least 32 characters: openssl rand -hex 32"
done
stop_if_failed

connect APP_DB
connect KEYCLOAK_DB
stop_if_failed
echo "The database settings are fine"
