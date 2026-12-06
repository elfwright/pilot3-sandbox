# Review

Check these, specific to this repository:

- **Tenancy**
  - Every creative query in the backend runs inside `PGStore.inOrg`. No handler takes an
    organization id from the request.
  - The backend never connects as the database owner.
  - New tables with `organization_id` `ENABLE` and `FORCE ROW LEVEL SECURITY` and have a policy.
  - New global tables revoke writes from `rls_user`.
- **Cache**
  - Entries keep their organization, and a hit is served only to it.
  - Only settled creatives are cached. A change that lets a cached creative change within its
    TTL must invalidate or bypass the cache.
- **Test mode**
  - Test tokens, the stand-in login and the mock tagger stay behind `ENV_TYPE=local`.
  - Nothing lets a request choose the mock tagger except a test user's `is_test_user` flag.
- **Secrets**
  - No value is committed, and no value is logged.
  - No fallback value appears in code: settings are read by name (`LoadConfig`, `owner_conninfo`).
  - Request logging stays free of headers and bodies.
- **Generated code**
  - Diffs under `backend/internal/models/`, `sdks/` or `orchestrator/models/` come with the
    matching change to `api/openapi.yaml` or `schemas/`, and nothing in them is hand-written.
  - The ignore files in `api/` control what gets generated.
- **Migrations**
  - Numbered after the integration branch's highest, with a working down migration.
  - Destructive changes (`DROP`, `RENAME`, `TRUNCATE`) are called out: the backend and the
    worker deploy separately from the schema.
- **Temporal**
  - `workflows.py` stays free of I/O imports.
  - Changing the workflow's steps uses `workflow.patched` or a new workflow type.
  - Activities that give up end with `mark_failed`.
  - Retryable versus non-retryable errors stay distinct: a refused request (a 4xx other than
    408 and 429, `TaggingRejected`) is not retried; 408, 429 and 5xx answers are.
- **Frontend**
  - The API base URL and auth mode come only from `VITE_*` variables.
  - Clerk's code stays lazily loaded, so the stand-in build never fetches it.
- **Formatting:** gofmt, ruff and prettier. The pre-commit hooks exist, but CI does not run
  them.
