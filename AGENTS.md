# AGENTS.md

A small creatives service. A user adds a creative, and a background Temporal workflow tags it.
`README.md` describes each part; this file covers what to keep in mind while changing it.

## Layout

| Path | What | Check |
| --- | --- | --- |
| `backend/` | Go 1.23 HTTP API (`cmd/server`, `internal/app`) | `go -C backend test ./...` |
| `database/` | golang-migrate migrations, the `rls_user` role (`init/`), `check_schema.py`, `rls_check.sql` | the gate's `db-*`, `migrate-*`, `check-schema` and `rls-check` steps |
| `orchestrator/` | Python 3.12 Temporal worker and poller | `.venv/bin/python -m pytest` from the root (`pytest.ini`) |
| `frontend/` | React 19 + Vite, Jest tests | `npm --prefix frontend ci && npm --prefix frontend run test:ci` |
| `api/openapi.yaml`, `schemas/` | the API contract and the tagging JSON schemas | `make generate` produces no diff |

The merge gate (`.forge/gate.json`) runs all of these, as the four workflows in
`.github/workflows/` do.

## Generated code: never edit it by hand

- `make generate` rewrites four folders from `api/openapi.yaml` and `schemas/*.json`:
  - `backend/internal/models/`
  - `sdks/python/`
  - `sdks/typescript/`
  - `orchestrator/models/`
- After changing the contract or a schema, run it and commit what it writes in the same change.
  The codegen check fails on any diff, newly generated files included.
- It needs Java 17+, Go, Python 3, Node and make. It installs its pinned tools under `.tools/`,
  which is gitignored.
- The frontend imports the TypeScript client from `../sdks/typescript`, and `tsc` checks that
  folder too.
- What each generator emits is controlled by `api/*.openapi-generator-ignore`. The backend gets
  models only.

## Database

- **Migration files:** each one is a `database/migrations/NNNNNN_name.up.sql` file plus its
  `.down.sql`.
  - Take the next number on the integration branch. Renumber yours if another change lands that
    number first.
  - Every down migration must undo its up exactly: the gate runs `up` and then `down`.
- **Row-level security:** any table with an `organization_id` must `ENABLE` and `FORCE ROW LEVEL
  SECURITY` and have a policy on
  `NULLIF(current_setting('app.organization_id', true), '')::uuid`. `check_schema.py` fails
  otherwise.
- **Global tables** such as `organizations`: their migration must
  `REVOKE INSERT, UPDATE, DELETE … FROM rls_user`. `init/00-roles.sql` grants writes on every
  new table by default.
- **Database roles:**
  - The backend connects as `rls_user`. It sets `app.organization_id` per transaction only,
    through `PGStore.inOrg`.
  - The worker and the poller connect as the owner (`DB_SUPERUSER`, SUPERUSER or BYPASSRLS) on
    purpose.
  - Never give the backend the owner's connection.

## Auth and test mode

- **`AUTH_MODE=standin`** (the default) is allowed only with `ENV_TYPE=local`.
  `POST /v1/session` checks `QA_LOGIN_USER` and `QA_LOGIN_PASSWORD` and signs an 8-hour HMAC
  token with `SESSION_SIGNING_KEY`, for `STANDIN_ORG_ID`.
- **`AUTH_MODE=clerk`** verifies Clerk session tokens against the instance's key set, using
  `CLERK_SECRET_KEY`. The token's `azp` must equal `CORS_ORIGIN`.
- **Test tokens:** `Bearer test-<external org id>-<user|admin|unauthorized>` is accepted only
  under `ENV_TYPE=local`.
  - The token's creatives get `is_test_user = true`, and their tagging goes to
    `MockTaggerClient` (`orchestrator/mock_results.json`).
  - A creative named `FAIL_TAGGING_USER_REQUEST_ERROR` fails on purpose.
  - Keep these behind `ENV_TYPE=local`.
- **Secrets are read only from the environment, by name.** Never commit a value, and never add a
  fallback value in code. Tests build their own throwaway values, as `newSessions` and
  `standinEnv` do.

## Behaviors worth preserving

- **Cache:** `GET /v1/creatives/{id}` reads through Redis (`creative:<id>`, 60 s TTL). Only
  settled creatives (`tagged`, `failed`) are cached. A hit is served only to the organization
  stored with it. Without `REDIS_HOST`, there is no cache and no `X-Cache` header.
- **Poller:** it starts workflow `tag-<creative id>` with `REJECT_DUPLICATE`, so each creative
  is tagged once.
- **Workflow:** a failure ends in `mark_failed`, which retries until it is written. A creative
  never stays `pending`.
- **Temporal sandbox:** `orchestrator/workflows.py` must not import the database driver or any
  I/O module, because Temporal replays workflow code in a sandbox. Activities live in
  `activities.py`.
- **Logging:** the backend logs method, path, status and duration, never headers or bodies.
- **Login checks:** the stand-in login compares digests in constant time. Keep it that way.

## Tests

- **Go:** the tests run offline on in-memory fakes:
  - `fakeStore` and `fakeOrgs` in place of Postgres
  - `miniredis` in place of Redis
  - an in-process key server in place of Clerk

  Add cases to the existing table-driven tests.
- **Python:** `pytest` from the root, with `asyncio_mode = auto`.
  - Fakes are in `orchestrator/tests/fakes.py`.
  - `test_workflow.py` needs the `temporal` CLI on PATH and is skipped without it. The runner
    image has it.
- **Frontend:** Jest + Testing Library. `fetch` is stubbed per test (`serve` in
  `App.test.tsx`).

## Style

The pre-commit hooks run gofmt, ruff and prettier (on `frontend/`) and skip the generated
folders. CI does not run them, so format what you touch.
