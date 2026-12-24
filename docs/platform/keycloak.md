# Keycloak

Owner: Security / Platform. Decision: [ADR-0013](../architecture/adr/0013-python-backend.md).

Everyone signs in with Keycloak. It keeps the passwords, and our database decides
who may do what. It is part of the normal stack and has a PostgreSQL
database of its own, in the built-in container or
[on your own server](deployment.md#2-databases). `main` only: v1.0.x does not have it.

## Parts

| Part | What it does |
|---|---|
| `keycloak-db-init` | Creates Keycloak's role and database in the built-in container, also on existing volumes. Does not run when `KEYCLOAK_DB_HOST` is another server. |
| `keycloak` | Keycloak 26.8 with our login theme, pre-built ([`docker/keycloak`](../../docker/keycloak/Dockerfile)). Limited to 2 GB of memory. |
| `keycloak-setup` | Applies [`docker/keycloak/setup`](../../docker/keycloak/setup/setup.py) through the admin API on every deploy, then exits. |
| `import-users` | Gives the logins of v1.0.x a user in Keycloak with the same password, then exits. Does nothing when there are none left. |
| `api` | Signs users in and out, and creates, resets and disables logins. |
| `caddy` | In production: built with a rate limit plugin, serves `/auth/realms/hr/*` and `/auth/resources/*`. |

## In development

`compose.dev.yml` starts it with Postgres and the API. All secrets in that file
are for development only.

```bash
docker compose -f compose.dev.yml up -d --build --wait
```

Keycloak is then at `http://localhost:8080/auth`. `KEYCLOAK_PORT` changes the port.
After `npm run db:seed`, `npm run dev-logins` (both in `web/`) puts the seeded
logins into Keycloak. It deletes and creates them again, so it also undoes changed
passwords.

There is no administrator to sign in as, and the admin console is not in the
image. HR manages logins in the app.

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

## In production

See [deployment.md](deployment.md). The host needs 8 GB of memory. `.env` needs
`KEYCLOAK_DB_PASSWORD`, and two different secrets of at least 32 characters:
`KEYCLOAK_SETUP_SECRET` and `KEYCLOAK_CLIENT_SECRET`. Each can come from
`openssl rand -hex 32`. Without them the start fails and names the missing one. The other
`KEYCLOAK_DB_*` settings are in [deployment.md](deployment.md#2-databases).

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

- `KEYCLOAK_CLIENT_SECRET` and `KEYCLOAK_DB_PASSWORD`: change them in `.env` and deploy.
  On your own database server, change the role's password there first.
- **Lost or changed setup secret.** The job then fails with "Keycloak does not
  accept hr-setup". Put the new secret in `.env`, create the bootstrap client
  again and run the job, which removes it. Use the same `-f` and `-p` options
  as for the deploy:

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
