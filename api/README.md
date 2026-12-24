# HR API

The Python backend described in [ADR-0013](../docs/architecture/adr/0013-python-backend.md).
It is being built next to the TypeScript backend in `web/` and nothing calls it
yet, so it is not in the compose files.

FastAPI, Pydantic 2, SQLAlchemy 2.1 (synchronous) with psycopg 3, Python 3.14.

## Set up

Needs [uv](https://docs.astral.sh/uv/), Node 26 and Docker. uv installs Python.

```bash
docker compose -f compose.dev.yml up -d    # from the repository root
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

There is no sign-in yet, so every route except `/api/health` answers
`UNAUTHENTICATED`. Tests sign in with `HeaderSessionProvider` in `tests/support.py`.

| Variable       | Default     |                                              |
| -------------- | ----------- | -------------------------------------------- |
| `DATABASE_URL` | required    | Same value as for `web`                      |
| `LOG_LEVEL`    | `info`      | `fatal`, `error`, `warn`, `info`, `debug`, `trace` |
| `API_HOST`     | `127.0.0.1` | `0.0.0.0` in the Docker image                |
| `API_PORT`     | `8000`      |                                              |
| `API_DOCS`     | `false`     | Serves `/docs` and `/openapi.json`           |

## Test

The tests need a database with the Prisma migrations, named `*_test` or `*_it`.
Each test is rolled back.

```bash
export DATABASE_URL=postgresql://hr_web_app:changeme_web@localhost:5432/hr_web_test
(cd ../web && npx prisma migrate deploy)
uv run pytest
uv run ruff check . && uv run ruff format --check . && uv run mypy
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
