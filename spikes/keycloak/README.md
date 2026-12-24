# Keycloak proofs (ADR-0013, phase 0)

Throwaway test stack for the six proofs in ADR-0013 section 7. Results:
[`docs/platform/keycloak-proofs.md`](../../docs/platform/keycloak-proofs.md).
Not for production. All users and passwords are synthetic.

Needs Docker with Compose, a POSIX shell (Git Bash works) and the `v1.0.1`
tag. Everything runs in the Compose project `hr-kc-proof`, on the subnet
`10.231.77.0/24`. No ports are published except 18000 and 18080 on
`127.0.0.1` in the localhost part of proof 4.

| Path | What |
|---|---|
| `prepare.sh` | Exports the v1.0.1 source to `.work/`, writes `.env` with random secrets |
| `compose.yml` | v1.0.1 `web`, Postgres, Keycloak, Caddy, a FastAPI stand-in for the API, test clients |
| `proofs/setup.ts` | Realm, user profile and clients through the admin API |
| `proofs/lib.ts` | Hash converter, sign-in through Chromium and through plain HTTP |

## Setup

```bash
cd spikes/keycloak
sh prepare.sh
export RATE_EVENTS=1000000   # the per-IP limit is only wanted in proof 5
docker compose --profile client --profile rewrite build
docker compose --profile client up -d --wait db web keycloak api caddy client-a client-b
run="docker compose --profile client exec -T"
$run client-a npx tsx proofs/setup.ts
```

Every script prints one PASS or FAIL line per check and exits non-zero on a
failure.

## Proofs

```bash
# 1. Password hashes from v1.0.1
sh proof1.sh

# 3. Username only, forced password change
$run client-a npx tsx proofs/proof3.ts

# 4. Behind Caddy, from two client addresses
$run -e EXPECT_IP=10.231.77.101 client-a npx tsx proofs/proof4.ts caddy
$run -e EXPECT_IP=10.231.77.102 client-b npx tsx proofs/proof4.ts caddy
#    On localhost, without Caddy
docker compose -f compose.yml -f compose.localhost.yml up -d --wait keycloak api
$run -e PUBLIC_URL=http://localhost:18000 client-a npx tsx proofs/proof4.ts localhost
docker compose up -d --wait keycloak api   # back to Caddy

# 5. Lockout per user, then the per-IP limit (20 per minute)
$run client-a npx tsx proofs/proof5.ts lockout
unset RATE_EVENTS && docker compose up -d --wait caddy
$run client-a npx tsx proofs/proof5.ts exhaust && $run client-b npx tsx proofs/proof5.ts other

# 6. Slow requests through a proxy.ts rewrite (about 2.5 minutes)
docker compose --profile rewrite up -d --wait next-rewrite next-rewrite-default
$run client-a npx tsx proofs/proof6.ts

# 2. Memory and startup (about 8 minutes). DELETES and recreates this project's volumes.
sh proof2.sh
```

`CPUSET= sh proof2.sh` measures with all cores instead of two.

## Clean up

```bash
docker compose --profile client --profile rewrite down -v
```
