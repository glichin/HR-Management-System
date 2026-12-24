![HR Management System: employees, leave and appraisals, on your own server. Beside the text, the app's list of pending leave requests with approve and reject buttons.](docs/images/banner.png)

# HR Management System

[![License: MITNC-1.0](https://img.shields.io/badge/License-MITNC--1.0-red.svg)](LICENSE)

A self-hosted HR management system (HRMS) for small and mid-sized teams that
want employee records, leave requests, performance appraisals and company
notices on their own server. It is a web app that runs on Docker and
PostgreSQL, and its source is available under the [MITNC-1.0 license](#license).

![HR admin dashboard with a pending leave requests alert, recent company notices and quick actions](docs/images/dashboard.png)

## Features

- **Employee records:** profiles, departments and positions. Terminating an
  employee disables their login and keeps the record.
- **Leave requests:** staff apply for sick, annual, casual, maternity or unpaid
  leave, and HR approves or rejects. Optional emails tell HR about a request
  and the employee about the decision.
- **Performance appraisals:** HR rates an employee from 1 to 5 per project.
- **Notice board:** general, urgent and holiday notices on everyone's dashboard.
- **CSV import and export:** import employees from a CSV file, with a check
  before anything is saved. Export data as CSV or JSON.
- **Audit log:** who changed employees and logins, and who requested and
  decided leave.
- **Two roles:** `HR_ADMIN` manages people and records. `EMPLOYEE` sees their
  own data and the notice board. Both can apply for leave.
- **AI assistant access:** optional and off by default ([MCP](#ai-assistant-access-mcp)).

## Quick start

Try it with sample data below, or set it up for your team with
[Running in production](#running-in-production).

### Local development

Prerequisites: Node 26 (`nvm use` in `web/`), npm, Docker.

```bash
docker compose -f compose.dev.yml up -d --build --wait   # Postgres, Keycloak, api
cd web
npm ci
cp .env.example .env
npm run db:migrate
npm run db:seed                             # dev data (admin / Admin#12345)
npm run dev-logins                          # the same logins in Keycloak
npm run dev                                 # http://localhost:3000
```

This is `main`, the unreleased next version. It signs users in with
[Keycloak](docs/platform/keycloak.md) and needs 8 GB of memory.

## Running in production

Install the released version, **v1.0.2**. These steps are for that version.
`main` is unreleased, is set up differently and needs a host with 8 GB of memory
(v1.0.2: 4 GB).

Prerequisites: a Docker host with Compose, a domain whose DNS points at it,
and ports 80 and 443 open (Caddy gets the TLS certificate automatically).

1. Check out the release: `git fetch --tags && git checkout v1.0.2`. Then create `.env` in the repository root (`cp .env.example .env`) and set:

   | Variable             | Value                                                              |
   | -------------------- | ------------------------------------------------------------------ |
   | `APP_DOMAIN`         | Your hostname, e.g. `hr.example.com` (production only)             |
   | `DB_USER`, `DB_PASS` | Postgres superuser, used only by `db-init`                         |
   | `WEB_DB_USER`        | App database role (default `hr_web_app`)                           |
   | `WEB_DB_PASS`        | App role password, URL-safe: `openssl rand -hex 24`                |
   | `WEB_DB_NAME`        | App database (default `hr_web`)                                    |
   | `BETTER_AUTH_SECRET` | At least 32 characters: `openssl rand -base64 32`                  |
   | `LOG_LEVEL`          | Optional: `fatal`, `error`, `warn`, `info` (default), `debug`, `trace` |
   | `MCP_ENABLED`        | Optional: `true` allows AI assistant access (default `false`)      |
   | `SMTP_HOST` and other `SMTP_*` | Optional: leave email notifications; see [deployment](https://github.com/glichin/HR-Management-System/blob/v1.0.2/docs/platform/deployment.md) |

   `BETTER_AUTH_URL` is set to `https://$APP_DOMAIN` by `compose.prod.yml`.
   `DB_PASS` must also be URL-safe.

2. First deploy:

   ```bash
   export COMPOSE_FILE=docker-compose.yml:compose.prod.yml
   docker compose build
   docker compose run --rm db-init
   docker compose run --rm web-migrate
   docker compose run --rm -e CREATE_ADMIN_PASSWORD='a-strong-password' web-migrate \
        node create-admin.mjs --username admin
   docker compose up -d
   curl -fsS https://$APP_DOMAIN/api/health
   ```

   `COMPOSE_FILE` makes every command include `compose.prod.yml`.

3. Update to a new version. Run released versions, not `main`: check out the
   release tag (here `v1.0.2`). What changed in each version is on the
   [Releases page](https://github.com/glichin/HR-Management-System/releases).

   ```bash
   git fetch --tags && git checkout v1.0.2
   docker compose build
   docker compose run --rm web-migrate
   docker compose up -d
   ```

Backups, rollback and the topology are in
[`docs/platform/deployment.md`](https://github.com/glichin/HR-Management-System/blob/v1.0.2/docs/platform/deployment.md)
of that version.

## AI assistant access (MCP)

The app can serve the Model Context Protocol at `/api/mcp`, so users can let
an AI assistant read their HR data and, if they allow it, apply for or decide
leave. The assistant has exactly the user's own permissions. It is off by
default.

To turn it on, set `MCP_ENABLED=true` in `.env` and restart `web`, then an HR
admin turns it on in **Settings > AI assistant access**. Each user then
creates a personal access token under **My profile > AI assistant access**:
read-only by default, expiring after at most 90 days, shown once.

v1 works with clients that connect to a remote MCP server over HTTP with a
custom `Authorization: Bearer` header, such as Claude Code. Claude Desktop is
not a v1 client (its remote connectors need OAuth).

**Whatever the assistant reads is sent to the company that runs it** and
leaves your system. Only turn this on for assistants your organisation has
approved. Setup, client config, rate limits and token security:
[`docs/platform/mcp.md`](docs/platform/mcp.md).

## Screenshots

<table>
  <tr>
    <td width="50%"><img src="docs/images/login.png" alt="Sign-in page"><br><sub>Sign in</sub></td>
    <td width="50%"><img src="docs/images/employees.png" alt="Employee list with position, department, email and status"><br><sub>Employees</sub></td>
  </tr>
  <tr>
    <td width="50%"><img src="docs/images/leave-requests.png" alt="Pending leave requests with type, dates, reason and approve and reject buttons"><br><sub>Pending leave requests</sub></td>
    <td width="50%"><img src="docs/images/appraisals.png" alt="Performance appraisals with project, period and rating for each employee"><br><sub>Appraisals</sub></td>
  </tr>
  <tr>
    <td width="50%"><img src="docs/images/notices.png" alt="Notices page with a form to post a notice and the list of posted notices"><br><sub>Notice board</sub></td>
    <td width="50%"><img src="docs/images/audit-log.png" alt="Audit log showing who changed what and when, with filters"><br><sub>Audit log</sub></td>
  </tr>
  <tr>
    <td width="50%"><img src="docs/images/employees-import.png" alt="CSV employee import, check data step, with counts of new and existing employees, errors and warnings"><br><sub>CSV import: check your data</sub></td>
    <td width="50%"><img src="docs/images/data-export.png" alt="Import and export page with CSV and JSON download options"><br><sub>Import and export</sub></td>
  </tr>
  <tr>
    <td width="50%"><img src="docs/images/access-tokens.png" alt="Personal access tokens for AI assistants with access level, expiry and status"><br><sub>AI assistant access tokens</sub></td>
    <td width="50%"><img src="docs/images/dashboard-dark.png" alt="HR admin dashboard in dark mode"><br><sub>Dashboard in dark mode</sub></td>
  </tr>
</table>

## Stack

Next.js 16 (App Router), React 19, TypeScript, Tailwind CSS 4 and shadcn/ui,
Prisma 7 on PostgreSQL 16, Zod 4, Vitest and Playwright. Sign-in, employees and
logins are in a Python API (FastAPI) with Keycloak, and the rest of the backend
[follows](docs/architecture/adr/0013-python-backend.md). The app lives in
[`web/`](web/), the API in [`api/`](api/); deployment files
(`docker-compose.yml`, `compose.dev.yml`, `compose.prod.yml`, `docker/`) are at
the repo root. Full table and conventions: [`web/README.md`](web/README.md).

## Tests

Run from `web/`:

```bash
npm run lint && npm run format:check && npm run typecheck
npm test                                    # unit
npm run test:integration                    # needs DATABASE_URL (a *_test database)
npm run test:e2e                            # Playwright, needs the stack in tests/compose.yml
```

CI (`.github/workflows/ci.yml`) runs all of these plus a build and a Docker
image build. See [`docs/qa/test-strategy.md`](docs/qa/test-strategy.md).

## Documentation

- [`docs/architecture/`](docs/architecture/): ADRs and service contracts
- [`docs/data/`](docs/data/): schema decisions
- [`docs/qa/`](docs/qa/): test strategy
- [`docs/platform/`](docs/platform/): deployment, AI assistant access (MCP)
- [`docs/product/seo.md`](docs/product/seo.md): SEO plan

## License

Licensed under MITNC-1.0 (SPDX `LicenseRef-MITNC-1.0`), a source-available
license derived from MIT. It is not an OSI-approved open source license. See
[`LICENSE`](LICENSE). Releases up to and including v1.0.1 were published under
MIT and remain under MIT.
