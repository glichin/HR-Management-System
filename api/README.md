# HR API

The Python backend described in [ADR-0013](../docs/architecture/adr/0013-python-backend.md).
It has the sign-in, employees and logins. The rest of the backend is still
TypeScript in `web/`.

FastAPI, Pydantic 2, SQLAlchemy 2.1 (synchronous) with psycopg 3, Python 3.14.

## Set up

Needs [uv](https://docs.astral.sh/uv/), Node 26 and Docker. uv installs Python.

```bash
docker compose -f compose.dev.yml up -d --build --wait    # from the repository root
docker compose -f compose.dev.yml stop api    # it uses port 8000 too
cd web && npm ci
npm run db:migrate && npm run db:seed      # see web/.env.example first
cd ../api && uv sync
cp .env.example .env
```

## Run

```bash
uv run uvicorn hr_api.main:app --factory --reload    # http://localhost:8000/docs
```

`python -m hr_api.main` runs it as the Docker image does, with JSON logs.

Both also run the worker described under "Accounts".

Until all Keycloak settings are present, nobody can sign in and every route except
`/api/health` answers `UNAUTHENTICATED`.

| Variable       | Default     |                                              |
| -------------- | ----------- | -------------------------------------------- |
| `DATABASE_URL` | –           | For development, same value as for `web`     |
| `APP_DB_*`     | –           | Set by compose instead of `DATABASE_URL` ([settings](../docs/platform/deployment.md#2-databases)). One of the two is required |
| `LOG_LEVEL`    | `info`      | `fatal`, `error`, `warn`, `info`, `debug`, `trace` |
| `API_HOST`     | `127.0.0.1` | `0.0.0.0` in the Docker image                |
| `API_PORT`     | `8000`      |                                              |
| `API_DOCS`     | `false`     | Serves `/docs` and `/openapi.json`           |
| `KEYCLOAK_PUBLIC_URL` | – | As the browser sees it, e.g. `https://$APP_DOMAIN/auth` |
| `KEYCLOAK_INTERNAL_URL` | – | As the API reaches it, e.g. `http://keycloak:8080/auth` |
| `KEYCLOAK_CLIENT_ID` | `hr-api` | |
| `KEYCLOAK_CLIENT_SECRET` | – | At least 32 characters |
| `BETTER_AUTH_URL` | – | The app's public URL, same value as for `web`. `https://`, or `http://localhost` |

## Sign-in

`hr_api/sign_in/`, as in ADR-0013 section 4. Keycloak's realm is `hr`.

| Route | |
| --- | --- |
| `GET /api/auth/login?returnTo=/path` | Starts the code flow (PKCE S256, state, nonce) |
| `GET /api/auth/callback` | Checks the ID token, creates the session |
| `GET /api/auth/change-password?returnTo=/path` | Keycloak's page, asks for the current password first |
| `POST /api/auth/logout` | Ends our session and Keycloak's, redirects to `/login` |
| `POST /api/auth/backchannel-logout` | For Keycloak only. Do not expose it through `web` or Caddy |
| `GET /api/auth/me` | The signed-in user |

- **Failures** of a sign-in redirect to `/login?error=failed`, `not_allowed` or
  `unavailable`. The login page must not start a new sign-in by itself when
  `error` is set, or it loops.
- **Before the browser is sent to Keycloak**, the API asks Keycloak's internal
  address (1.5 seconds at most to connect or answer, the result counts for 3 seconds).
  Without an answer, sign-in and change password lead to `unavailable`.
- **Session:** the cookie `__Host-hr_session` holds a random token, `app_sessions`
  its SHA-256. It ends after 7 days, however much it is used. Each sign-in removes
  expired rows.
- **Every request** reads session, login state, `disabled_at` and employee status
  from our database. Keycloak is not involved.
- **Writes** with the cookie need an `Origin` header equal to `BETTER_AUTH_URL`.
  Server actions in `web` must pass the browser's on.
- **Tokens:** access and refresh tokens are dropped. The ID token is stored
  encrypted (Fernet, key derived from the client secret) and only sent to Keycloak,
  from server to server, to end its session. If that fails, a cookie makes the next
  sign-in ask for the password. After a change of the client secret, stored ID
  tokens are unreadable and sign-out takes that same path.
- **`users.must_change_password`** is not checked here. See `hr_api/auth.py`.

## Employees and accounts

`/api/employees`, in `hr_api/employees/`: list, options, form options, own profile,
read, create, update, terminate, create login and reset password. Rules, messages and
audit entries are those of `web/src/server/services/employee.ts`.

Logins live in both databases (ADR-0013 section 6, `hr_api/identity/`). Every change
is first committed here, with its audit entry and a row in `identity_jobs`, and then
made in Keycloak. Ours decides who may sign in, so a termination counts at once even
if Keycloak is down.

- **`loginState`** is `ACTIVE`, or `PENDING` until Keycloak has the new password.
  Nobody can sign in with a `PENDING` login, nor with an old session.
- **`credentials: null`** in the answer of a create or reset means: saved, but
  Keycloak could not set the password. HR resets the password later.
- **Temporary passwords** are in that one answer (`Cache-Control: no-store`) and are
  never stored or logged. Keycloak asks for a new one at the first sign-in.
- **The worker**, a thread in each API process, repeats unfinished jobs (after 5
  seconds, then up to 5 minutes apart), and polls Keycloak for changed passwords every 5
  seconds: it writes the audit entry and ends the user's other sessions.
- **Reconciliation**, at startup and daily, disables users in Keycloak that are
  disabled or terminated here. Other differences are only logged, by id.

## Commands

They need the same settings as the API. In the image: `python -m hr_api.<name>`.

| Command | |
| --- | --- |
| `create_admin --username NAME` | Creates the first HR admin and shows a temporary password once. `--password-stdin` reads one instead. Also `--first-name`, `--last-name`, `--email`, or `CREATE_ADMIN_USERNAME` etc. If Keycloak fails halfway, run it again |
| `import_users` | Creates the logins of v1.0.x in Keycloak with their password hashes. For every deploy: after the migrations and `keycloak-setup`, before the API. It never changes a password that Keycloak already has |
| `dev_logins` | Development only, after seeding or resetting the database: recreates the seeded logins in Keycloak with their seeded passwords. Refuses unless `BETTER_AUTH_URL` is on localhost |

## Test

The tests need a database with the Prisma migrations, named `*_test` or `*_it`.
Most tests are rolled back. Those that need several connections commit to a copy
named `<database>_commits_<version>`, which is made once per schema version and kept.
They are skipped if the database role may not create databases:

```bash
export DATABASE_URL=postgresql://hr_web_app:changeme_web@localhost:5432/hr_web_test
(cd ../web && npx prisma migrate deploy)
uv run pytest
uv run ruff check . && uv run ruff format --check . && uv run mypy
```

Tests sign in with `HeaderSessionProvider` in `tests/support.py`. The sign-in itself
is tested against `tests/fake_keycloak.py`, accounts against
`tests/fake_keycloak_admin.py`, and both against a real Keycloak, set up by the job in
`docker/keycloak/setup`:

```bash
sh tests/keycloak/run.sh    # KEYCLOAK_PORT (8080) and E2E_API_PORT (8000) change the ports
KEYCLOAK_E2E=1 uv run pytest tests/test_keycloak_e2e.py
```

## Add a route

1. Write the service function in `hr_api/<area>/service.py`. It takes the actor
   first, checks the role, and does its work in one `database.transaction()`.
   Audit entries go through the same session (`hr_api/audit.py`).
2. Add the route in `hr_api/<area>/routes.py` with `HrAdmin` or `SignedIn`.
3. Add its row to `tests/test_authorization_matrix.py`.
4. Regenerate the contract and commit it:

   ```bash
   uv run python -m hr_api.openapi
   cd client && npm ci && npm run generate
   ```

Raise `ServiceError` for expected failures. Clients get `{ code, message, fieldErrors? }`
with the codes of [ADR-0006](../docs/architecture/adr/0006-errors-and-action-results.md).

## Schema

Prisma owns the schema until the last migration phase. `hr_api/models.py` mirrors
it, and `tests/test_schema.py` fails when the two differ.
