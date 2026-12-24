# ADR-0013: Move the backend to Python

- Status: Proposed (the founder accepts it by merging)
- Date: 2026-12-23
- Would supersede parts of ADR-0001 and ADR-0010 (section 11)

## Context

The founder decided on 2026-12-22 that the backend moves from TypeScript to Python, and on 2026-12-23 that this happens **before Bet 1** (the leave engine), so Bet 1 is not built twice. The founder's reasons (2026-12-23) are **better AI support** and **developer friendliness**. They mentioned other good reasons without naming them, so this ADR weighs only those two.

How far the reasons carry, on today's code and roadmap:

- **AI support.** Python has the wider choice of libraries for running models locally and processing documents. But the only AI-facing feature we have is the MCP server, and official MCP SDKs exist for both languages, so the port itself adds no AI capability. The gain depends on future features, and none is named (section 12).
- **Developer friendliness.** A separate API with generated docs is easier to approach for Python developers and integrators. The cost is two languages, two toolchains and a network boundary: a full-stack change now touches both, and TypeScript no longer checks a call from page to database.

## Decision summary

| Topic | Recommendation |
|---|---|
| Shape | New `api/` service in its own container. Next.js stays as frontend and only public entry point. PostgreSQL stays. |
| Framework | FastAPI, Pydantic 2, SQLAlchemy 2.1, Alembic, Python 3.14 |
| Auth | Replace Better Auth with a small module of our own in Python, on the existing tables |
| Approach | Area by area on `main`, one release to self-hosters at the end |
| Schema owner | Prisma until the last phase, then Alembic. No schema changes during the port. |
| Contract | OpenAPI from the Python code, TypeScript client generated from it |

## 1. What moves and what stays

**Stays:** the Next.js pages and components, `proxy.ts` (security headers, optimistic redirects), the Playwright tests, PostgreSQL, Caddy, and every public URL. Server actions stay as thin wrappers: they call the API and return the same `ActionResult`, so forms, Next's Origin check and page revalidation keep working.

**Moves** (non-test lines at `22da887`, for scale):

| Area | Today | Lines | Notes for the port |
|---|---|---|---|
| Auth and accounts | `src/auth` | 2,039 | Includes access tokens and rate limiters. Route constants, the browser sign-in call, CSP and proxy helpers stay in TypeScript. |
| Employees, `create-admin` | `server/employee` | 619 | Writes employee, login and audit rows in one transaction |
| Leave | `server/leave` | 280 | Self-decision rule uses a Postgres advisory lock shared with termination |
| Departments, positions | `server/org` | 182 | |
| Notices | `server/notice` | 75 | |
| Appraisals | `server/performance` | 101 | |
| Audit log | `server/audit` | 404 | Written in the same transaction as each change |
| CSV import, export | `server/data` | 1,924 | Own CSV and ZIP code, fingerprinted dry run, advisory lock |
| MCP server | `server/mcp` | 882 | 11 tools |
| MCP settings and tokens | `server/mcp-access` | 147 | |
| Email notifications | `server/notify` | 423 | nodemailer, sent after commit |
| Shared code | `server/*.ts`, `server/actions` | 884 | Errors, action wrapper, role checks |
| Contracts, validation | `src/contracts`, `lib/validation` | 2,362 | Pydantic becomes the authority. Several forms also validate with Zod in the browser; those schemas stay as a convenience only. |
| Migrations, seed | `web/prisma` | – | 6 migrations with hand-written CHECKs, `lower(name)` indexes and the append-only audit trigger |

That is about 10,000 lines, plus roughly 5,900 lines of integration tests and their helpers.

## 2. Service shape

```
browser → Caddy → web (Next.js) → api (FastAPI) → Postgres
```

- `api` publishes no port. Pages and server actions call it over the Docker network and pass on the session cookie. The API checks session, role and ownership itself and never trusts `web`.
- The browser reaches the API only through an allowlist in `proxy.ts` that rewrites `/api/auth/*`, `/api/data/*` and `/api/mcp`. Every other API path is unreachable from outside, so the public surface stays as it is today. Operators with their own reverse proxy change nothing.
- The API does its own Origin check on those cookie-authenticated writes, as `server/data/http.ts` does now.
- Two things to prove in phase 0: the client IP in `X-Forwarded-For` survives the rewrite (rate limits depend on it), and long imports survive it. Next.js [ends proxied requests after 30 s by default](https://github.com/vercel/next.js/blob/v16.4.6/packages/next/src/server/lib/router-utils/proxy-request.ts), while an import transaction may run for 120 s.

The service rules of ADR-0003 carry over: actor first, role and ownership checked in the service, one transaction per service function.

## 3. Framework, ORM, migrations, validation

Versions checked on PyPI, 2026-12-23.

| Option | For | Against |
|---|---|---|
| **[FastAPI](https://pypi.org/project/fastapi/) 0.168 + [Pydantic](https://pypi.org/project/pydantic/) 2.14 + [SQLAlchemy](https://pypi.org/project/SQLAlchemy/) 2.1 + [Alembic](https://pypi.org/project/alembic/) 1.20** | OpenAPI is [built in](https://fastapi.tiangolo.com/features/). Closest to our service layer. SQLAlchemy maps our existing enums, locks and tables without reshaping them. The MCP SDK also uses Pydantic and [documents mounting in FastAPI](https://py.sdk.modelcontextprotocol.io/run/asgi/). | Still 0.x: minor versions [may break](https://fastapi.tiangolo.com/deployment/versions/), so we pin exactly. More parts to assemble, no admin site. SQLAlchemy is harder to learn than Django's ORM. |
| **[Django](https://pypi.org/project/Django/) 6.1 + [Django Ninja](https://pypi.org/project/django-ninja/) 1.8** | Most mature, with an [LTS line](https://www.djangoproject.com/download/) (5.2). Conventions, ORM, migrations and admin in one package. | Its user, session and permission models overlap ours and would be bent or bypassed. An admin site would skip our service rules and audit log unless restricted. OpenAPI comes from an add-on. |
| **[Litestar](https://pypi.org/project/litestar/) 2.25** | OpenAPI built in, stable version number | Smaller community, so fewer examples and developers who know it |

**Recommendation: FastAPI, Pydantic, SQLAlchemy, Alembic.**

Against the two reasons:

- **AI support** barely separates the options. AI libraries are ordinary Python packages that work with any of them. FastAPI has a small edge from the shared Pydantic models and the documented MCP mounting.
- **Developer friendliness** is a closer call. FastAPI wins on type hints, generated API docs and little hidden behaviour. Django wins on conventions and on having one obvious way to do things. FastAPI wins overall because we are porting an existing schema and service layer. For a new app, Django would be a serious contender.

Details: synchronous SQLAlchemy sessions with [psycopg 3](https://pypi.org/project/psycopg/), because it is easier to read and our load is small; async stays available for endpoints that need it. We use SQLAlchemy directly, not [SQLModel](https://pypi.org/project/sqlmodel/) (beta, a second layer to learn). Python 3.14 is [supported until October 2030](https://devguide.python.org/versions/). Tests use pytest against real Postgres.

## 4. Auth

Better Auth is TypeScript-only, but we use little of it: username sign-in, session lookup and refresh, sign-out, cookies and a base rate limit. Password hashing, account creation, password change, resets, lockout, failure limits and access tokens are already our own code.

| | Keep Better Auth in Next.js | **Replace it in Python (recommended)** |
|---|---|---|
| Fit | Creating, terminating or resetting an employee writes employee, login and audit rows in one transaction. That code moves to Python, so both languages would write the auth tables permanently. | One owner for auth tables |
| Security | Maintained library for sign-in and sessions | We own session and cookie code. It is small, but needs a Security review and tests. |
| Later | Bet 4 (SSO) could use its OIDC support | Bet 4 needs a Python OIDC client, for example [Authlib](https://pypi.org/project/Authlib/) |
| Two reasons | No effect on AI. Worse for developers: auth split over two languages. | No effect on AI. Better for developers: auth in one place, at the price of code we maintain. |

We do not use [FastAPI Users](https://github.com/fastapi-users/fastapi-users): it is in maintenance mode.

**Nobody resets a password or has to sign in again:**

- **Passwords.** Hashes are standard argon2id strings that carry their own parameters. [argon2-cffi](https://argon2-cffi.readthedocs.io/en/stable/) verifies them. New hashes keep today's parameters (19 MiB, t=2, p=1).
- **Sessions.** The `sessions` table stays. The cookie holds the session token plus an [HMAC-SHA-256 signature](https://github.com/better-auth/better-call/blob/main/packages/better-call/src/crypto.ts) made with `BETTER_AUTH_SECRET`. Python keeps cookie name, format, secret, 7-day expiry and daily refresh. Each request still reads the database, so termination takes effect at once.
- **Forced password change.** Same `must_change_password` column, enforced by the API. The hint cookie for `proxy.ts` stays.
- **Rate limits.** Same rules, in memory: per-IP, username plus IP, username backoff, password change, MCP. This requires **one API worker process**, the same single-instance limit as today.
- **Access tokens.** The table stores a SHA-256 of the full token. Python computes the same hash, so existing tokens keep working.

Phase 0 proves the first two with hashes and cookies made by v1.0.1. If either fails, we stop and revise this ADR.

## 5. Migration approach

| | Full rewrite | **Area by area (recommended)** |
|---|---|---|
| For | No period with two backends | Each step is reviewed and tested against the running app. Problems show up early. |
| Against | Nothing is proven until the end. `main` and the rewrite drift apart. | Two backends in the repo for a while, and some temporary duplicate code |

Self-hosters never see the in-between state. `main` stays green after every phase, but the next feature release is cut only after the last one. Security fixes for v1.0.x go out from a `release/1.0` branch until then.

| Phase | Content | Size |
|---|---|---|
| 0. Foundation | `api/` skeleton, container, CI, session check, error format, audit writer, generated client, authorization matrix, the proofs from sections 2 and 4 | M |
| 1. Simple areas | Departments, positions, notices, appraisals | S |
| 2. Leave | Leave and its email notifications | M |
| 3. Auth and employees | Sign-in, sign-out, password change, accounts, token store, employees, `create-admin`. One phase, because they share transactions. | L |
| 4. Data and audit | CSV import, export, audit log page | M |
| 5. MCP | MCP server, token pages, in-app switch | M |
| 6. Handover | Alembic takes over, Prisma and leftover TypeScript removed, upgrade test, docs | M |

**Rules while both backends run:**

- Both use the same database and role. **No schema changes until phase 6.** An urgent one goes through Prisma, with the SQLAlchemy models updated in the same PR.
- **Prisma owns migrations in phases 0–5.** SQLAlchemy only maps the tables, and CI fails if the models and the migrated database differ. **Alembic owns them from phase 6**, under the Data lane.
- Each area has one writer. Its TypeScript code is deleted in the phase that moves it, with one exception: code still needed by areas that have not moved (mainly the MCP tools, until phase 5) stays, frozen and listed in the PR.
- Both sides use the same advisory lock keys, so rules such as "the only HR admin may decide their own leave" hold across backends.
- Feature work on moving areas stops. Security fixes are made on both sides.

**Handover in phase 6.** The Alembic baseline is the existing SQL, including hand-written constraints and the audit trigger. The new migrator checks Prisma's `_prisma_migrations` table: if the last Prisma migration is applied, it marks the baseline as done and runs no SQL. On an empty database it runs the baseline. On anything else it stops with a clear message.

## 6. Contract between frontend and backend

- The API's OpenAPI file is committed. CI regenerates it and the TypeScript client, and fails if either differs.
- Generator: [`@hey-api/openapi-ts`](https://github.com/hey-api/hey-api/tree/main/packages/openapi-ts). It is 0.x and asks users to pin an exact version. The better-known [`openapi-typescript`](https://github.com/openapi-ts/openapi-typescript) is in maintenance mode.
- `web/src/contracts` is replaced area by area by generated types. ADR-0006 error codes, field errors and messages stay the same, as do the date rules of ADR-0007.

## 7. Tests, audit log and MCP

- **Authorization matrix.** ADR-0004 and ADR-0008 require a matrix over every server action in `web/tests/authz/`. **That suite does not exist.** There is a full matrix for MCP tools and a role table for leave; other areas have individual role tests. Phase 0 builds the missing one for the API: every route × anonymous, employee, HR admin, terminated, password change pending. A route without a row fails CI.
- **Behaviour.** The Playwright specs drive the UI and must pass with unchanged assertions. Integration tests are ported to pytest area by area.
- **Audit log.** Same table, trigger, field names and value formats, same transaction as the change. Old and new entries must look the same on the audit page.
- **MCP.** Built on the official Python SDK, [`mcp`](https://pypi.org/project/mcp/) 2.4, using its [low-level server](https://py.sdk.modelcontextprotocol.io/advanced/low-level-server/), because we filter tools per token and handle validation and audit ourselves. URL, tokens, scopes, PII rules, limits and audit from ADR-0010 do not change. SDK 2.x also speaks a newer protocol version, so the matrix runs against older and newer clients. Tool names and accepted inputs must match; the generated JSON schemas may differ in form.

## 8. Deployment and upgrade for v1.0.x

- Compose gains an `api` service (non-root, read-only filesystem, health check), and the migrator image becomes Python. `web` loses its database access, SMTP settings and MCP gate.
- `.env` needs no edits: `BETTER_AUTH_SECRET`, `BETTER_AUTH_URL`, `WEB_DB_*`, `SMTP_*` and `MCP_ENABLED` keep their names.
- One more container uses more memory. We measure it in phase 0 against the documented 4 GB host.
- The `create-admin` command changes, because it runs inside the migrator image. The docs and release notes say so.

**Upgrade:** back up the database, check out the new tag, run the usual `docker compose … up -d --build`. The migrator recognises the v1.0.x schema and changes no existing table. Users stay signed in.

**Rollback:** check out v1.0.1 and start it again. This works because the schema is unchanged, and stops working once a later release changes it.

We have no upgrade guide today, so phase 6 writes one.

## 9. Costs and risks

**Costs.** The whole move is larger than any single item sized on the roadmap: one L, five M and one S. Users get no new feature from it, and Bet 1 waits. Afterwards we maintain two languages, two dependency trees and one more container for good, and each page load makes at least one extra internal call.

| Risk | Mitigation |
|---|---|
| Small behaviour changes slip in (trimming, dates, sorting, messages) | Unchanged Playwright assertions, ported tests, export files compared with v1.0.1 |
| A mistake in our own session code | Small scope, Security review, compatibility tests with real v1.0.1 cookies |
| Import breaks (largest area, own CSV rules) | Its own phase, same test files run on both versions |
| The port stalls halfway with two backends | `main` stays releasable after each phase, no new features until done |
| The AI benefit never arrives | Name the first AI feature before starting (section 12) |

## 10. Definition of done

1. The runtime dependencies in `web/package.json` contain no Prisma, `pg`, Better Auth, argon2, nodemailer or MCP SDK, and the `web` container has no `DATABASE_URL`.
2. All Playwright specs pass with unchanged assertions.
3. Every existing integration test has a pytest equivalent or a written reason for dropping it.
4. The authorization matrix covers every API route and MCP tool, and CI fails on a missing row.
5. CI upgrades a v1.0.1 database: an existing password, session cookie and access token work, and an audit row still cannot be changed or deleted.
6. An upgraded and a fresh database have the same schema, apart from Prisma's own table.
7. CSV and JSON exports of the same data match v1.0.1, apart from timestamps of the export itself.
8. CI fails when the OpenAPI file or generated client is out of date.
9. Deployment, MCP, README and upgrade docs are updated, and the affected ADRs are marked.

Bet 1 engineering starts when all nine hold.

## 11. Consequences for other ADRs

No other ADR is edited yet. On acceptance:

- **ADR-0001**, superseded: Prisma, Better Auth, Zod as the server's validator, `@node-rs/argon2`, Vitest for backend tests, the Prisma migrator, npm as the only package manager, and "There is no separate REST API". Unchanged: Next.js, TypeScript for the frontend, Tailwind and shadcn/ui, Playwright, PostgreSQL, self-hosting in Docker, argon2id.
- **ADR-0010**, superseded: section 1 (location in Next.js, TypeScript SDK, "No new service, container or port"), the TypeScript implementation in sections 4 and 5, and the lanes in section 12. Unchanged: the two-level switch, tokens, HTTP errors, tools, PII, audit, rate limits and threat model.
- ADR-0002 to 0006, 0008, 0011 and 0012 keep their rules but name TypeScript files and libraries. Each is updated in the phase that moves its area.

## 12. Open questions for the founder

1. **Which AI features should this enable?** None is named. Roadmap 4.3 rules out a generic AI chatbot and "AI insights", and allows only an optional, locally hosted policy assistant later. Or does "AI support" also mean AI coding tools working on our code? The answer could affect hardware needs and whether some endpoints should be async. It is unlikely to change the framework.
2. **What are the other reasons?** If one is an existing team or hiring pool that knows Django, or wanting a ready-made admin site, the framework choice in section 3 should be looked at again, and the auth choice with it.
3. **Is one release at the end acceptable?** v1.0.x users would get only security fixes until then. The alternative is a release per phase, with more upgrades and more in-between states to support.
