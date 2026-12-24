#!/bin/sh
# Proof 1, including a hash read from a database row written by v1.0.1.
set -eu
cd "$(dirname "$0")"
pw='Zürich-Ω-admin 2026'
docker compose run --rm -T -e CREATE_ADMIN_USERNAME=synthetic.admin -e CREATE_ADMIN_PASSWORD="$pw" \
  web-migrate node create-admin.mjs --first-name Synthetic --last-name Admin
hash=$(docker compose exec -T db psql -U hruser -d hr_web -tAc \
  "select a.password from accounts a join users u on u.id = a.user_id where u.username = 'synthetic.admin'")
docker compose --profile client exec -T -e DB_HASH="$hash" -e DB_PASSWORD="$pw" client-a npx tsx proofs/proof1.ts
