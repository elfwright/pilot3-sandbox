# Spec

- **API changes:** state each new or changed endpoint as `api/openapi.yaml` will hold it:
  - path and `operationId`
  - request and response schemas
  - every status code (`400`, `401`, `403`, `404`)

  The contract is the source of truth; the server, both SDKs and the frontend client are
  generated or checked against it.
- **Tenancy:** for any data a request reads or writes, state the tenancy rule.
  - Creatives are always scoped to the caller's organization by row-level security.
  - A creative of another organization answers `404`, not `403`.
  - `403` means a test token with the `unauthorized` role, or a Clerk session with no known
    active organization.
- **Auth modes:** state the behavior for each one the change touches.
  - `AUTH_MODE=standin` and the `test-<org>-<role>` tokens exist only under `ENV_TYPE=local`.
  - `AUTH_MODE=clerk` is the deployed login.
- **Statuses:** for a change to creative statuses or tagging, give the full state machine
  (`pending` → `tagged` | `failed`, today). Say which states are cached; only settled ones are
  today. Say what the mock tagger answers for test users, so QA can drive every branch.
- **Name limits:** creative names are trimmed and 1 to 200 characters. Keep limits in the
  contract, the database `CHECK`, the handler and the input's `maxLength` in agreement, and name
  each place the spec changes.
- **Configuration:** a new setting is named by its environment variable. Give its default and
  say whether the backend must refuse to start without it, as `LoadConfig` does for the
  stand-in login.
