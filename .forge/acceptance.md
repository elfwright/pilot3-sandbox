# Acceptance

A change is accepted when all of these hold:

- **The gate passes, and a change to the contract or schemas passes its codegen steps.** The
  gate covers codegen, the frontend, the backend, the orchestrator and the database. A change to
  `api/openapi.yaml` or `schemas/` must pass `codegen-diff`, which proves its generated folders
  were regenerated and committed.
- **A change that adds a migration passes the database steps.** `check-schema` must pass, and
  `rls-check` must still prove that one organization can neither read nor write another's
  creatives. The down migration must run, which the `migrate-down` step proves.
- **Behavior the change touches is shown in the running stack, by the flows in `.forge/qa.md`:**
  - **Sign-in and the creatives page:** through the browser.
  - **Tagging:** a test user's creative settles `tagged` with the mock's tag, and a
    `FAIL_TAGGING_USER_REQUEST_ERROR` creative settles `failed`.
  - **Cache:** a settled creative read twice is a `miss`, then a `hit`.
  - **Isolation:** another organization gets `404`.
- **No secret value is committed.** New settings are documented by name in `README.md`, and in
  `docker-compose.yaml` when the stack needs them.

<!-- forge-composed: start. Forge writes this section from the survey's record of outside services, and a later survey pass replaces it. -->
## Checks after deploy

Once the change is live, check each of these outside services as deployed:
- Tagging service: an HTTP API the worker posts each creative to (POST <TAGGER_URL>/tag, JSON TagRequest in, TagResult out): where the change alters what it does, check that the deployed service does what the change says (its definition lives in schemas/tag_request.json and schemas/tag_result.json (request and response JSON schemas; orchestrator/models/ is generated from them)).
- PostgreSQL database: organizations and creatives under row-level security (the backend as rls_user, the worker and poller as the database owner): where the change alters what it does, check that the deployed service does what the change says (its definition lives in database/migrations/ (schema) and database/init/00-roles.sql (the rls_user role)).
- Temporal server: the poller starts TagCreativeWorkflow on task queue TASK_QUEUE (sandbox-task-queue), and the worker runs it and its activities: where the change alters what it does, check that the deployed service does what the change says (its definition lives in orchestrator/workflows.py TagCreativeWorkflow and orchestrator/activities.py TagActivities (the workflow and activities the repository registers)).
<!-- forge-composed: end -->
