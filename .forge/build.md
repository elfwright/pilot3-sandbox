# Build

Commands from the repository root (the gate runs the same):

| What | Command |
| --- | --- |
| Backend tests | `go -C backend test ./...` |
| Python env | `python3 -m venv .venv && .venv/bin/pip install -r orchestrator/requirements.txt -r orchestrator/requirements-dev.txt` |
| Orchestrator tests | `.venv/bin/python -m pytest` (one file: `.venv/bin/python -m pytest orchestrator/tests/test_tagger.py`) |
| Frontend | `npm --prefix frontend ci && npm --prefix frontend run test:ci` (`tsc --noEmit`, then Jest) |
| Regenerate | `install -D -m 0644 /opt/openapi-generator/openapi-generator-cli-7.28.0.jar .tools/openapi-generator/7.28.0.jar && make generate` |
| Migrations | `PGSSLMODE=disable go -C database run ./cmd/migrate up` (and `down`), against `DATABASE_URL` |
| Schema check | `.venv/bin/python database/check_schema.py` |

- **Regenerating:** after editing `api/openapi.yaml` or `schemas/`, run the regenerate command
  and commit the four generated folders with the change. Do not hand-edit them, and do not
  "fix" generated code to make a build pass: fix the contract.
- **The database must have the `rls_user` role before the first migration.** Run the gate's
  `db-roles` step, or the first command in `.forge/qa.md`'s step 2.
- **New migrations:**
  - Take the next free number after the integration branch's highest.
  - Write both `.up.sql` and `.down.sql`.
  - Run `up`, `check_schema.py`, then `down` and `up` again.
- **Backend tests:** extend the table tests in `backend/internal/app/*_test.go`.
  - Use `newTestServer(t, withCache)`, the `fakeStore`, and test tokens such as
    `test-org_qa_test-user`.
  - Never reach a real database, Redis or Clerk from a Go test.
- **Orchestrator tests:**
  - Hand `TagActivities` fakes from `orchestrator/tests/fakes.py`.
  - Test activities with `ActivityEnvironment`.
  - Test the workflow end to end in `test_workflow.py`, which starts a local Temporal dev server
    from the `temporal` CLI.
- **Frontend tests:** stub `fetch` with the `serve` helper in `App.test.tsx`. Query by role and
  label, as the existing tests do.
- **Running the whole stack:** see `.forge/qa.md`.
  - The backend needs `QA_LOGIN_USER`, `QA_LOGIN_PASSWORD` and `SESSION_SIGNING_KEY` from the
    environment.
  - Serve the frontend on port 9000, to match `CORS_ORIGIN`.
