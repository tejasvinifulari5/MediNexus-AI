# Transfer Approval Workflow

## Purpose and safety boundary

This module stores operator review decisions about transfer proposals selected by the existing global resource optimizer. It is an auditable planning workflow only: approval does not execute a physical medicine transfer, reserve inventory, create a transfer order, or change batches, purchase orders, or inventory movements.

The optimizer remains the source of every proposed quantity. The API accepts a dataset identifier and a review reason, never a client-supplied transfer quantity, operator identity, or role. The server maps a bearer token to the audit identity. Optimizer failure is returned as a conflict and does not create proposals.

## Proposal generation

`POST /api/v1/transfers/proposals/generate` calls `get_transfer_optimization` and persists the optimizer response plus one proposal per selected transfer. It records the dataset ID, optimizer response and result hash, source snapshot hash, recommendation snapshot, batch expiry date, generated timestamp, and operator identity resolved from the bearer token.

The optimizer run identifier is a deterministic hash of the dataset ID, input snapshot hash, and complete optimizer response. Repeating generation against the same optimizer run returns the existing records. A database uniqueness constraint also prevents duplicate recommendations within a run. A `no_eligible_candidates` result is retained as a run with no proposals; solver failure and infeasible results are not persisted as successful runs.

Proposal generation does not reserve stock. The batch expiry date is read from the dataset batch selected by the optimizer and saved alongside the original recommendation.

## States and transitions

| Current state | Allowed transition | Trigger |
|---|---|---|
| `pending_review` | `approved` | Operator approval with a required note and current source snapshot |
| `pending_review` | `rejected` | Operator rejection with a required note and current source snapshot |
| `pending_review` | `stale` | Review-time source snapshot mismatch, or a later optimizer run with changed source data |
| `pending_review` | `superseded` | A later optimizer result differs while its source snapshot is unchanged |
| `approved`, `rejected`, `stale`, `superseded` | None | Terminal states; no re-review or reversal endpoint exists |

Review attempts on a non-pending proposal return HTTP 409. Both approval and rejection perform the stale check; stale proposals cannot be processed as current. On mismatch, the API commits the stale state and audit event before returning HTTP 409.

## Source snapshot and stale detection

The workflow computes a SHA-256 fingerprint over canonical, primary-key-ordered rows from the following existing tables, including all columns:

- `dataset_metadata` (including `generated_at`, which changes when a deterministic dataset is regenerated)
- `facilities`, `medicines`, `suppliers`, and `supplier_medicine`
- `daily_consumption`
- `inventory_batches` (including on-hand, reserved, and expiry values)
- `purchase_orders`
- `transport_routes`

The generator is read-only during optimization. Generation fingerprints the inputs before and after the optimizer call and refuses to save if they differ. Approval and rejection compare the current fingerprint with the proposal's recorded fingerprint and check again after beginning the state update. A missing dataset also makes a pending proposal stale.

`inventory_movements` is not part of this fingerprint because the optimizer consumes current batch quantities, not the movement ledger. The current model is conservative: changes to any listed table make all pending proposals for that dataset stale, even if a changed row would not affect a particular transfer. Reads do not proactively rewrite stale statuses; a new generation or attempted review detects and records the change. These checks are appropriate for the local SQLite prototype but do not provide production-grade distributed locking or multi-tenant concurrency control.

## Persistence and audit

Three additive tables hold the workflow:

- `transfer_proposal_runs`: complete optimizer response JSON, run ID, dataset/snapshot/result hashes, solver status, and generation actor/time.
- `transfer_proposals`: immutable recommendation snapshot, expiry date, source fingerprint, optimizer run reference, and current review status.
- `transfer_proposal_audits`: append-only application events for generation and status changes, with previous/new status, operator identifier, timestamp, dataset/run references, and reason.

The run, proposal, and audit records intentionally do not cascade from source dataset deletion. This preserves the saved evidence if a deterministic dataset is regenerated or removed. Internal foreign keys and uniqueness constraints keep proposal and audit references coherent. Schema setup uses the existing SQLAlchemy `create_all` approach, so these new tables are added without altering existing operational tables; no data migration is required.

The application exposes only audit-history reads and inserts audit events as part of proposal transactions; it has no API for editing or deleting history. A privileged operator with direct database access could still alter SQLite records, so this is not tamper-proof storage.
Review status changes use a conditional database update from `pending_review` and save the audit event in the same transaction. Competing review requests cannot both win, and a failure to persist the audit event rolls back the status change.

## API

- `GET /api/v1/transfers/operator` — validate the bearer token and return its server-mapped identity and role.
- `POST /api/v1/transfers/proposals/generate` — run the optimizer and create/retrieve its proposals.
- `GET /api/v1/transfers/proposals?dataset_id=...&status=...` — list proposals, optionally filtered by state.
- `GET /api/v1/transfers/proposals/{proposal_id}` — return the proposal and its saved optimizer run.
- `POST /api/v1/transfers/proposals/{proposal_id}/approve` — record an approval decision.
- `POST /api/v1/transfers/proposals/{proposal_id}/reject` — record a rejection decision.
- `GET /api/v1/transfers/proposals/{proposal_id}/audit` — retrieve chronological audit events.

Proposal generation, proposal list/detail/audit reads, approval, and rejection require a valid `Authorization: Bearer <token>` header. Persisted CrisisLab and evaluation run creation also require this local operator token. Approval and rejection require a non-empty `reason`; request bodies do not accept an operator identifier or role. Missing/invalid credentials return HTTP 401 when authentication is configured; missing or insecure authentication configuration fails closed with HTTP 503. Invalid UUIDs or request bodies return HTTP 422, unknown IDs return HTTP 404, and invalid state transitions or stale review attempts return HTTP 409.

## Local bearer-token configuration

Set these distinct high-entropy values in the backend process environment:

- `MEDINEXUS_OPERATOR_01_TOKEN` maps to identity `operator-01`, role `reviewer`.
- `MEDINEXUS_SUPERVISOR_01_TOKEN` maps to identity `supervisor-01`, role `supervisor`.

Both tokens must be at least 32 ASCII characters, contain no whitespace, and differ. Generate random values with `py -3.12 -c "import secrets; print(secrets.token_urlsafe(32))"` and store/configure them outside source control. `.env.example` contains blank placeholders only and is not auto-loaded. If either token is missing or invalid, or the values are reused, protected writes fail closed with HTTP 503. Missing or invalid client credentials return HTTP 401. The token is sent only in the `Authorization` header and is not returned by the API.

The browser resolves the identity through `/api/v1/transfers/operator` and keeps the entered token in component memory only; it is not persisted to local or session storage. The server derives the audit identifier and role from its fixed token mapping. Both identities may generate proposals and approve/reject pending proposals. The supervisor role has no override or reversal capability; existing terminal-state and stale-proposal protections still apply.

The optional `POST /api/v1/demo/restore-baseline` endpoint also requires a valid local bearer token. It remains disabled unless `MEDINEXUS_DEMO_MODE` is explicitly enabled, the backend uses SQLite, and the database's absolute path exactly matches the server-configured `MEDINEXUS_DEMO_DATABASE_PATH`. The path must identify a dedicated `medinexus-demo*.db` file and cannot be the default operational database. Explicit confirmation and protected-history safeguards still apply. Do not enable it on a public service unless that service is deliberately configured as an isolated demo environment.

Analytics endpoints, read-only optimization, decision intelligence, health, and readiness are not generally authenticated. They resolve or report only datasets marked synthetic; run-detail endpoints also verify synthetic provenance. Creating persisted CrisisLab or evaluation runs requires a valid local bearer token. Keep this prototype on localhost: synthetic-only filtering is a data boundary, not general API authentication, rate limiting, or production multi-tenant isolation.

This is a prototype local bearer-token gate, not enterprise SSO, multi-user account management, token rotation/revocation tooling, or a full RBAC system. It does not provide TLS; use only on localhost or behind a trusted HTTPS deployment. Do not treat the workflow as production identity infrastructure.

## Example review

1. A configured operator supplies a bearer token; the backend resolves the identity and requests proposal generation.
2. The backend runs the existing global optimizer and saves its selected transfers and full result.
3. An operator opens a proposal and checks its donor/receiver, batch, expiry, route, optimizer evidence, assumptions, and limitations.
4. The operator submits an approve or reject decision with a reason and bearer token. The backend derives the audit identity, rechecks source freshness, and records the transition and audit event transactionally.
5. The UI refreshes the proposal and audit history. No physical movement or inventory mutation occurs.

All current generated records are synthetic. The optimizer, freshness heuristic, and workflow have not been clinically or operationally validated.
