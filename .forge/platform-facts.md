# Platform facts

## Runner image

`.forge/runner.Dockerfile` builds on `python:3.12-bookworm` (Debian 12, glibc 2.36). Every tool
comes from an image, so building it needs no egress:

| Tool | From | Used by |
| --- | --- | --- |
| Go 1.23 (`/usr/local/go/bin`) | `golang:1.23-bookworm` | `backend/`, `database/cmd/migrate`, `go-jsonschema` in `make generate` |
| Python 3.12 (`python3`) | the base | `orchestrator/`, `database/check_schema.py`, `datamodel-codegen` in `make generate` |
| Node 22, npm, npx | `node:22-bookworm-slim` | `frontend/`, the openapi-generator npx wrapper |
| Java 17 JRE (`JAVA_HOME=/opt/java/openjdk`) | `eclipse-temurin:17-jre` | the openapi-generator jar |
| `temporal` CLI | `temporalio/temporal:latest@sha256:b228dadf…`, the digest the Temporal service pins as `1.10.1` | `orchestrator/tests/test_workflow.py`, which skips all its tests when `temporal` is not on PATH |
| openapi-generator 7.28.0 jar (`/opt/openapi-generator/openapi-generator-cli-7.28.0.jar`) | `openapitools/openapi-generator-cli:v7.28.0` | `make generate` |

- The image has no `psql` and no `redis-cli`. SQL goes through psycopg from the `.venv` the
  gate creates, and QA watches the cache through the backend's `X-Cache` header.
- `GOFLAGS=-modcacherw` is set, so files in a shared `GOMODCACHE` can be deleted.
- `make generate` uses the npx wrapper, which looks for the jar at
  `.tools/openapi-generator/<version>.jar` and downloads it from Maven Central
  (`repo1.maven.org`) when it is missing. The gate's `codegen-jar` step copies the baked jar
  there first. If you bump the generator version in `openapitools.json`, bump the image tag, the
  jar's file name and that step in the same change. Otherwise the codegen check needs Maven
  Central on the egress list.
- At run time, the gate and the runs fetch dependencies from `proxy.golang.org` (Go modules,
  `go-jsonschema` and the checksum database through the proxy), `pypi.org` and
  `files.pythonhosted.org`, and `registry.npmjs.org` (the frontend and the npx wrapper).

## Services

`.forge/services.json` pins every image by tag and digest, so each run and QA round boots the
same stack. It also declares `loopbackHosts` `db`, `redis` and `temporal`: those compose host
names, in a value a run copies from `docker-compose.yaml`, reach the run's own services.

- **Postgres** (`postgres:16@sha256:ce811508…`): each run's scratch database, reached through `DATABASE_URL`.
  Its user must be a SUPERUSER, as in CI and `docker-compose.yaml`, for three reasons:
  - `db-roles` creates the `rls_user` role.
  - `rls-check` runs `SET ROLE rls_user`.
  - The worker and the poller refuse to start unless `DB_SUPERUSER` is SUPERUSER or has
    BYPASSRLS (`orchestrator/db.py check_owner_role`).

  No Postgres init scripts run. `database/init/00-roles.sql` must run before the migrations,
  which the gate's `db-roles` step and the QA setup do.
- **Redis** (`redis:7.0-alpine@sha256:c9d92d84…`, port 6379): sets `REDIS_HOST=127.0.0.1`, which turns on the
  backend's read-through cache. `REDIS_PORT` defaults to 6379.
- **Temporal** (`temporalio/temporal:1.10.1@sha256:b228dadf…`, port 7233): runs `temporal server start-dev --ip
  0.0.0.0 --headless` and sets `TEMPORAL_SERVER_ADDRESS=127.0.0.1:7233`. It is in-memory, and
  `start-dev` creates the `default` namespace the code connects to.
- **Browser** (`chromedp/headless-shell:159.0.8154.59@sha256:61b560ce…`, CDP on 9222): drives the frontend in QA.
- **Caches:** `GOCACHE`, `GOMODCACHE` and `PIP_CACHE_DIR`. npm's cache is Forge's own.
- **No Docker daemon:** no test starts a container (no Testcontainers, no compose in a test), so
  runs and gates are given none.

### Services against docker-compose.yaml

- **`temporal`: swapped.** Compose runs `temporalio/admin-tools:1.25.1-tctl-1.18.1-cli-1.1.0`
  with its entrypoint overridden to `temporal`. This declaration runs `temporalio/temporal`,
  whose own entrypoint is `temporal`, with the arguments `server start-dev --ip 0.0.0.0
  --headless`.
  - Why not admin-tools: its own entrypoint is `tini -- sleep infinity`, and a service
    declaration can only pass arguments to an image's entrypoint, not replace it.
  - Why the dev server is enough: it is the same single-process server compose already runs,
    and the code uses nothing beyond it. It registers no custom search attributes and runs no
    workflow list, count or visibility queries. It starts `TagCreativeWorkflow` by id with
    `REJECT_DUPLICATE` (`orchestrator/poller.py`), runs two activities under retry policies
    (`orchestrator/workflows.py`) and polls one task queue (`orchestrator/worker.py`).
  - `--headless` drops the web UI on port 8233, which no test or QA flow uses.
  - The CLI moves from compose's 1.1.0 to 1.10.1.
- **`db`: kept, on Forge's Postgres service.** It uses compose's `postgres:16` image, pinned by
  digest. A full
  Postgres is required: the code relies on row-level security with `ENABLE` and `FORCE`, a
  policy on `current_setting('app.organization_id')`, a non-superuser login role (`rls_user`)
  and transaction-local `set_config`. No embedded substitute provides these.
  - The `./database/init` mount into `docker-entrypoint-initdb.d` becomes an explicit step:
    `db-roles` in the gate, step 2 in QA.
- **`redis`: kept as is** (`redis:7.0-alpine`, pinned by digest). It is the backend's read-through cache, enabled
  by `REDIS_HOST`.
- **`migrate`: left out as a service.** It is a one-shot container
  (`golang:1.23-alpine`, `go run ./cmd/migrate up`). The runs do the same with
  `go -C database run ./cmd/migrate up` in the runner image.
- **`backend`, `worker`, `poller`: left out as services.** They are the code under change, so
  the runs build and start them from the checkout (see `.forge/qa.md`).
- **Added:** the browser, for QA's UI flows. The frontend is not in compose; the run builds it
  (`npm --prefix frontend run build`) and serves the build with `vite preview`.

## Secrets

- `.forge/run-secrets.json` declares `SESSION_SIGNING_KEY`, `QA_LOGIN_USER` and
  `QA_LOGIN_PASSWORD`. The backend's `LoadConfig` refuses to start under `AUTH_MODE=standin`
  (`backend/internal/app/config.go`) without all three, and the signing key must be at least 32
  characters.
- `.forge/qa-account.json` declares `QA_LOGIN_USER` and `QA_LOGIN_PASSWORD`, the stand-in login
  QA signs in with. The backend checks the form against those same variables, so the values QA
  is handed are the values it starts the backend with.
- Not declared: `CLERK_SECRET_KEY` and `VITE_CLERK_PUBLISHABLE_KEY`. They serve only
  `AUTH_MODE=clerk`, which no run or QA round uses, and the Clerk tests work offline against an
  in-process key server.
- The gate needs no secret. The Go tests build their own test-only login and signing key, and
  the database steps use the `DATABASE_URL` Forge provides.
- The `rls_user` password is a local development value set in `database/init/00-roles.sql`, not
  a secret. The gate never needs it: `rls-check` uses `SET ROLE rls_user`.

## Gate

`.forge/gate.json` runs what the four CI workflows run (`api`, `codegen`, `db-schema`,
`frontend`):

- **Codegen runs first.** `make generate` deletes and rewrites `backend/internal/models/`,
  `sdks/` and `orchestrator/models/`, so no other step can overlap it. The check then marks new
  files in those folders with `git add -N` and fails on any diff, as CI does. The check is
  limited to the generated folders.
- **Then three branches run side by side:**
  - `frontend-test`
  - `backend-test`
  - the Python chain: venv, `pytest`, then the database steps
- **`psql` becomes psycopg one-liners.** The database steps replace the `psql` calls of
  `db-schema.yml`.
- **`rls-check` uses `SET ROLE rls_user` instead of logging in as `rls_user`.** Row-level
  security and the revoked writes apply all the same.
- **The migrate steps set `PGSSLMODE=disable`.** golang-migrate's lib/pq defaults to
  `sslmode=require`, and the scratch Postgres serves no TLS.
- **Failed tests re-run per file for pytest only.** Its `FAILED <file>::…` and `ERROR <file>…`
  lines name the file. Go and Jest failures are not re-run per file.

## Run-time quirks

- `docker-compose.yaml` sets `CORS_ORIGIN=http://localhost:9000`, but Vite serves on its own
  default ports (5173 for `dev`, 4173 for `preview`), which the backend's CORS check refuses.
  Serve the frontend's build on port 9000
  (`npm --prefix frontend run preview -- --host 127.0.0.1 --port 9000 --strictPort`).
- The stand-in login's organization must exist as a row in `organizations`, with `id` =
  `STANDIN_ORG_ID` and `external_org_id` `local`, as the README states. Test tokens
  (`test-local-user`) resolve through `external_org_id`, so they act in that same organization.
- Only test users' creatives go to the mock tagger. Creatives added after the stand-in sign-in
  are not test users', so they go to `TAGGER_URL`. Compose sets it to `https://tagger.invalid`,
  so outside test mode they end `failed` after 3 attempts.
