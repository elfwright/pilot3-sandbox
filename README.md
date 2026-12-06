# Sandbox

A small creatives service, used to exercise a CI-gated pipeline end to end. A user adds a
creative; a background workflow tags it.

| Part | What | Tests |
| --- | --- | --- |
| `backend/` | Go HTTP API on `PORT` (8082): `GET /healthz`, `POST /v1/session`, `GET`/`POST /v1/creatives`, `GET /v1/creatives/{id}` (Redis read-through cache when `REDIS_HOST` is set) | `cd backend && go test ./...` |
| `database/` | Postgres migrations (`cmd/migrate up\|down`, from `DATABASE_URL`), the `rls_user` role (`init/`), and `check_schema.py`, which fails on a table with `organization_id` but no row-level security | the `db-schema` workflow |
| `orchestrator/` | Temporal worker (`python -m orchestrator.worker`) and poller (`python -m orchestrator.poller`) that tag pending creatives | `pytest` from the root |
| `frontend/` | React + Vite: sign-in and creatives pages | `cd frontend && npm ci && npm run test:ci` |
| `api/openapi.yaml`, `schemas/` | The API contract and JSON schemas | the `codegen` workflow |

## Generated code

`make generate` rebuilds `backend/internal/models/`, `sdks/python/`, `sdks/typescript/` and
`orchestrator/models/` from `api/openapi.yaml` and `schemas/`, with pinned tools it installs
under `.tools/` (it needs Java 17+, Go, Python 3.12, Node 22 and make). After changing the
contract or a schema, run it and commit the result in the same change: the `codegen` check fails
otherwise.

## Database

Migrations are numbered `000001`, `000002`, … in `database/migrations/`: take the next number
from the integration branch, and renumber yours if another change took it first. Every table with
an `organization_id` must `ENABLE` and `FORCE ROW LEVEL SECURITY` with a policy on
`current_setting('app.organization_id')`; the backend sets it per transaction as `rls_user`,
which only reads global tables such as `organizations`. `database/rls_check.sql` proves, as
`rls_user`, that one organization can neither read nor write another's creatives.

The worker and the poller connect as the database owner (`DB_SUPERUSER`), which must be
SUPERUSER or hold BYPASSRLS: they handle every organization's creatives, and refuse to start
otherwise. It is SUPERUSER in `docker-compose.yaml`, in the QA run and in CI.

## Login

- `AUTH_MODE=standin` (only with `ENV_TYPE=local`): `POST /v1/session` checks `QA_LOGIN_USER` and
  `QA_LOGIN_PASSWORD` and returns an 8-hour token signed with `SESSION_SIGNING_KEY`, for the
  organization `STANDIN_ORG_ID`.
- `AUTH_MODE=clerk`: Clerk session tokens, verified against the instance's keys (fetched with
  `CLERK_SECRET_KEY`, at most every 10 minutes) and whose authorized party must be
  `CORS_ORIGIN`; the session's active organization maps to `organizations.external_org_id`.
  The frontend needs `VITE_AUTH_MODE=clerk` and `VITE_CLERK_PUBLISHABLE_KEY`.
- Under `ENV_TYPE=local` only, `Authorization: Bearer test-<external org id>-<user|admin|unauthorized>`
  acts as a test user: its creatives are tagged by the mock client
  (`orchestrator/mock_results.json`), and a creative named `FAIL_TAGGING_USER_REQUEST_ERROR` fails.

## Running it

`docker compose up --build` runs the database, Redis, a Temporal dev server, the migrations, the
backend, the worker and the poller. Set `QA_LOGIN_USER`, `QA_LOGIN_PASSWORD` and
`SESSION_SIGNING_KEY` first, and add the stand-in organization once the migrations ran:

```bash
docker compose exec db psql -U sandbox_user -d sandbox -c \
  "INSERT INTO organizations (id, name, external_org_id) VALUES ('00000000-0000-4000-8000-00000000a001', 'Local', 'local')"
```

Then run the frontend with `cd frontend && npm ci && npm run dev`.

<!-- CI first run: this branch exists only to run the checks once; its pull request is closed unmerged. -->
