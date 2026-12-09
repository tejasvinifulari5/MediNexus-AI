# MediNexus AI Technical Overview

MediNexus AI is a local, synthetic-data prototype for healthcare supply-chain
intelligence. It combines forecasting, inventory analysis, constrained
redistribution, human review records, disruption simulation and reproducible
evaluation. It is not a clinical system or an operational stock-control
platform.

## Architecture

```text
React + TypeScript + Vite
        │ JSON over HTTP
        ▼
FastAPI routes + Pydantic contracts
        │ SQLAlchemy services
        ▼
SQLite dataset and simulation records
```

The frontend uses React Router, Tailwind CSS, Lucide icons and Recharts. The
backend exposes versioned JSON APIs, validates requests and responses with
Pydantic, and uses SQLAlchemy models. The default local database is
`backend/data/medinexus.db`. Schema additions follow the existing
`create_all` convention with a small compatibility migration in
`backend/app/database.py`.

## Synthetic dataset

`backend/app/services/synthetic_data_generator.py` builds a fixed-seed
healthcare network with facility, medicine and supplier catalogs, daily
requested demand, batches, purchase orders, routes and movement history.
Dataset identity depends on seed, configuration, as-of date and generator
version. The current generator baseline is seed 42, generator 1.4.0,
10 facilities, 20 medicines, 5 suppliers, 90 historical days and as-of date
`2026-12-01`, with configuration-derived dataset ID
`synthetic-20a39982a91171d1`. The older generator 1.1.0 dataset
`synthetic-cbb0a795243c3f8d` is retained in historical reports and should not
be described as the current baseline.

All generated operational rows carry synthetic provenance. The generator
replaces only the matching deterministic dataset ID inside its target
database and validates the data in a transaction. The Demo Center's
restore endpoint adds stricter safeguards: it requires an explicitly enabled
isolated `medinexus-demo*.db` whose absolute path exactly matches the
server-configured `MEDINEXUS_DEMO_DATABASE_PATH`, and refuses to replace a
dataset with recorded proposal, CrisisLab or evaluation history. The endpoint
also requires a valid local operator token and explicit confirmation.

Analytics and simulation/evaluation reads resolve only datasets marked
synthetic. Creating persisted CrisisLab or evaluation runs requires a valid
local operator token. Read-only synthetic analytics remain unauthenticated;
the prototype must remain on localhost and must not be configured with
operational data.

## Forecasting methodology

The existing forecasting service provides naive, moving-average and
trend-adjusted moving-average baselines. Evaluation uses chronological
validation and test windows; it does not randomly split time-series data.
Demand is requested consumption. Stockout risk combines forecast demand with
usable inventory and confirmed, non-overdue inbound supply.

The short synthetic history limits model selection and any generalization
claim. Metrics and quantities remain separated by medicine and quantity unit.
For full definitions and assumptions, see `FORECASTING_METHODOLOGY.md` and
`EVALUATION_METHODOLOGY.md`.

## Inventory and expiry intelligence

Inventory positions distinguish physical on-hand, reserved, expired, usable,
confirmed inbound, and projected quantities. Expiry intelligence works at
batch level and applies the dataset's expiry-date convention. Estimated
wastage and rescue are simulation indicators; the prototype does not verify
real disposal or prevent real waste.

## Global resource optimization

The existing optimizer compares do-nothing, greedy and global MILP allocation.
Its candidate and constraint logic uses projected shortages, donor
safety-stock surplus, batch availability/validity and route capacity. The
optimizer is reused by stock rescue, transfer proposal generation, readiness
checks and evaluation; the production algorithm is not changed by the Demo
Center.

Optimizer output is a recommendation. Quantities are not reserved and no
transfer execution, transport booking, procurement action or inventory
movement is performed. Route capacity and modeled transport costs are
synthetic planning assumptions, not physical/currency guarantees.

## Crisis simulation

CrisisLab applies supported demand, supplier, route, facility or batch
disruptions to an isolated snapshot, then compares strategies. User-requested
simulations can be persisted for later retrieval. The readiness probe calls
the same service with persistence disabled, so checking readiness does not
create a CrisisLab run. Simulations do not update operational tables.

The model is a deterministic single-period planning estimate. It does not
simulate daily depletion or a time-to-recovery trajectory.

## Decision intelligence

The decision assistant uses deterministic intent routing and an allowlist of
existing analytical services. It returns evidence-linked explanations and
requires human review for actions. No LLM provider is configured; it does not
execute inventory, purchase, or transfer actions.

## Human approval workflow

Transfer proposals are generated from optimizer-selected transfers and retain
the source recommendation and snapshot. Operators may approve or reject
pending proposals with a reason; transitions are validated and recorded in
the audit history. Proposal writes require one of two server-configured local
bearer tokens, mapped to `operator-01` (`reviewer`) or `supervisor-01`
(`supervisor`). The client cannot choose the audit identity or role. The
token remains in page memory only in the frontend.

An approval records a decision only. It never authorizes or executes physical
medicine movement and does not change inventory quantities, inventory
movements, purchase orders, or physical stock. Local token auth is a prototype
gate, not enterprise SSO or a full identity-management/RBAC system; see
`TRANSFER_APPROVAL_WORKFLOW.md`.

## Evaluation system

Evaluation runs are stored separately from operational inventory rows. The
suite measures chronological forecasting holdouts, compares redistribution
strategies on an identical snapshot, and runs supported CrisisLab scenarios.
Dataset provenance, configuration, solver status, errors and results are
retained with each evaluation record.

The optimizer does not currently expose a safe isolated constraint-toggle
mode, so relaxed-constraint ablations are reported as unsupported rather than
invented. See `EVALUATION_METHODOLOGY.md` for metrics, procedures, measured
example results and limitations.

## Health and readiness

`GET /health` verifies that the API endpoint responds, executes a database
query, and reports available dataset provenance. `GET /api/v1/readiness`
performs live forecasting, optimizer, non-persisting CrisisLab and evaluation
probes. Each check is reported separately with status, detail and elapsed
time. A failed or untested component is not labeled healthy.

## Limitations

- All included demand, facilities, medicines, routes, inventory and costs are
  synthetic and illustrative.
- No clinical validation, healthcare deployment, real-world impact or
  statistically significant result is claimed.
- A 90-day history is short for robust forecasting conclusions.
- Supplier behavior, physical logistics, cold-chain, licensing, geography,
  human workflow and operational context are simplified or absent.
- Local token authentication is prototype-level; there is no enterprise SSO,
  account administration, token rotation service, or production-grade RBAC.
- Human approval is recording only; physical transfer execution is out of
  scope.
- Evaluation is one synthetic benchmark environment, not evidence of
  generalization. Several optimizer ablations cannot be run safely yet.
