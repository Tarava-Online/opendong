# Open Dong server

FastAPI + SQLAlchemy 2 (async) + Alembic on PostgreSQL 16. Python 3.12, managed with
uv.

## Setup

```sh
cd server
uv python install 3.12          # if 3.12 is missing
uv sync                         # installs the locked dependencies (incl. dev)
```

## Database roles (created by the operator, not by migrations)

Row-level security only protects data when the application does **not** connect as the table
owner or as a superuser. Create two roles before the first migration:

| Role | Purpose | Must be |
| --- | --- | --- |
| `opendong_owner` | owns the schema, runs Alembic migrations | not superuser |
| `opendong_app` | login role used by the running API | not owner, not superuser, no `BYPASSRLS` |

```sql
CREATE ROLE opendong_owner LOGIN PASSWORD '<generate one>' NOSUPERUSER NOBYPASSRLS;
CREATE ROLE opendong_app   LOGIN PASSWORD '<generate one>' NOSUPERUSER NOBYPASSRLS
                           NOCREATEDB NOCREATEROLE;
GRANT USAGE, CREATE ON SCHEMA public TO opendong_owner;
GRANT USAGE ON SCHEMA public TO opendong_app;
```

The migration grants table privileges to `opendong_app` and fails if that role is missing.
Every request that touches tenant data must go through `app.db.tenant_session`, which sets
`app.user_id` / `app.group_id` for the current transaction only. The SQL functions
`app_current_user_id()` / `app_current_group_id()` return NULL for a missing or empty setting,
so an unset session matches no rows.

## Tenant isolation rules

- `tenant_session(user_id, group_id)` must only receive ids the caller has **already
  authorised** (the membership check arrives with E2). RLS limits rows to the given group; it
  does not decide whether the caller may act for that group.
- Setting `app.*` variables by hand (`SET`, `set_config`) anywhere outside `tenant_session` is
  forbidden.
- Never build SQL by string formatting or concatenation; use bound parameters.

## Configuration

Every value comes from an environment variable, or from a file named by `<VARIABLE>_FILE`
(Docker/Kubernetes secrets). A `.env` file is read only if `OPENDONG_ENV_FILE` names it.

| Variable | Required | Meaning |
| --- | --- | --- |
| `OPENDONG_DATABASE_URL` | yes | URL for the running API (role `opendong_app`), e.g. `postgresql://opendong_app:<password>@<db-host>:5432/opendong` |
| `OPENDONG_MIGRATION_DATABASE_URL` | for migrations | same database, role `opendong_owner` |
| `OPENDONG_DEBUG` | no | `true` enables `/docs`, `/redoc`, `/openapi.json` (default `false`) |
| `OPENDONG_ENV_FILE` | no | path of a dotenv file to load |
| `OPENDONG_<NAME>_FILE` | no | read `OPENDONG_<NAME>` from this file instead |

## Run

```sh
uv run alembic upgrade head      # as the owner role (OPENDONG_MIGRATION_DATABASE_URL)
uv run uvicorn app.main:create_app --factory --host 127.0.0.1 --port 8000
```

Local services (Postgres, Redis, Garage S3, ntfy; development only, bound to 127.0.0.1):

```sh
cp .env.dev.example .env.dev     # then edit the placeholders; .env.dev is untracked
docker compose --env-file .env.dev -f compose.dev.yaml up -d
```

Garage needs a one-time setup after the first start (single node, one bucket):

```sh
G="docker compose -f compose.dev.yaml exec garage /garage"
$G status                                   # copy the node id
$G layout assign -z dev -c 1G <node-id> && $G layout apply --version 1
$G key create opendong-dev && $G bucket create opendong-media
$G bucket allow --read --write opendong-media --key opendong-dev
```

## HTTP security headers

The app sets `X-Content-Type-Options`, `Referrer-Policy`, `Cache-Control: no-store`,
`X-Frame-Options` and a restrictive `Content-Security-Policy` on every response, including
unhandled 500s (the CSP is omitted when `OPENDONG_DEBUG=true` so Swagger UI works).
`Strict-Transport-Security` is deliberately **not** set here: configure HSTS at the TLS-terminating
reverse proxy.

## Tests and checks

The tests need a **disposable** PostgreSQL database and a superuser URL in
`OPENDONG_TEST_DATABASE_URL`. They create the two roles, drop and recreate `rls_probe` and run
the migrations. Never point them at a real database.

A guard refuses to start the setup (exit code 2) unless the database host is loopback
(`127.0.0.1`, `::1`, `localhost` or a unix socket) **and** the database name ends with `_test`.
CI service containers that cannot satisfy this may set `OPENDONG_TEST_ALLOW_DESTRUCTIVE=1`.

```sh
export OPENDONG_TEST_DATABASE_URL='postgresql://<superuser>:<password>@127.0.0.1:<port>/<db>'
uv run pytest -q
uv run ruff check . && uv run ruff format --check .
uv run bandit -q -r app
uv run pip-audit
```

The API contract lives in `../contract/openapi.yaml`; a test fails when the generated OpenAPI
paths and methods differ from it.
