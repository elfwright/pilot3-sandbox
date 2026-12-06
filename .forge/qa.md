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

## Secrets

Never print, echo or screenshot a secret's value. The secrets are `SESSION_SIGNING_KEY`,
`QA_LOGIN_USER` and `QA_LOGIN_PASSWORD` (`.forge/run-secrets.json`, `.forge/qa-account.json`),
and the database password in `DATABASE_URL` (`DB_SUPERUSER_PASSWORD` after step 4).

- Name a secret in a command only as its variable (`"$QA_LOGIN_USER"`). Run nothing that shows
  one: no `echo` or `printf` of it, no `env`, `printenv` or `set -x`, and no `cat` of a file
  holding one.
- In the browser, take no screenshot while a sign-in field holds a secret. Read the sign-in
  form's alert by its text in the page (its `role="alert"` element), and clear both fields
  before any screenshot of the form.
- A report that would show a secret names the variable instead.

## Bring the stack up

Run these from the repository root, in order. Each long-running process logs to its own file
under `/tmp`.

Every wait is bounded: `timeout` gives it at most 120 s. Where one runs out, its command prints
the last 100 lines of that part's log and fails: a failed Temporal connect logs about 30 retry
lines before its traceback, past 50 lines in all. Stop the round there and report those lines;
do not retry the wait with a longer limit.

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

3. Check that `rls_user`, the role the backend connects as, has neither SUPERUSER nor
   BYPASSRLS (`pg_roles.rolsuper`, `rolbypassrls`). Either one lets the backend read every
   organization's rows past row-level security, so flows 5 and 6 would prove nothing. If this
   command fails, stop the round and report its message.

   ```bash
   .venv/bin/python -c 'import os, sys, psycopg
   with psycopg.connect(os.environ["DATABASE_URL"]) as conn:
       row = conn.execute("SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = %s", (sys.argv[1],)).fetchone()
   if row is None:
       sys.exit(f"stop the round: the role {sys.argv[1]} does not exist")
   if row[0] or row[1]:
       sys.exit(f"stop the round: {sys.argv[1]} has rolsuper={row[0]} rolbypassrls={row[1]}")
   print(f"{sys.argv[1]}: rolsuper=False rolbypassrls=False")' rls_user
   ```

4. Export the database settings the backend and the worker read:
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

5. Start the worker and the poller, before the backend. They connect as the database owner and
   reach Temporal at `$TEMPORAL_SERVER_ADDRESS`. `TAGGER_URL` is the placeholder
   `docker-compose.yaml` uses: there is no real tagging service.

   ```bash
   ENV_TYPE=local TAGGER_URL=https://tagger.invalid .venv/bin/python -m orchestrator.worker > /tmp/worker.log 2>&1 &
   ENV_TYPE=local .venv/bin/python -m orchestrator.poller > /tmp/poller.log 2>&1 &
   timeout 120 sh -c 'until grep -q "worker polling task queue sandbox-task-queue" /tmp/worker.log; do sleep 1; done' \
     || { echo "worker: not polling within 120 s; last lines of /tmp/worker.log:"; tail -n 100 /tmp/worker.log; false; }
   timeout 120 sh -c 'until grep -q "poller started" /tmp/poller.log; do sleep 1; done' \
     || { echo "poller: not started within 120 s; last lines of /tmp/poller.log:"; tail -n 100 /tmp/poller.log; false; }
   ```

   The waits look for `worker polling task queue sandbox-task-queue` and `poller started`. If
   the logs say `DB_SUPERUSER must be SUPERUSER or hold BYPASSRLS`, the database user is wrong;
   that is not a defect in the change.

6. Start the backend. It is built first, so its wait covers starting, not compiling:

   ```bash
   go -C backend build -o /tmp/sandbox-server ./cmd/server
   ENV_TYPE=local AUTH_MODE=standin PORT=8082 CORS_ORIGIN=http://localhost:9000 \
   STANDIN_ORG_ID=00000000-0000-4000-8000-00000000a001 DB_USER=rls_user DB_PASSWORD="$RLS_PASSWORD" \
     /tmp/sandbox-server > /tmp/backend.log 2>&1 &
   timeout 120 sh -c 'until grep -q "msg=listening" /tmp/backend.log; do sleep 1; done' \
     || { echo "backend: no listening line within 120 s; last lines of /tmp/backend.log:"; tail -n 100 /tmp/backend.log; false; }
   grep "msg=listening" /tmp/backend.log
   ```

   - It reads `QA_LOGIN_USER`, `QA_LOGIN_PASSWORD`, `SESSION_SIGNING_KEY` and `REDIS_HOST` from
     the round's environment as they are.
   - The line must read `listening … auth_mode=standin env_type=local cache=true`.
     `cache=false` means `REDIS_HOST` is missing.

7. Serve the frontend from a production build on port 9000, not from Vite's dev server. That
   port matches `CORS_ORIGIN`; any other would be refused by the backend's CORS check. No
   `VITE_*` variable is set, so the build signs in with the stand-in form against
   `http://localhost:8082`, as `frontend/src/main.tsx` reads.

   ```bash
   npm --prefix frontend ci
   npm --prefix frontend run build
   npm --prefix frontend run preview -- --host 127.0.0.1 --port 9000 --strictPort > /tmp/frontend.log 2>&1 &
   timeout 120 sh -c 'until curl -fs -o /dev/null http://127.0.0.1:9000/; do sleep 1; done' \
     || { echo "frontend: not serving within 120 s; last lines of /tmp/frontend.log:"; tail -n 100 /tmp/frontend.log; false; }
   ```

8. Check `/healthz`:

   ```bash
   timeout 120 sh -c 'until curl -fs -o /dev/null http://localhost:8082/healthz; do sleep 1; done' \
     || { echo "backend: no /healthz within 120 s; last lines of /tmp/backend.log:"; tail -n 100 /tmp/backend.log; false; }
   curl -s http://localhost:8082/healthz
   ```

   It returns `{"status":"ok"}`.

## Flows

### 1. Health

`GET /healthz` needs no token and returns `{"status":"ok"}`.

### 2. Sign in (stand-in login; browser, Postgres)

1. Open `http://localhost:9000` in the browser. The "Sign in" form shows.
2. Submit `$QA_LOGIN_USER` with a wrong password. Expect the alert "Wrong username or password."
   Read it by its text in the page, not from a screenshot: the username field still holds
   `$QA_LOGIN_USER`. Clear both fields before any screenshot of the form.
3. Sign in with `$QA_LOGIN_USER` and `$QA_LOGIN_PASSWORD`, with no screenshot before submitting.
   Expect the "Creatives" page: the organization `local`'s list, or "No creatives yet." on a
   fresh database.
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

Only settled creatives (`tagged` or `failed`) are cached, and the first read of a settled
creative caches it for 60 s. So this flow adds a NEW creative and reads it only once it has
settled. Never use a creative flow 4 already read: its first read here can already be a `hit`.

1. Add a creative as `test-local-user`, and do not read it:

   ```bash
   id=$(curl -s -H "Authorization: Bearer test-local-user" -H "Content-Type: application/json" \
     -d '{"name":"Cache check banner"}' http://localhost:8082/v1/creatives \
     | .venv/bin/python -c 'import json, sys; print(json.load(sys.stdin)["id"])')
   echo "$id"
   ```

2. Wait until its workflow `tag-$id` has completed: the poller's `started tag-$id`, and the row
   `tagged`. Both come from the poller's log and the database, not the API, so nothing reads the
   creative before step 3:

   ```bash
   timeout 60 sh -c "until grep -q 'started tag-$id' /tmp/poller.log; do sleep 1; done" \
     || { echo "poller: no started tag-$id within 60 s; last lines of /tmp/poller.log:"; tail -n 100 /tmp/poller.log; false; }
   timeout 60 .venv/bin/python -c 'import os, sys, time, psycopg
   with psycopg.connect(os.environ["DATABASE_URL"], autocommit=True) as conn:
       while (status := conn.execute("SELECT status FROM creatives WHERE id = %s", (sys.argv[1],)).fetchone()[0]) == "pending":
           time.sleep(1)
   print(status)' "$id" \
     || { echo "creative $id: still pending after 60 s; last lines of /tmp/worker.log:"; tail -n 100 /tmp/worker.log; false; }
   ```

   It prints `tagged`.

3. Read it twice:

   ```bash
   curl -si -H "Authorization: Bearer test-local-user" http://localhost:8082/v1/creatives/$id
   ```

   1. The first read has `X-Cache: miss`.
   2. The second has `X-Cache: hit` and an identical body. This second read is served from
      Redis.

4. A creative still `pending` gives `X-Cache: miss` on every read.
5. Reading the cached creative `$id` with `test-qa-other-user` returns `404` with
   `X-Cache: miss`: a hit is served only to the owning organization.
6. Optional: after 60 s the entry expires, and the next read is a `miss` again.

The stand-in session token from flow 2 works here as well (`Bearer <sandbox.session value>`).

### 6. Organization isolation (Postgres row-level security), both ways

`qa-other` cannot see `local`'s creatives:

1. `GET /v1/creatives` with `test-qa-other-user` returns `[]`.
2. `GET /v1/creatives/<id>` with `test-qa-other-user`, for a `local` creative, returns `404`.

`local` cannot see `qa-other`'s creatives. Run this after steps 1 and 2, whose `[]` holds only
until `qa-other` has a creative:

3. Add a creative as `test-qa-other-user`, then look for it as `test-local-user`:

   ```bash
   other=$(curl -s -H "Authorization: Bearer test-qa-other-user" -H "Content-Type: application/json" \
     -d '{"name":"Other org banner"}' http://localhost:8082/v1/creatives \
     | .venv/bin/python -c 'import json, sys; print(json.load(sys.stdin)["id"])')
   curl -s -o /dev/null -w '%{http_code}\n' -H "Authorization: Bearer test-qa-other-user" http://localhost:8082/v1/creatives/$other
   curl -s -H "Authorization: Bearer test-local-user" http://localhost:8082/v1/creatives \
     | .venv/bin/python -c 'import json, sys; print(json.dumps([c for c in json.load(sys.stdin) if c["id"] == sys.argv[1]]))' "$other"
   curl -s -o /dev/null -w '%{http_code}\n' -H "Authorization: Bearer test-local-user" http://localhost:8082/v1/creatives/$other
   ```

   1. `test-qa-other-user` gets `200` on it, so the id is real.
   2. `test-local-user`'s list holds nothing for it: `[]`.
   3. `test-local-user` gets `404` on its id.

4. Back in the UI, signed in through the form, the list shows the test user's creatives from
   flow 4 too: both act in the organization `local`. It does not show `Other org banner`.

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
