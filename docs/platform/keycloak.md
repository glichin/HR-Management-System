# Keycloak

Owner: Security / Platform. Decision: [ADR-0013](../architecture/adr/0013-python-backend.md).

**The app does not use Keycloak yet.** Sign-in still runs in `web`. This is the
infrastructure for the Python backend, off by default. An installation without
the `keycloak` profile starts the same containers with the same settings as before.

## Parts

| Part | What it does |
|---|---|
| `keycloak-db-init` | Creates the `keycloak` role and database on the existing Postgres server, also on existing volumes. Stops if a secret is missing or shorter than 32 characters. |
| `keycloak` | Keycloak 26.8 with our login theme, pre-built ([`docker/keycloak`](../../docker/keycloak/Dockerfile)). Limited to 2 GB of memory. |
| `keycloak-setup` | Applies [`docker/keycloak/setup`](../../docker/keycloak/setup/setup.py) through the admin API on every deploy, then exits. |
| `caddy` | With [`compose.prod.keycloak.yml`](../../compose.prod.keycloak.yml) only: built with a rate limit plugin, serves `/auth/realms/hr/*` and `/auth/resources/*`. |

## Run it in development

Put three different secrets in the root `.env`, next to `DB_PASS`. Make each
with `openssl rand -hex 32`:

```bash
KEYCLOAK_DB_PASS=...
KEYCLOAK_SETUP_SECRET=...
KEYCLOAK_CLIENT_SECRET=...
BETTER_AUTH_URL=http://localhost:3000          # where the app runs
API_INTERNAL_URL=http://host.docker.internal:8000   # if the API runs on the host
```

```bash
docker compose -p hr-keycloak --profile keycloak up -d --build keycloak-setup
```

This starts a separate Postgres, Keycloak on `http://localhost:8080/auth` and the
setup job. `KEYCLOAK_PORT` changes the port. On Linux, containers do not know
`host.docker.internal`, so sign-outs reported by Keycloak do not reach an API on
the host there.

There is no administrator to sign in as, and the admin console is not in the
image. Create users as the API does, with the `hr-api` service account.

## Settings for the API

| Variable | Development | Production |
|---|---|---|
| `KEYCLOAK_PUBLIC_URL` | `http://localhost:8080/auth` | `https://$APP_DOMAIN/auth` |
| `KEYCLOAK_INTERNAL_URL` | `http://localhost:8080/auth` | `http://keycloak:8080/auth` |
| `KEYCLOAK_CLIENT_ID` | `hr-api` | `hr-api` |
| `KEYCLOAK_CLIENT_SECRET` | from `.env` | from `.env` |

- Realm `hr`. The code flow requires PKCE with S256.
- Redirect address `<app>/api/auth/callback`, after sign-out `<app>/login`.
- Back-channel logout goes to `http://api:8000/api/auth/backchannel-logout`,
  with the session id.
- The service account of `hr-api` holds `manage-users` and `view-events` only.
- User events are kept for 30 days.

## With the production stack

```bash
docker compose -f docker-compose.yml -f compose.prod.yml -f compose.prod.keycloak.yml up -d --build
```

The third file turns the profile on, so `--profile` is not needed. The host needs
8 GB of memory.

- **Rate limit.** Caddy allows 50 POST requests to `/auth` per minute and client
  address (`KEYCLOAK_RATE_LIMIT`, `KEYCLOAK_RATE_WINDOW`), then answers 429. All
  attempts count, not only failures, and an office behind one public address
  shares the allowance. Set it above the sign-ins of the largest office in its
  busiest minute, and count a first sign-in twice because of the password change.
- **Client addresses.** Keycloak believes `X-Forwarded-For` only from Caddy, which
  has the fixed address `10.231.78.10` on a network of its own. If that range is
  taken, set `KEYCLOAK_PROXY_SUBNET` and `KEYCLOAK_PROXY_ADDRESS`. With your own
  proxy, set `KC_PROXY_TRUSTED_ADDRESSES` to the address Keycloak sees, and make
  the proxy overwrite the `X-Forwarded-*` headers.
- **IPv6.** Clients count per /64 network. Docker can hide IPv6 clients behind one
  address when its networks have no IPv6. They then share one allowance.
- **Clustering.** Keycloak keeps its default cache, which opens ports 7800 and
  57800 for other nodes. They are reachable on the Docker networks only. Never
  publish them.

## Setup job

The committed settings always win: changes made by hand to anything in
`docker/keycloak/setup` are undone on the next deploy. The job can be repeated,
and it continues after an interrupted run.

On an empty database it signs in with a temporary bootstrap client, creates the
realm and the `hr-setup` service account, and deletes the bootstrap client last.
`hr-setup` can administer realm `hr` only.

- `KEYCLOAK_CLIENT_SECRET` and `KEYCLOAK_DB_PASS`: change them in `.env` and deploy.
- **Lost or changed setup secret.** The job then fails with "Keycloak does not
  accept hr-setup". Put the new secret in `.env`, create the bootstrap client
  again and run the job, which removes it. Use the same `-f`, `-p` and `--profile`
  options as for the deploy:

  ```bash
  docker compose ... stop keycloak
  docker compose ... run --rm keycloak bootstrap-admin service --optimized \
    --client-id hr-bootstrap --client-secret:env KC_BOOTSTRAP_ADMIN_CLIENT_SECRET
  docker compose ... up -d --wait keycloak
  docker compose ... run --rm keycloak-setup
  ```

## Tests

```bash
bash docker/keycloak/test/run.sh
```

CI runs the same script. It starts the production stack with stand-ins for `web`
and the API, and publishes no ports. At the end it deletes its own containers and
volumes (Compose project `hr-kc-infra`).

## Images and plugin

| What | Pinned by | Checked on 2026-12-24 |
|---|---|---|
| `quay.io/keycloak/keycloak:26.8.4` | digest | The address in Keycloak's docs. Newest release on GitHub. |
| `caddy:2.11.9-alpine`, `-builder-alpine` | digest | Docker official image. Newest release on GitHub. |
| `mholt/caddy-ratelimit` | commit `5625512` | Owned by Caddy's author, not a fork, verified commit signature. No releases. |
| `python:3.14.11-slim` | digest | Docker official image. Runs the setup job, standard library only. |

Image signatures were not checked. To upgrade Keycloak, change the version and
digest in `docker/keycloak/Dockerfile` (twice) and run the tests. Keycloak cannot
go back to an older version without a database backup.
