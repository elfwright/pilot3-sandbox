# Plan

- **Name every layer the change crosses.** A feature here usually runs, in order:
  1. `api/openapi.yaml` or `schemas/`
  2. `make generate`
  3. a migration in `database/migrations/`
  4. `backend/internal/app` (store, handler)
  5. `orchestrator/` (activity, workflow, poller)
  6. `frontend/src`

  Plan the contract and the regeneration first: the generated Go models, the TypeScript client
  and the Pydantic models are what the later steps compile against.
- **A schema change is its own step.** It gets the next migration number plus a down migration.
  If the table has an `organization_id`, it also needs RLS `ENABLE` and `FORCE` and a policy.
  Say which role touches the table:
  - `rls_user`: the backend, within one organization
  - the owner: the worker and the poller, across organizations
- **Plan for migration-number conflicts.** Two changes in the same merge train can take the same
  number. The plan should say the number is taken from the integration branch at build time.
- **A change to creative status or tagging states its effect on three things:**
  - the cache's `Cacheable` rule (only settled creatives are cached)
  - the poller's `pending` query and its `creatives_pending_idx` index
  - `mark_failed`, which guarantees a creative never stays pending
- **Anything that reaches the tagging service** has to work through `MockTaggerClient` for test
  users, so QA and the tests can exercise it without the real service.
- **Workflow code changes:** Temporal replays them. Changing the steps of
  `TagCreativeWorkflow.run` while workflows are in flight needs `workflow.patched`, or a new
  workflow type. Say which.
