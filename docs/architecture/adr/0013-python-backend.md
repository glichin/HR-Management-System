# ADR-0013: Move the backend to Python, with Keycloak for sign-in

- Status: Accepted (founder, 2026-12-24)
- Date: 2026-12-23
- Supersedes parts of ADR-0001, ADR-0004 and ADR-0010 (section 12)

## Context

Founder decisions:

- **2026-12-22:** the backend moves from TypeScript to Python. Reasons: **better AI support** and **developer friendliness**. The founder mentioned other good reasons without naming them.
- **2026-12-23:** the move happens **before Bet 1** (the leave engine), so Bet 1 is not built twice.
- **2026-12-23:** sign-in uses **Keycloak**, not an auth module of our own. The founder wants proven auth instead of our own sign-in code and gave no further reason.
- **2026-12-24:** the minimum host for the Python and Keycloak release is **8 GB** of memory, up from 4 GB, to make room for Keycloak. v1.0.x keeps its 4 GB minimum.
- **2026-12-24:** **one release at the end** is accepted. Until then v1.0.x gets only security and bug fixes.
- **2026-12-24:** the release ships with a **setup script, ready-made images and automatic setup steps** (section 9). They are part of phase 7.
- **2026-12-24:** self-hosters can **bring their own PostgreSQL**, for the app and for Keycloak separately, set in `.env` (section 9).
- **2026-12-24:** **Keycloak is the default on `main`.** Phases 1 and 2 land together, without a Compose profile, an on/off switch or a time in which it runs beside Better Auth.

How far the reasons for Python carry today:

- **AI support.** Python has the wider choice of libraries for running models and processing documents. But our only AI-facing feature is the MCP server, and official MCP SDKs exist for both languages, so the port itself adds no AI capability.
- **Developer friendliness.** A separate API with generated docs is easier to approach for Python developers and integrators. The cost is two languages and a network boundary, and TypeScript no longer checks a call from page to database.

## Decision summary

| Topic | Decision |
|---|---|
| Shape | New `api/` service in its own container. Next.js stays as the frontend. PostgreSQL stays. |
| Framework | FastAPI, Pydantic 2, SQLAlchemy 2.1, Alembic, Python 3.14 |
| Sign-in | Keycloak 26.8 in its own container, with its own database on the existing Postgres server |
| Browser session | FastAPI runs the OIDC code flow with PKCE and sets an opaque cookie. No token reaches the browser. |
| Roles, employee status | Our database is the only source of truth, checked on every request |
| Approach | Area by area on `main`, one release to self-hosters at the end |
| Schema owner | Prisma until the last phase, then Alembic |
| Contract | OpenAPI from the Python code, TypeScript client generated from it |
| Install and upgrade | `./setup.sh`, images from GitHub Container Registry, one-shot Compose jobs for database and Keycloak setup |

## 1. What moves and what stays

**Stays:** the Next.js pages, `proxy.ts` (security headers, optimistic redirects), the Playwright tests, PostgreSQL and Caddy. Server actions stay as thin wrappers that call the API and return the same `ActionResult`, so forms, Next's Origin check and page revalidation keep working.

**Goes to Keycloak:** see section 4. The login and change-password pages are replaced by Keycloak's pages in our theme.

**Moves to Python** (non-test lines at `22da887`, for scale):

| Area | Today | Lines | Notes |
|---|---|---|---|
| Auth and accounts | `src/auth` | 2,039 | Part is deleted instead of ported: password hashing, sign-in, login limiters. Access tokens and account administration move. CSP and proxy helpers stay in TypeScript. |
| Employees, `create-admin` | `server/employee` | 619 | One transaction today, two systems afterwards (section 6) |
| Leave | `server/leave` | 280 | Self-decision rule uses an advisory lock shared with termination |
| Departments, positions, notices, appraisals | `server/org`, `notice`, `performance` | 358 | |
| Audit log | `server/audit` | 404 | Written in the same transaction as each change |
| CSV import, export | `server/data` | 1,924 | Own CSV and ZIP code. Import creates no logins. |
| MCP server, settings, tokens | `server/mcp`, `mcp-access` | 1,029 | 11 tools |
| Email notifications | `server/notify` | 423 | Sent after commit |
| Shared code | `server/*.ts`, `server/actions` | 884 | Errors, action wrapper, role checks |
| Contracts, validation | `src/contracts`, `lib/validation` | 2,362 | Pydantic becomes the authority. Zod stays in some forms as a convenience. |
| Migrations, seed | `web/prisma` | – | Hand-written CHECKs, `lower(name)` indexes, append-only audit trigger |

## 2. Service shape

```
browser → Caddy ─┬─ /auth/realms/hr/*, /auth/resources/* → keycloak ─→ Postgres (keycloak)
                 └─ everything else → web (Next.js) → api (FastAPI) ─→ Postgres (hr_web)
                                                        └─ admin API, internal network → keycloak
```

- `api` publishes no port. Pages and server actions call it over the Docker network and pass on the session cookie. The API checks session, role and ownership itself and never trusts `web`.
- The browser reaches the API only through an allowlist in `proxy.ts` for `/api/auth/*`, `/api/data/*` and `/api/mcp`. The API does its own Origin check on cookie-authenticated writes.
- Long imports need Next.js's `experimental.proxyTimeout` just above 120 s, fixed at build time. Uploads through the rewrite are cut at 10 MB. Imports stop at 5 MB today.
- Keycloak runs with `KC_PROXY_HEADERS=xforwarded`. [`KC_PROXY_TRUSTED_ADDRESSES`](https://www.keycloak.org/server/reverseproxy#_trusted_proxies) names Caddy's address, fixed in Compose, because by default Keycloak accepts these headers from anyone.
- The API runs as one process, like the app today, because MCP rate limits and the job worker (section 6) live in it.
- The service rules of ADR-0003 carry over: actor first, role and ownership checked in the service, one transaction per service function.

## 3. Framework

**FastAPI + Pydantic + SQLAlchemy + Alembic** (director's call). Django was the serious alternative because of its built-in auth and conventions. With sign-in outside the app, the auth no longer tips the choice. FastAPI fits our existing service layer, generates [OpenAPI itself](https://fastapi.tiangolo.com/features/), and the MCP SDK [documents mounting in it](https://py.sdk.modelcontextprotocol.io/run/asgi/). It is still 0.x and minor versions [may break](https://fastapi.tiangolo.com/deployment/versions/), so we pin exactly.

We use synchronous sessions with [psycopg 3](https://pypi.org/project/psycopg/), [Authlib](https://docs.authlib.org/en/stable/oauth2/client/web/fastapi.html) as the OIDC client, and pytest against real Postgres and Keycloak containers.

## 4. Sign-in with Keycloak

### Who owns what

| Keycloak | Our database and API |
|---|---|
| Login page, password storage and hashing | Roles (`HR_ADMIN`, `EMPLOYEE`) |
| Password policy: 8–128 characters, not the username | Link from login to employee, `disabled_at`, terminated status |
| Forced change, through the `UPDATE_PASSWORD` [required action](https://www.keycloak.org/docs/latest/server_admin/index.html#con-required-actions_server_administration_guide) | HR's screens to create, reset and terminate. The API calls Keycloak. |
| Lockout, through [brute-force detection](https://www.keycloak.org/docs/latest/server_admin/index.html#password-guess-brute-force-attacks) (off by default, we turn it on) | App sessions, MCP access tokens and their limits |
| Its own sign-on session | Audit log |

**Roles stay in our database, and Keycloak holds none.** A role change then applies on the next request, "the last HR admin can't be terminated" stays a check in one transaction, and a mistake in Keycloak cannot make someone an HR admin.

### Sign-in and sessions

1. `/login` sends the browser to `/api/auth/login`. The API starts the authorization code flow as a confidential client. Keycloak is set to [require PKCE with S256](https://www.keycloak.org/docs/latest/server_admin/index.html#capability-config). Direct password grants are off, also in Keycloak's built-in clients.
2. On the callback the API exchanges the code over the internal network and validates the ID token: signature, issuer, audience, expiry and nonce.
3. It finds our user by the Keycloak user id. In one transaction it checks that the login is active and the employee is not terminated, then creates an app session.
4. The browser gets one random, opaque cookie (`HttpOnly`, `Secure`, `SameSite=Lax`). We store its SHA-256. Access and refresh tokens are discarded because nothing needs them. The ID token stays on the server and is used only for [sign-out](https://www.keycloak.org/docs/latest/server_admin/index.html#rp-initiated-logout).

Every later request reads session, login, role and employee status from our database, not from a token. **Signed-in users therefore keep working when Keycloak is down, and a terminated user is blocked at once either way.**

- **Lifetime:** 7 days, then sign in again. Today the 7 days renew with use. Keycloak's [session limits](https://www.keycloak.org/docs/latest/server_admin/index.html#_timeouts) are set to the same 7 days, so both end together.
- **Sign-out** ends both sessions. Keycloak reports sessions ended on its side through [back-channel logout](https://www.keycloak.org/docs/latest/server_admin/index.html#backchannel-logout) on the internal network.
- **Change password** opens Keycloak's page [directly](https://www.keycloak.org/docs/latest/server_admin/index.html#con-aia_server_administration_guide), with the maximum authentication age set to 0 so the current password is always asked for. Keycloak does not sign out other devices unless the user ticks a box, so the API does it when it sees the change event (section 6).

### Employees without email

- Login is by username. Keycloak gets **only the username**: no name, no email. Its default user profile [requires email and names](https://github.com/keycloak/keycloak/blob/26.8.4/services/src/main/resources/org/keycloak/userprofile/config/keycloak-default-user-profile.json) from users, so ours makes them optional and editable by admins only.
- HR creates the account and hands over a temporary password shown once, as today. Keycloak forces a new one at first sign-in, before any app session exists.
- Self-registration, "Forgot password" and Keycloak's account pages are off. HR resets passwords. A [critical advisory in November 2026](https://github.com/keycloak/keycloak/security/advisories/GHSA-6qm4-x97f-55fh) was in the forgot-password flow.

### Configuration, address and look

- **Realm as code.** Keycloak's own startup import [skips a realm that already exists](https://www.keycloak.org/server/importExport), so it cannot deliver later changes. Our one-shot `setup` job applies the committed realm settings through the admin API on every deploy.
- **Address:** `https://$APP_DOMAIN/auth`, so there is no extra DNS name or certificate. The price is that Keycloak and the app share a browser origin, so a script injection in one could reach the other. A separate subdomain would avoid that and stays possible.
- **Internal and public address:** `KC_HOSTNAME` is the full public URL and [`KC_HOSTNAME_BACKCHANNEL_DYNAMIC`](https://www.keycloak.org/server/hostname) is `true`, so the API can use the internal one. Authlib is given the public issuer.
- **Built-in clients:** every new realm has a public `admin-cli` client that allows password grants on the public token endpoint. The `setup` job disables `admin-cli`, `account`, `account-console` and `security-admin-console` in our realm.
- **Caddy** forwards only the two paths in section 2, following Keycloak's [exposed path advice](https://www.keycloak.org/server/reverseproxy#_exposed_path_recommendations). The admin API and the `master` realm are not public. Operators use `kcadm.sh` inside the container for emergencies.
- **Theme:** our own login theme with [CSS, logo and messages](https://www.keycloak.org/ui-customization/themes). We do not replace HTML templates, because those may need rework on each upgrade.
- **API's rights in Keycloak:** a service account limited to our realm, with `manage-users` and `view-events` only. The `setup` job has a separate one. Both also need the [`kc-admin-api` client scope](https://www.keycloak.org/docs/latest/server_admin/index.html#_admin_api_audience). The [deprecated](https://www.keycloak.org/docs/latest/upgrading/index.html#full-scope-allowed-switch-on-clients-is-deprecated) "Full scope allowed" is off, with the roles mapped to the client.

### What gets weaker

Today sign-in is also limited per IP address. [Keycloak has no request rate limiting](https://www.keycloak.org/docs/latest/server_admin/index.html#_threat_request_data_storage) and locks by username only, which leaves trying one password against many usernames open. We add a per-IP limit in Caddy on the login form and the token endpoint. That needs a Caddy image with a [plugin](https://github.com/mholt/caddy-ratelimit), which has no releases, so we pin a commit.

The limit counts all attempts, not only failures, and an office behind one public address shares it. It must therefore exceed the sign-ins of the largest office in its busiest minute, counting a first sign-in twice because of the forced password change. It is configurable. Proposed default: 50 per minute, as for sign-in today.

**Lockout** follows today's username rule: it starts at 20 failures and waits at most 15 minutes. As today, someone can deliberately lock another user out for that long. [Settings](https://www.keycloak.org/docs/latest/server_admin/index.html#password-guess-brute-force-attacks):

- `quickLoginCheckMilliSeconds: 0`. By default two failures within a second lock the user for 60 seconds.
- `bruteForceStrategy: LINEAR`. The wait grows by 30 seconds with every failure from the 20th on, by default only once per 20. Today it doubles, which Keycloak does not offer.
- The failure reset time must be longer than the maximum wait, or that maximum is never reached.

## 5. Passwords of v1.0.x users

**Goal: nobody resets a password.** Everyone signs in once after the upgrade.

**Proven in phase 0** with Keycloak 26.8.4: [14 of 14 passwords](../../platform/keycloak-proofs.md#1-password-hashes) hashed by v1.0.1 sign in after import, and wrong ones are refused. The admin API stores [`credentialData` and `secretData`](https://www.keycloak.org/docs-api/latest/rest-api/index.html#CredentialRepresentation) as given, and the [argon2 provider](https://github.com/keycloak/keycloak/blob/26.8.4/crypto/default/src/main/java/org/keycloak/crypto/hash/Argon2PasswordHashProvider.java) verifies with the parameters stored next to each hash. The guides do not describe this, so CI must keep testing it (section 11).

Our hashes (argon2id, 19 MiB, t=2, p=1) are converted to:

```
credentialData: {"algorithm":"argon2","hashIterations":2,"additionalParameters":
  {"type":["id"],"version":["1.3"],"hashLength":["32"],"memory":["19456"],"parallelism":["1"]}}
secretData:     {"value":"<hash>","salt":"<salt>"}
```

The values are read from each stored hash. Our strings use base64 without padding. Keycloak compares the hash as padded base64 text, so the converter must add the padding or every sign-in fails. We set Keycloak's [argon2 options](https://www.keycloak.org/server/all-provider-config#_argon2) to our parameters, so hashes keep the same strength.

The `setup` job imports users once and can be repeated safely. Disabled users are imported disabled, and a pending password change becomes the required action.

## 6. Keeping two systems consistent

Creating, resetting and terminating used to be one transaction with the audit log. Keycloak cannot join it. The rules now:

1. **Our database decides and commits first**, with the audit entries and a row in a new `identity_jobs` table, in one transaction.
2. The API then calls Keycloak. On failure, a background worker in the API retries with growing delays. Every call is safe to repeat.
3. A login has a state, `active` or `pending`. **The callback refuses `pending`, disabled and terminated users**, whatever Keycloak says.

| Action | In our transaction | Then in Keycloak | If Keycloak is down |
|---|---|---|---|
| **Terminate** | Status, `disabled_at`, delete sessions, revoke access tokens, reject pending leave, audit | Disable the user, end sessions | **Access is already blocked.** The worker retries until done. |
| **Create** | Employee, login (`pending`), audit | Create the user with a temporary password, then set `active` | The employee is saved. HR sees "login not ready" and later uses Reset password. |
| **Reset** | Login `pending`, delete sessions, revoke access tokens, audit | Set a temporary password, end sessions, then set `active` | The user cannot sign in, not even with the old password. HR repeats the reset. |

- Temporary passwords are never stored, so the worker cannot finish a create or reset alone. It only prepares the user, and HR repeats the last step.
- If a create stops halfway, the retry finds the username in Keycloak and adopts it. This is safe because only our API creates users in this realm.
- **Password changes** happen in Keycloak. The worker reads its [user events](https://www.keycloak.org/docs/latest/server_admin/index.html#auditing-user-events), writes the audit entry and ends the user's other sessions. The event id prevents duplicates. The entry can arrive slightly late.
- **Reconciliation** runs at startup and daily. It disables Keycloak users who are disabled or terminated here, and reports missing or unknown users in the log. It never enables or deletes anyone.

`create-admin` uses the same path. It needs Keycloak running and says so if it is not.

## 7. Migration approach

We port **area by area** instead of rewriting in one go: each step is tested against the running app, and `main` stays green after every phase. Self-hosters never see the in-between state. The next feature release is cut after the last phase. Until then v1.0.x gets only security and bug fixes, from a `release/1.0` branch.

| Phase | Content | Size |
|---|---|---|
| 0. Foundation and proofs (**done** 2026-12-24) | `api/` skeleton, CI, error format, audit writer, generated client, authorization matrix, the proofs below | M |
| 1. Keycloak | Container, database, `setup` job, realm, theme, Caddy, sign-in, sessions, sign-out. Built off by default, turned on together with phase 2 (founder decision, 2026-12-24). | L |
| 2. Accounts and employees | Create, reset, terminate, job worker, reconciliation, user import, `create-admin`, employees. Lands together with phase 1: Keycloak becomes the only sign-in and Better Auth is deleted. | L |
| 3. Simple areas | Departments, positions, notices, appraisals | S |
| 4. Leave | Leave and its email notifications | M |
| 5. Data and audit | CSV import, export, audit log page | M |
| 6. MCP | MCP server, access tokens, in-app switch | M |
| 7. Handover | Alembic takes over, Prisma and leftover TypeScript removed, setup script, published images and release workflow, one-shot jobs, install and upgrade tests, memory test on a real 8 GB host, docs | L |

Sign-in comes first because it carries the most risk and because Python then never has to read Better Auth cookies. From phase 2, TypeScript areas that have not moved check the new session table through the existing auth seam.

**Phase 0 proofs.** All six passed on 2026-12-24, on local Docker and not on a real host ([results and limits](../../platform/keycloak-proofs.md)):

1. v1.0.1 password hashes work in Keycloak after import (section 5).
2. The stack fits in 8 GB, also during sign-ins (section 9).
3. A username-only user can sign in, must change a temporary password, and is never asked for an email.
4. Sign-in works at `/auth` behind Caddy and on `localhost` without it, with the real client IP. Internet clients and IPv6 are untested.
5. The Caddy image with the per-IP limit works.
6. A 120 s request survives a `proxy.ts` rewrite with `proxyTimeout` set. By default Next.js [ends it after 30 s](https://github.com/vercel/next.js/blob/v16.4.6/packages/next/src/server/lib/router-utils/proxy-request.ts). Tested in a minimal app, not in `web`.

**Rules while both backends run:**

- Both use the same database. Prisma owns migrations until phase 7. CI fails if the SQLAlchemy models and the migrated database differ.
- **Only one schema change is allowed, and it only adds:** the Keycloak id and login state on `users`, a new app session table, and `identity_jobs`. Old columns and tables stay for rollback.
- Each area has one writer. Its TypeScript code is deleted when it moves, except code that areas still in TypeScript need. That code is frozen and listed in the PR.
- Both sides use the same advisory lock keys.
- Feature work on moving areas stops.

**Handover in phase 7.** The Alembic baseline is the existing SQL, including hand-written constraints and the audit trigger. If `_prisma_migrations` shows the last Prisma migration, the migrator marks the baseline as done and runs no SQL. On an empty database it runs the baseline. On anything else it stops with a clear message.

## 8. Contract, tests, audit and MCP

- **Contract.** The OpenAPI file is committed. CI regenerates it and the TypeScript client ([`@hey-api/openapi-ts`](https://github.com/hey-api/hey-api/tree/main/packages/openapi-ts), pinned) and fails on a difference. ADR-0006 error codes and ADR-0007 date rules stay the same.
- **Authorization matrix.** ADR-0004 and ADR-0008 require one over every server action. **That suite does not exist**, apart from MCP tools and a role table for leave. Phase 0 built it for the API: every route × anonymous, employee, HR admin, terminated, login pending. A route without a row fails CI.
- **Behaviour.** Playwright assertions stay unchanged, except in the sign-in and password specs, whose pages are now Keycloak's. Integration tests are ported to pytest.
- **Failure tests.** Create, reset and terminate are tested with Keycloak stopped before, during and after the call.
- **Audit log.** Same table, trigger, names and formats, in the same transaction as the change. The one exception is password changes (section 6).
- **MCP.** Official Python SDK [`mcp`](https://pypi.org/project/mcp/) 2.4 with its [low-level server](https://py.sdk.modelcontextprotocol.io/advanced/low-level-server/). Access tokens stay ours: Keycloak plays no part, existing tokens keep working, and termination and reset revoke them in our transaction. URL, scopes, PII rules and limits from ADR-0010 do not change.

## 9. Self-hosting

| Topic | Effect |
|---|---|
| **Memory** | The largest cost. Keycloak's docs give a [base of 1,250 MB](https://www.keycloak.org/high-availability/single-cluster/concepts-memory-and-cpu-sizing) and recommend a [2 GB container limit](https://www.keycloak.org/server/containers#_specifying_different_memory_settings) for small production setups. On the 4 GB host documented for v1.0.x that would leave little for Postgres, `web`, `api` and builds. **The minimum host for this release is 8 GB** (founder decision, 2026-12-24). [Measured in phase 0](../../platform/keycloak-proofs.md#2-memory-and-startup): container peaks add up to 1.1 GB (Keycloak 621 MiB) at about 25 sign-ins per second on two cores. That was local Docker with a stand-in API, without the operating system, host builds, large data sets or backups. **It must be repeated on a real 8 GB host before the release.** |
| **Clustering** | By default even a single Keycloak starts clustering and opens port 7800. The proofs turned that off with `KC_CACHE=local`, which Keycloak [intends for development and testing only](https://www.keycloak.org/server/caching). Phase 1 confirms it for a single node or keeps the default, with 7800 on the internal network only. |
| **Startup** | One more service to wait for on first start and upgrade. We publish a [pre-built, optimised image](https://www.keycloak.org/server/containers) with our theme. |
| **Database** | A separate `keycloak` database and role on the same server, created by `db-init`. [Postgres 16 is supported](https://www.keycloak.org/server/db#_supported_databases). A separate database keeps each role out of the other's tables. |
| **Own PostgreSQL** | `APP_DB_*` and `KEYCLOAK_DB_*` in `.env` name each database's host, port, name, role, password and SSL mode. The host `postgres` is the built-in container, which starts only if one of them uses it. An outside server needs no superuser. Details and the new names of the v1.0.x settings: [deployment.md](../../platform/deployment.md#2-databases). |
| **Backups** | **Passwords now live in the `keycloak` database.** A backup of `hr_web` alone no longer restores sign-in. Both are dumped together and restored together, with a copy of `.env` kept in a safe place. Reconciliation reports small gaps between them. |
| **Settings** | Three new secrets: Keycloak's database password, the API's client secret and the `setup` secret. `BETTER_AUTH_URL` keeps its name. `BETTER_AUTH_SECRET` is no longer used but stays in `.env`, because a rollback needs it. |
| **Own reverse proxy** | Operators who do not use our Caddy must add the `/auth` route and a rate limit themselves. Their proxy must overwrite the `X-Forwarded-*` headers, and `KC_PROXY_TRUSTED_ADDRESSES` must name the address Keycloak sees it from. `./setup.sh --own-proxy` leaves Caddy out, sets `BETTER_AUTH_URL` to the public address and prints what the proxy must do. `web` and Keycloak are then published on `127.0.0.1` only. |
| **First admin** | Still `create-admin`, from a new image and run by `setup.sh`. The operator never needs a Keycloak admin login. The `setup` job starts with Keycloak's [temporary bootstrap account](https://www.keycloak.org/server/bootstrap-admin-recovery), replaces it with its own limited one and removes it. |
| **Security patches** | Fixes go into the [current minor version](https://www.keycloak.org/security) or the next one, so we cannot stay on an old version. In 2026 Keycloak published [18 advisories on GitHub](https://github.com/keycloak/keycloak/security/advisories), one of them critical. Not all affect us, but we must watch them and ship our own release when one does. |
| **Keycloak upgrades** | The database is upgraded on start and [cannot be rolled back](https://www.keycloak.org/docs/latest/upgrading/index.html#_prep_migration), only restored from a backup. |

**Bet 3 (easy self-hosting) gets harder.** There is a second server product to run, patch and back up, and a bigger machine to pay for. Ready-made images and automatic setup are therefore requirements, and phase 7 ships them. The phase 7 docs give tested commands to dump and restore both databases by hand. Scheduled, encrypted backups stay in Bet 3.

### Setup script

`./setup.sh` in the repository root is the entry point for a new install on a Linux server. It holds no database, migration or Keycloak logic. Every step checks what is already done, so it can be rerun, or resumed after it stopped halfway.

1. **Check** Docker, the Compose version and memory. An "8 GB" server reports slightly less, so the limit is 7 GiB of total memory. If a check fails, it stops before changing anything.
2. **Ask** for the domain and admin username, or take them as options. Without a terminal it never waits for input: a missing option is an error.
3. **Write `.env`** with mode 600, through a temporary file and a rename, so a stopped run leaves no half-written file. It adds missing settings and random secrets and **never changes an existing value**. For a `.env` of v1.0.x it copies the old database values to the new names. With an outside database it asks for the `APP_DB_*` or `KEYCLOAK_DB_*` values and makes up no password. It also sets `COMPOSE_FILE`, so a plain `docker compose` command [includes `compose.prod.yml`](https://docs.docker.com/compose/how-tos/environment-variables/envvars/). On a new install it refuses the placeholder secrets from `.env.example`.
4. **Start** with `docker compose up -d` and wait for healthy, with a time limit. On failure it names the service and the command that shows its log.
5. **Create the first admin** if there is none, and show the temporary password once. The password goes to `create-admin` on standard input, never as an argument. Without a terminal it goes to a new file readable only by the owner, because CI keeps output as a log. If a run stopped before showing it, the next run offers a new one, as long as that admin has never signed in.

### Lost or changed secrets

Database passwords and Keycloak's client secrets also live in the database volume, so editing `.env` later is not always enough. If the volume exists but `POSTGRES_PASSWORD` is missing from `.env`, the script stops and explains instead of generating a new one.

| Secret | If lost or changed after the first start |
|---|---|
| `POSTGRES_PASSWORD` (superuser) | Read [only when the volume is empty](https://hub.docker.com/_/postgres). A new value must also be set with `ALTER ROLE` inside the `db` container. |
| App and Keycloak database passwords | Put a new value in `.env` and run `docker compose up -d`. `db-init` sets role passwords on every run. |
| API client secret | The same. The `setup` job sets it on every run. |
| `setup` secret | The `setup` job fails and names this step: stop Keycloak, create a temporary account with its [recovery command](https://www.keycloak.org/server/bootstrap-admin-recovery) and let the job set a new one. |

The deployment docs carry these steps, and phase 7 tests each one once.

### Ready-made images

- **Registry:** GitHub Container Registry, `ghcr.io/glichin/hr-*`, for `web`, `api`, Keycloak with our theme, and Caddy with the rate-limit plugin. The jobs reuse these images or the official Postgres one. Public packages are [free](https://docs.github.com/en/billing/concepts/product-billing/github-packages), and public images can be [pulled without an account](https://docs.github.com/en/packages/working-with-a-github-packages-registry/working-with-the-container-registry). GitHub calls image storage and bandwidth "currently free" and promises a month's notice of a change.
- **Platforms:** `linux/amd64` and `linux/arm64`, each built on its own runner. [ARM runners](https://docs.github.com/en/actions/reference/runners/github-hosted-runners) are free for public repositories, and emulation is [much slower](https://docs.docker.com/build/ci/github-actions/multi-platform/).
- **Provenance:** the workflow attaches a [signed attestation](https://docs.github.com/en/actions/how-tos/secure-your-work/use-artifact-attestations/use-artifact-attestations) of the source commit and workflow, checked with `gh attestation verify`. It [does not prove](https://docs.github.com/en/actions/concepts/security/artifact-attestations) that an image is free of vulnerabilities. No separate signing key is needed. Checking is optional for operators.
- **Versions:** the Compose files at a release tag name that exact version, never `latest`, and pin the Postgres version too. The workflow refuses to overwrite a published version. The release notes list the digests. A release is published only after its images are public and the install tests pass.
- **Building from source** uses an extra file, `compose.build.yml`. The main file has no `build`, because Compose would otherwise [build when a pull fails](https://docs.docker.com/reference/compose-file/build/), which is slow and memory-hungry on a small server.

### Automatic setup steps

```
db (healthy) → db-init → migrate → keycloak (healthy) → setup → api (healthy) → web → caddy
```

- `db-init`, `migrate` and `setup` are one-shot services, safe to repeat. The others wait for them with [`service_completed_successfully`](https://docs.docker.com/compose/how-tos/startup-order/), so a plain `docker compose up -d` covers installs and upgrades.
- If a job fails, the new `api` and `web` do not start and the command fails. The operator fixes the cause and runs it again.
- **All pending migrations run in one transaction**, so a failure leaves the old schema and not half of the new one. A migration that cannot run in a transaction needs its own release step.
- `migrate` runs before Keycloak starts, because Keycloak's own database upgrade cannot be undone.
- Docker does not check this order when it restarts containers after a reboot. **The API therefore checks the schema version itself** and does not start on one older than it needs.

**Bet 4 (SSO and SCIM) gets easier in part:**

- **Google and Entra sign-in** are configuration: Keycloak has [Google and Microsoft](https://www.keycloak.org/docs/latest/server_admin/index.html#social-identity-providers) providers and [generic OIDC](https://www.keycloak.org/docs/latest/server_admin/index.html#_identity_broker_oidc). We still build the settings screen and safe account linking. By default Keycloak [creates unknown users](https://www.keycloak.org/docs/latest/server_admin/index.html#_disabling_automatic_user_creation), which we would turn off. Bet 4 also needs real emails in Keycloak.
- **SCIM** is supported since 26.8, but the docs describe only the [inbound direction](https://www.keycloak.org/docs/latest/server_admin/index.html#_managing_scim): other systems manage users in Keycloak. Bet 4 wants HR to tell other systems about leavers. We would still build that.

## 10. Upgrade and rollback for v1.0.x

**Upgrade:**

1. Check that the host has at least 8 GB of memory.
2. Stop the app with `docker compose stop web`, so no password changes after the import.
3. **Back up the database and `.env`.** Migrations start on their own in step 5, so this is the last chance.
4. Check out the new tag in the same directory. Another directory name gives Compose another, empty volume.
5. Run `./setup.sh`. **It adds the new secrets to the existing `.env`** and keeps the old values. It asks whether a backup exists (`--backup-done` without a terminal), and it skips the admin step because one exists.

The jobs then create the Keycloak database, add the new columns and import the users. Everyone signs in once more. MCP access tokens keep working.

Operators who prefer not to use the script add the secrets by hand and run `docker compose up -d`. If a setting is missing or has only its v1.0.x name, Compose stops and names it before changing anything. **The plain command cannot ask about a backup**, so the release notes and upgrade docs put that step first. Later upgrades are: back up, check out the tag, then the script or the plain command.

With their own proxy, operators add the `/auth` route and rate limit before step 5 and use `--own-proxy`. Without that option the script keeps the Compose files the running install uses, and asks if it cannot tell.

**Rollback:** check out the v1.0.x tag that ran before and start it again with `--build --remove-orphans`, which also removes the new containers. It works because the schema change only adds, and CI tests it. Three limits:

- Passwords changed after the upgrade go back to the old ones.
- Logins created after the upgrade do not work until HR resets them.
- Terminated users stay blocked, because that status is in our database.

The old password hashes stay in `hr_web` for this. The following release deletes them, along with the Better Auth tables, and ends the rollback option.

## 11. Costs, risks and definition of done

**Costs.** Three L, four M and one S, larger than any item on the roadmap. Users get no new feature from it, and Bet 1 waits. Afterwards we maintain two languages and run two more containers.

| Risk | Mitigation |
|---|---|
| Password import breaks in a later Keycloak version | Proven with 26.8.4, version pinned, upgrade test in CI with an existing password |
| v1.0.x hosts with 4 GB are too small | The minimum is 8 GB, stated in the release notes before anyone upgrades. The test on a real 8 GB host is still open (section 9). |
| The two systems disagree | Our database decides, retries, reconciliation, failure tests |
| Keycloak vulnerability | Admin API and unused flows closed, version pinned, advisories watched, release on short notice |
| Keycloak is down | Signed-in users and termination keep working. New sign-ins, password changes and resets wait. |
| Small behaviour changes slip in | Unchanged Playwright assertions, ported tests, export files compared with v1.0.1 |
| An automatic migration damages data and there is no backup | Backup step first in the docs, question in the script, one transaction per upgrade, upgrade test in CI |
| `.env` is lost while the volume stays | The script refuses to guess, recovery steps in the docs, `.env` is part of the backup |
| A published image is tampered with, or the registry is down | Attestations, versions never overwritten, digests in the release notes, building from source stays possible |
| The port stalls halfway | `main` stays releasable after each phase, no new features until done |

**Definition of done.** Bet 1 engineering starts when all hold:

1. `web/package.json` has no Prisma, `pg`, Better Auth, argon2, nodemailer or MCP SDK at runtime, and `web` has no `DATABASE_URL`.
2. No password or password hash is handled by our code, except issuing temporary passwords, `create-admin` and the one-time import.
3. No Keycloak token appears in browser storage, cookies or responses to the browser.
4. Playwright passes under the rule in section 8. Every integration test has a pytest equivalent or a written reason for dropping it.
5. The authorization matrix covers every API route and MCP tool.
6. With Keycloak stopped, terminating a signed-in employee blocks their next request and their access tokens. After it starts again, their Keycloak user becomes disabled without help.
7. CI upgrades a v1.0.1 database: an existing password and access token work, an audit row still cannot be changed or deleted, and v1.0.1 starts again on the upgraded database.
8. Both databases are restored to a fresh host by the documented steps, and sign-in works.
9. An upgraded and a fresh database have the same schema, apart from Prisma's own table.
10. CSV and JSON exports match v1.0.1, apart from export timestamps.
11. CI fails when the OpenAPI file or generated client is out of date.
12. Deployment, backup, upgrade, MCP and README docs are updated, and the affected ADRs are marked.
13. CI runs these with the real script and full Compose stack, on both platforms before a release:
    - **Clean install:** the script runs without a terminal, `.env` has mode 600, the admin signs in and must change the password, and the password appears in no output or container log.
    - **Second run:** `.env` is byte for byte the same, no long-running container is recreated, and users and realm settings are unchanged. A run stopped after each step can be resumed.
    - **Upgrade:** the latest v1.0.x runs with data, then the script upgrades it. Old `.env` values are unchanged, the new secrets are there, and an existing password works.
    - **Failed job:** with a migration made to fail, the new API does not start and the schema is unchanged. After the fix, `docker compose up -d` finishes.

CI uses `localhost` with Caddy's [own certificates](https://caddyserver.com/docs/automatic-https). A real domain with Let's Encrypt is tested by hand, together with the 8 GB host.

## 12. Consequences for other ADRs

With this ADR accepted, these parts of other ADRs are superseded or change. Their text is not edited yet:

- **ADR-0001**, superseded: Prisma, Better Auth, Zod as the server's validator, `@node-rs/argon2`, Vitest for backend tests, npm as the only package manager, "There is no separate REST API". Unchanged: Next.js, Tailwind and shadcn/ui, Playwright, PostgreSQL, Docker self-hosting.
- **ADR-0004**, superseded: the Better Auth library section, the sign-in and password rules, and "it's all one transaction" for accounts. Unchanged: the two roles, checks in every service, status read on every request, no self sign-up. Phase 2 rewrites it.
- **ADR-0010**, superseded: its location in Next.js, the TypeScript SDK and the lanes. Unchanged: switches, tokens, tools, PII, audit and limits.
- ADR-0002, 0003, 0005, 0006, 0008, 0011 and 0012 keep their rules but name TypeScript files. Each is updated in the phase that moves its area.

## 13. Open question for the founder

**Which AI features should this enable?** None is named. Roadmap 4.3 rules out a generic chatbot and allows only an optional, locally hosted policy assistant later. A local model would need far more memory than Keycloak.
