#!/bin/sh
# Exports the v1.0.1 source (hashing code, web image, db-init script) into
# .work/ and writes a .env with random throwaway secrets. Safe to re-run.
set -eu
cd "$(dirname "$0")"
root=$(git rev-parse --show-toplevel)
if [ ! -d .work/v1.0.1/web ]; then
  mkdir -p .work/v1.0.1
  git -C "$root" archive v1.0.1 web docker | tar -x -C .work/v1.0.1
fi
if [ ! -f .env ]; then
  r() { openssl rand -hex 24; }
  cat > .env <<EOF
DB_PASS=$(r)
WEB_DB_PASS=$(r)
KC_DB_PASS=$(r)
KC_ADMIN_PASS=$(r)
API_CLIENT_SECRET=$(r)
SETUP_CLIENT_SECRET=$(r)
SESSION_SECRET=$(r)
BETTER_AUTH_SECRET=$(r)
EOF
fi
