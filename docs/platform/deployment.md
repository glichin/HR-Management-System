# Deployment topology and launch runbook

Owner: Platform / DevOps.

This describes `main`, the unreleased next version. To install or run **v1.0.2**, use
[its own copy of this page](https://github.com/glichin/HR-Management-System/blob/v1.0.2/docs/platform/deployment.md).

## 1. Target topology

```
                 Internet
                    │  443 (HTTPS), 80 → 301 to 443
          ┌─────────▼──────────┐
          │  Caddy             │  TLS, rate limit on /auth
          └───┬────────────┬───┘
              │ /          │ /auth/realms/hr, /auth/resources
   ┌──────────▼───┐   ┌────▼─────────┐
   │  web         │   │  keycloak    │  sign-in pages, passwords
   │  Next.js     │   │              │
   └───┬──────┬───┘   └──▲───────┬───┘
       │      │ /api/auth│       │
       │   ┌──▼──────────┴──┐    │
       │   │  api (Python)  │    │
       │   └──────┬─────────┘    │
   ┌───▼──────────▼──────────────▼───┐
   │  PostgreSQL                     │  two databases, built in or your own
   └────────────────┬────────────────┘
                    │ nightly pg_dump of both
          ┌─────────▼──────────┐
          │ Off-host backups   │
          └────────────────────┘
```

Jobs run before the services on every `up` and exit: `db-check`, `db-init`,
`keycloak-db-init`, `db-ready`, `web-migrate`, `keycloak-setup` and `import-users`
([Keycloak](keycloak.md)).

**Host:** a single Linux VM with Docker Engine and the Compose plugin, at
least 2 vCPU, 8 GB RAM and an SSD. Start the stack with:

```bash
docker compose -f docker-compose.yml -f compose.prod.yml up -d --build --wait
```

`docker-compose.yml` is the base. The production override
[`compose.prod.yml`](../../compose.prod.yml) adds Caddy, unpublishes the
ports of `web` and `keycloak` (`ports: !reset []`) and derives `BETTER_AUTH_URL` from `APP_DOMAIN`.

**Reverse proxy (Caddy, [`docker/caddy/Caddyfile`](../../docker/caddy/Caddyfile)):**

- Caddy obtains and renews Let's Encrypt certificates for `APP_DOMAIN`
  automatically and redirects HTTP to HTTPS. It sends HSTS
  (`max-age=31536000; includeSubDomains`), `nosniff` and a referrer policy.
- `BETTER_AUTH_URL` must equal the public `https://` origin.
- Only Caddy publishes ports (80, 443/tcp, 443/udp). Without `compose.prod.yml`,
  the built-in database is on `127.0.0.1:$POSTGRES_PORT` as well. `web`, `api`,
  `keycloak` and `db` are reachable only on internal Docker networks.
- Caddy limits sign-in attempts per client address, and Keycloak locks a login
  after repeated failures. Settings: [keycloak.md](keycloak.md#in-production).

**Forwarded headers and client IPs:**

- **Caddy overwrites `X-Forwarded-For`.** No `trusted_proxies` is
  configured, so Caddy discards client-supplied `X-Forwarded-For`,
  `X-Forwarded-Proto` and `X-Forwarded-Host` (anti-spoofing) and sets them
  itself. `X-Forwarded-For` then holds exactly one address, the TCP peer
  that connected to Caddy, and `X-Forwarded-Proto` is `https`.
- Because there is exactly one trusted hop, the app
  and Keycloak can use the client IP from `X-Forwarded-For`, and clients cannot
  spoof it.
- If a CDN or load balancer is ever placed in front of Caddy, add its ranges
  to Caddy's `trusted_proxies`. Otherwise every request looks as if it came
  from the CDN, and all users share one sign-in allowance.
- Never publish the `web` port directly in production. A client that
  reaches the app without going through Caddy can set any
  `X-Forwarded-For` it likes, and the rate limits of `/api/mcp` believe it. The base
  `docker-compose.yml` therefore publishes `web` on `127.0.0.1` only.

**Database roles** (which databases, and your own server: [section 2](#2-databases)):

- In the built-in container, only `db-init` and `keycloak-db-init` sign in as the
  administrator (`POSTGRES_USER`, `POSTGRES_PASSWORD`).
- They create one role for the app and one for Keycloak, each
  `NOSUPERUSER NOCREATEDB NOCREATEROLE` and owner of its own database only. They
  set the passwords from `.env` on every run, and nobody else may connect.
- They stop, without changing anything, if the data is in a database of another
  name or belongs to another role.
- Revoke `UPDATE`, `DELETE` and `TRUNCATE` on `audit_logs` from the app's role (or use a separate owner role) so the audit log stays append-only; see [schema decisions §7](../data/schema-decisions.md#7-audit-log-audit_logs-roadmap-b3).

**App containers:**

- `web` runs the image built from `web/Dockerfile` (target `runner`). It runs
  as non-root (uid 1001) with a read-only rootfs plus tmpfs for `/tmp` and
  `.next/cache`, and it is restarted with `unless-stopped`.
- The `HEALTHCHECK` calls `GET /api/health`. The Caddy health check
  calls the same endpoint.
- Env validation happens at boot (`src/env.ts`). A bad config makes the
  container exit, so nothing broken gets served. `SKIP_ENV_VALIDATION` is
  honoured only during `next build`. At runtime it is ignored with a loud
  warning.
- **Time zones:** there is no company time zone. Timestamps are stored in
  UTC and rendered in each viewer's browser zone. Server-side date handling
  is deterministic because every web container runs with `TZ=UTC`, set in
  `web/Dockerfile` and in compose. Don't override it per deployment.
- **Migrations run as a separate step.** The `web-migrate` image (target
  `migrator`) runs `prisma migrate deploy` once per release, before the new
  `web` image starts. Compose enforces the order with
  `service_completed_successfully`. Migrations must be backward-compatible
  with the previous release (expand/contract) so that a rollback only needs
  the old image.
- Images are tagged by git SHA, for example `hr-web:<sha>`. Never deploy
  `:latest`.
- AI assistant access (MCP, `/api/mcp`) is off by default (`MCP_ENABLED`).
  It runs in the same `web` container behind Caddy; see [mcp.md](mcp.md).

**Email notifications (optional, `SMTP_*`):**

The app can email HR admins when a leave request is submitted and the
employee when it is approved or rejected, including requests and decisions
made through MCP ([ADR-0011](../architecture/adr/0011-email-notifications.md)).
With `SMTP_HOST` unset, no mail is attempted. Set these in the root `.env`;
`docker-compose.yml` passes them to `web`, and `src/env.ts` validates them at
boot (a bad value stops the container).

| Variable                 | Required          | Default | Notes |
| ------------------------ | ----------------- | ------- | ----- |
| `SMTP_HOST`              | no                | unset   | Hostname or IPv4 address. Unset or empty = mail off. |
| `SMTP_PORT`              | no                | `587`   | 1–65535. |
| `SMTP_SECURE`            | no                | `true` on port 465, else `false` | `true` = implicit TLS; `false` = STARTTLS. With a user set, the app refuses to authenticate without TLS. |
| `SMTP_USER`, `SMTP_PASS` | no                | unset   | Set both or neither. `SMTP_PASS` is a secret: keep it in the root-only `.env`. |
| `SMTP_FROM`              | if `SMTP_HOST` set | –      | `hr@example.com` or `HR <hr@example.com>`. |

- Links in emails point at `BETTER_AUTH_URL` (`https://$APP_DOMAIN` in
  production).
- Mail is skipped for placeholder addresses (`@users.invalid`), disabled
  logins and terminated employees. Emails never include the leave reason.
- Sending happens after the leave change is saved and does not hold up the
  request. If the mail server is down, the leave action still succeeds and
  the app logs one JSON error line with
  `"msg":"Leave notification email failed"`, the leave request id and the
  SMTP error code, without addresses. Failed emails are not retried.
- The `web` container needs outbound access to `SMTP_HOST:SMTP_PORT`.

**Secrets:** the database passwords, the Keycloak secrets and so on live in a
root-only `.env` on the host, or in Docker secrets. They are never committed
and never baked into images, because the build uses `SKIP_ENV_VALIDATION=1`
and carries no secrets.

**Postgres backups:**

| What                    | How                                                         | Retention         |
| ----------------------- | ----------------------------------------------------------- | ----------------- |
| Nightly logical dump    | `pg_dump -Fc` of the app's **and** Keycloak's database via cron/sidecar, encrypted, shipped off-host | 30 daily, 12 monthly |
| Point-in-time recovery  | WAL archiving (e.g. `wal-g` / `pgBackRest`) to object storage | 7–14 days         |
| Pre-deploy snapshot     | `pg_dump -Fc` of both before every release that contains migrations | 5 most recent     |
| Restore drill           | Restore the latest dump into a scratch container and run smoke tests | Monthly |

**Passwords are in the `keycloak` database.** Dump and restore both databases
together, and keep a copy of `.env` in a safe place.

A backup counts only after a restore from it has been tested. Record the
date of each drill.

**Observability (minimum):** container logs go to journald or Loki through
the Docker logging driver, and the app writes JSON logs at `LOG_LEVEL`. Add
uptime monitoring on `https://hr.example.com/api/health`, alerts on disk
usage for the DB volume, and alerts on backup job failure.

On your own database server, backups are your job. The same rules apply.

## 2. Databases

The app and Keycloak each need a PostgreSQL database. Each can be in the built-in
container or on a server of yours, independently of the other. `.env` says which:

| Setting (`APP_DB_…` for the app, `KEYCLOAK_DB_…` for Keycloak) | Default | |
| --- | --- | --- |
| `…_HOST` | `postgres` | `postgres` is the built-in container. Otherwise a host name or IPv4 address that containers can reach, so not `localhost`. |
| `…_PORT` | `5432` | |
| `…_NAME`, `…_USER` | `app`, `keycloak` | |
| `…_PASSWORD` | – | Any characters. Put it in single quotes if it has special ones: Compose replaces `$` otherwise. Inside them, write `'` as `\'`. |
| `…_SSLMODE` | `prefer` | See below. |
| `…_SSL_CA` | – | For `verify-full`: path of a PEM file with the server's CA certificates, readable by every user. Without it, the public CAs are trusted. |

The `COMPOSE_PROFILES` line of `.env.example` must be in `.env`, below the hosts. It
starts the container and its jobs only for the databases that use them.
`db-check` runs first on every start. It signs in to outside databases once and stops
the start with a message if a setting cannot work.

| Mode | Encrypted | Server's certificate |
| --- | --- | --- |
| `disable` | never | |
| `prefer` | if the server offers it | not checked |
| `require` | always, or the connection fails | not checked |
| `verify-full` | always, or the connection fails | must be from a trusted CA and name the host |

The modes mean the same for the app, the API, the migrations and Keycloak. Use
`verify-full` when the connection leaves your own network: `require` does not notice
someone who pretends to be the server.

### Your own server

PostgreSQL 14 or newer (what Keycloak supports). We test with 16. Prepare it once, as
an administrator:

```sql
CREATE ROLE app LOGIN PASSWORD '...';
CREATE DATABASE app OWNER app;
REVOKE ALL ON DATABASE app FROM PUBLIC;

CREATE ROLE keycloak LOGIN PASSWORD '...';
CREATE DATABASE keycloak OWNER keycloak;
REVOKE ALL ON DATABASE keycloak FROM PUBLIC;
```

If a hosting company's administrator may not do the second command, run
`GRANT app TO CURRENT_USER;` before it, and the same for `keycloak`.

- **Rights.** No superuser, `CREATEDB`, `CREATEROLE` or extension is needed. A role that
  does not own its database needs `CONNECT` on it, and `USAGE` and `CREATE` on the schema
  `public`. It then owns the tables it creates, which later migrations rely on, so do
  not change the role afterwards.
- **Connection poolers.** Connect directly, or through a pooler in **session** mode.
  Transaction mode does not work: the API and the migrations hold locks for a whole
  session.
- **Not used:** the built-in container, `POSTGRES_PASSWORD` and `POSTGRES_PORT`, once
  both databases are outside.
- **Yours to do:** backups of both databases at the same time, updates, and monitoring.

### Moving to your own server later

Nothing is copied by itself, and an empty outside database gives an empty app. Stop
`web`, `api` and `keycloak`, dump both databases with `pg_dump -Fc --no-owner`, restore
them with `pg_restore --no-owner` as the new roles, then change `.env` and start. Compose
does not stop the old container: `docker compose --profile "*" stop db`. Its volume stays.

## 3. Environments

| Env        | How                                                                 |
| ---------- | ------------------------------------------------------------------- |
| Local dev  | `compose.dev.yml` (Postgres, Keycloak, api) + `npm run dev` on the host |
| CI         | GitHub Actions with a Postgres service container (`.github/workflows/ci.yml`) |
| Staging    | Same compose stack as prod on a separate host/DB, restored from an anonymised prod dump |
| Production | Single Docker host as above                                          |

## 4. Launch runbook

The app is a new product: it starts with an empty database.

### T-2 weeks: readiness

- [ ] Prod host is provisioned. TLS works on a temporary hostname. Backups
      are running and a restore has been tested.
- [ ] Rollback plan reviewed and the go/no-go owner named.

### T-1 day

- [ ] Check out the release tag (`git fetch --tags && git checkout <tag>`),
      build and tag the release images (`hr-web:<sha>`, `hr-web-migrate:<sha>`)
      and pull them onto the host.
- [ ] Lower the DNS TTL if the hostname changes.

### T-0: launch

1. `docker compose -f docker-compose.yml -f compose.prod.yml up -d --build --wait`.
   The jobs create both databases, the schema and the Keycloak realm first. A
   missing secret stops the start and is named.
2. Create the first HR admin with the same `-f` options:
   `docker compose ... exec api python -m hr_api.create_admin --username <name>`.
   It shows a temporary password once. Repeating it changes nothing.
3. Sign in as that admin and choose a password.
4. Smoke tests: log in as the new admin, add an employee, sign in as them,
   and run Playwright against prod (`PLAYWRIGHT_BASE_URL`) with a test account.
5. Watch logs, error rate and `/api/health` for 60 minutes.

### Rollback

1. Redeploy the previous release images. Migrations are backward-compatible,
   so only the image changes. **Back to v1.0.x** is only safe for people whose
   login has not changed since: its password hashes stay in the app's database, but
   passwords set in Keycloak are not in them. Keep `BETTER_AUTH_SECRET` in `.env`
   for that.
2. Post-mortem before attempting again.

## 5. Upgrade from v1.0.x

The database settings have new names. An unchanged `.env` stops the start before
anything happens, and the message shows this table. Keep the old values:

| v1.0.x | Its default | Now |
| --- | --- | --- |
| `DB_USER` | `hruser` | `POSTGRES_USER` |
| `DB_PASS` | – | `POSTGRES_PASSWORD` |
| `WEB_DB_USER` | `hr_web_app` | `APP_DB_USER` |
| `WEB_DB_PASS` | – | `APP_DB_PASSWORD` |
| `WEB_DB_NAME` | `hr_web` | `APP_DB_NAME` |

1. Back up the database and `.env`.
2. Add the new names with the old values. If an old name is not in your `.env`, use its
   default from the table, **not** the one in `.env.example`.
3. Add `KEYCLOAK_DB_PASSWORD`, `KEYCLOAK_SETUP_SECRET`, `KEYCLOAK_CLIENT_SECRET` and the
   `COMPOSE_PROFILES` line from `.env.example`. Leave the old lines for a rollback.
4. Start as in section 4, in the same directory.

With a wrong name the start stops, and `docker compose logs db-init` says which one is
right. It never makes an empty
database next to your data.

## 6. Open questions

- Which hostname and certificate source? Is the deployment internal-only
  behind a VPN, or public?
- Backup target (S3 provider or on-premises) and the retention required by
  HR or legal.
- Is a single host enough? Are there uptime SLOs that would justify a
  managed Postgres or a second app node?
