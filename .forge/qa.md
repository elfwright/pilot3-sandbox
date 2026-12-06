# QA

The stack has five parts:

- the Go API on port 8082, on Postgres, with the Redis cache
- the Python worker and poller, which tag creatives through Temporal
- the React frontend on port 9000

Every declared service has a flow below:

- Postgres: flows 2–6
- Redis: flow 5
- Temporal: flow 4
- the browser: flows 2–4

## Bring the stack up

Run these from the repository root. Each long-running process logs to its own file under `/tmp`.

1. Create the Python environment:

   ```bash
   python3 -m venv .venv && .venv/bin/pip install -q -r orchestrator/requirements.txt -r orchestrator/requirements-dev.txt
   ```

2. Prepare the database:
   - create the `rls_user` role
   - apply the migrations
   - add the stand-in organization `local` and a second organization `qa-other`

   ```bash
   .venv/bin/python -c 'import os, sys, psycopg
   with psycopg.connect(os.environ["DATABASE_URL"], autocommit=True) as conn:
       conn.execute(open(sys.argv[1]).read())' database/init/00-roles.sql
   PGSSLMODE=disable go -C database run ./cmd/migrate up
   .venv/bin/python -c 'import os, psycopg
   with psycopg.connect(os.environ["DATABASE_URL"], autocommit=True) as conn:
       conn.execute("INSERT INTO organizations (id, name, external_org_id) VALUES (%s, %s, %s), (%s, %s, %s) ON CONFLICT DO NOTHING",
                    ("00000000-0000-4000-8000-00000000a001", "Local", "local", "00000000-0000-4000-8000-00000000a002", "Other", "qa-other"))'
   ```

3. Export the database settings the backend and the worker read:
   - `DB_HOST`, `DB_PORT`, `DB_NAME`, `DB_SUPERUSER` and `DB_SUPERUSER_PASSWORD` come from
     `DATABASE_URL`.
   - `RLS_PASSWORD` is the `rls_user` password set in `database/init/00-roles.sql`.

   ```bash
   eval "$(.venv/bin/python -c 'import os, shlex
   from psycopg.conninfo import conninfo_to_dict
   c = conninfo_to_dict(os.environ["DATABASE_URL"])
   for k, v in {"DB_HOST": c.get("host", "127.0.0.1"), "DB_PORT": c.get("port", "5432"), "DB_NAME": c.get("dbname", ""),
                "DB_SUPERUSER": c.get("user", ""), "DB_SUPERUSER_PASSWORD": c.get("password", "")}.items():
       print(f"export {k}={shlex.quote(v)}")')"
   export RLS_PASSWORD="$(sed -n "s/.*PASSWORD '\([^']*\)'.*/\1/p" database/init/00-roles.sql)"
   ```

4. Start the backend:

   ```bash
   ENV_TYPE=local AUTH_MODE=standin PORT=8082 CORS_ORIGIN=http://localhost:9000 \
   STANDIN_ORG_ID=00000000-0000-4000-8000-00000000a001 DB_USER=rls_user DB_PASSWORD="$RLS_PASSWORD" \
     go -C backend run ./cmd/server > /tmp/backend.log 2>&1 &
   ```

   - It reads `QA_LOGIN_USER`, `QA_LOGIN_PASSWORD`, `SESSION_SIGNING_KEY` and `REDIS_HOST` from
     the round's environment as they are.
   - Wait for the log line `listening … auth_mode=standin env_type=local cache=true`.
     `cache=false` means `REDIS_HOST` is missing.

5. Start the worker and the poller. They connect as the database owner and reach Temporal at
   `$TEMPORAL_SERVER_ADDRESS`. `TAGGER_URL` is the placeholder `docker-compose.yaml` uses: there
   is no real tagging service.

   ```bash
   ENV_TYPE=local TAGGER_URL=https://tagger.invalid .venv/bin/python -m orchestrator.worker > /tmp/worker.log 2>&1 &
   ENV_TYPE=local .venv/bin/python -m orchestrator.poller > /tmp/poller.log 2>&1 &
   ```

   Check that `worker polling task queue sandbox-task-queue` and `poller started` appear in their
   logs. If they say `DB_SUPERUSER must be SUPERUSER or hold BYPASSRLS`, the database user is
   wrong; that is not a defect in the change.

6. Start the frontend on port 9000. That port matches `CORS_ORIGIN`; Vite's default 5173 would be
   refused by the backend's CORS check.

   ```bash
   npm --prefix frontend ci
   npm --prefix frontend run dev -- --host 127.0.0.1 --port 9000 --strictPort > /tmp/frontend.log 2>&1 &
   ```

7. Check that `curl -s http://localhost:8082/healthz` returns `{"status":"ok"}`.

## Flows

### 1. Health

`GET /healthz` needs no token and returns `{"status":"ok"}`.

### 2. Sign in (stand-in login; browser, Postgres)

1. Open `http://localhost:9000` in the browser. The "Sign in" form shows.
2. Submit `$QA_LOGIN_USER` with a wrong password. Expect the alert "Wrong username or password."
3. Sign in with `$QA_LOGIN_USER` and `$QA_LOGIN_PASSWORD`. Expect the "Creatives" page: the
   organization `local`'s list, or "No creatives yet." on a fresh database.
4. Reload the page. You stay signed in: the token is in `sessionStorage` under
   `sandbox.session`.
5. Click "Sign out". The form returns and the token is gone.
6. Put a garbage token in `sandbox.session` and reload. The 401 sends you back to the form.

### 3. Add a creative as the signed-in user (browser, Postgres)

1. Type `  Spring launch banner ` and click "Add". The row appears at the top with the name
   trimmed and status `pending`.
2. Check that "Add" stays disabled for a blank or whitespace-only name, and that the input
   stops at 200 characters.
3. Over the API, a name longer than 200 characters returns `400`.

This creative is a signed-in user's, not a test user's, so it goes to the real tagging service
at `TAGGER_URL`. QA has none, so the row settles to `failed` after 3 attempts, within about a
minute. The status cell's tooltip shows `tagging failed after 3 attempts: …`. This is expected,
not a defect.

### 4. Tagging through Temporal with the mock tagger (test mode; browser, Postgres, Temporal)

The test-mode token is `test-local-user`. It is accepted only under `ENV_TYPE=local`, and it
acts as a test user of the organization `local`. That user's creatives go to the repository's
mock tagger (`orchestrator/mock_results.json`) instead of the real tagging service.

Use the token in the UI or over the API:

- **UI:** set `sessionStorage["sandbox.session"] = "test-local-user"` and reload.
- **API:** send it as `Authorization: Bearer test-local-user`.

Add each creative below. Each starts `pending` and settles within a few seconds; the list
refreshes every 3 s while anything is pending.

| Name | Settles as |
| --- | --- |
| `Spring launch banner` | `tagged`, tag `display-banner` |
| `Launch video` | `tagged`, tag `video` |
| `Plain text ad` | `tagged`, tag `general` |
| `FAIL_TAGGING_USER_REQUEST_ERROR` | `failed`, no retries, tooltip `mock tagger: user request error` |

Confirm the path in the logs:

- `/tmp/poller.log` shows `started tag-<id>` once per creative.
- `/tmp/worker.log` shows the failed one's `tagging … failed` warning.

Check the roles:

- `test-local-admin` behaves as `test-local-user`.
- `test-local-unauthorized` gets `403` on `GET /v1/creatives` and `POST /v1/creatives`.
- No token gets `401`.
- `test-nosuchorg-user` gets `401`.

### 5. Read-through cache (Redis)

Only settled creatives (`tagged` or `failed`) are cached. Pick one from flow 4 and read it twice:

```bash
curl -si -H "Authorization: Bearer test-local-user" http://localhost:8082/v1/creatives/<id>
```

1. The first read has `X-Cache: miss`.
2. The second has `X-Cache: hit` and an identical body. This second read is served from Redis.
3. A creative still `pending` gives `X-Cache: miss` on every read.
4. Reading the cached creative with `test-qa-other-user` returns `404` with `X-Cache: miss`: a
   hit is served only to the owning organization.
5. Optional: after 60 s the entry expires, and the next read is a `miss` again.

The stand-in session token from flow 2 works here as well (`Bearer <sandbox.session value>`).

### 6. Organization isolation (Postgres row-level security)

1. `GET /v1/creatives` with `test-qa-other-user` returns `[]`.
2. `GET /v1/creatives/<id>` with `test-qa-other-user`, for a `local` creative, returns `404`.
3. Back in the UI, signed in through the form, the list shows the test user's creatives from
   flow 4 too: both act in the organization `local`.

<!-- forge-composed: start. Forge writes this section from the survey's record of outside services, and a later survey pass replaces it. -->
## Signing in

Sign in for real, through the application's own sign-in, with the QA sign-in account the round is handed by its declared secrets' names. No flow signs in through a test mode, a test identity or a stand-in, save those named below.

Use the test mode only for a flow reaching one of these outside services, each of which the repository has a stand-in for, and switch it on only for that flow:
- Tagging service: an HTTP API the worker posts each creative to (POST <TAGGER_URL>/tag, JSON TagRequest in, TagResult out): MockTaggerClient in orchestrator/tagger.py, answering from orchestrator/mock_results.json and refusing a creative named FAIL_TAGGING_USER_REQUEST_ERROR; tests also use a local HTTP server fixture (tagging_service in orchestrator/tests/test_tagger.py) and DownTagger (orchestrator/tests/fakes.py), switched on by A creative added by a test user: a bearer token test-<external org id>-<user|admin>, accepted only under ENV_TYPE=local, stores the creative with is_test_user = true, and client_for(True, ...) hands it to the mock.
- Clerk hosted authentication (AUTH_MODE=clerk): the instance's key set fetched from Clerk's Backend API, and the Frontend API behind @clerk/react's sign-in and organization switcher: AUTH_MODE=standin: the backend's own username/password login (StandinSessions in backend/internal/app/auth.go, POST /v1/session) and the frontend's stand-in sign-in form (frontend/src/SignIn.tsx); tests replace ClerkVerifier.Fetch with an in-process key server (keyServer in backend/internal/app/clerk_test.go) and use fakeVerifier (backend/internal/app/auth_test.go), switched on by AUTH_MODE=standin (the backend's default) with ENV_TYPE=local on the backend, and VITE_AUTH_MODE unset or standin on the frontend.
- PostgreSQL database: organizations and creatives under row-level security (the backend as rls_user, the worker and poller as the database owner): In-memory fakes in unit tests only: fakeStore (backend/internal/app/server_test.go), FakeDB (orchestrator/tests/fakes.py), FakeConnection (orchestrator/tests/test_db.py), switched on by Test fixtures: newTestServer builds the server on fakeStore; test_db.py monkeypatches db._connect; the activity tests hand TagActivities FakeDB.load and FakeDB.save.
- Redis: the backend's read-through cache for GET /v1/creatives/{id} (key creative:<id>, 60 s TTL): miniredis, an in-process Redis (newTestServer in backend/internal/app/server_test.go, used by backend/internal/app/cache_test.go), switched on by newTestServer(t, true) in tests; at run time the cache is off unless REDIS_HOST is set.
- Temporal server: the poller starts TagCreativeWorkflow on task queue TASK_QUEUE (sandbox-task-queue), and the worker runs it and its activities: temporalio.testing.ActivityEnvironment, needing no server (orchestrator/tests/test_activities.py); a local dev server WorkflowEnvironment.start_local starts from the temporal CLI on PATH (orchestrator/tests/test_workflow.py); FakeClient (orchestrator/tests/test_poller.py), switched on by Test fixtures; test_workflow.py runs only where a temporal CLI is on PATH and is skipped otherwise.

Every other flow signs in and runs for real.
<!-- forge-composed: end -->
