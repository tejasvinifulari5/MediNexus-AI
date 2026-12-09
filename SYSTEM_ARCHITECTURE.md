# MediNexus AI — System Architecture

## Architecture principles

- Keep forecasting, inventory/expiry calculations, optimization, simulation, and explanation as separate backend modules.
- Treat the database and deterministic analytical outputs as the source of truth. No LLM provider is configured; any future integration must not create or authorize actions.
- Make synthetic data and scenario assumptions explicit, versioned where practical, and reproducible with a fixed seed.
- Keep recommendations advisory and auditable. Transfers require explicit human approval outside the automated planning calculation.

## Components and responsibilities

### Frontend — React, Vite, Tailwind CSS, Recharts

- **Dashboard:** portfolio-level risk, upcoming expiry, and procurement indicators calculated from API responses.
- **Facility/medicine views:** stock, forecast, risk drivers, and batch-level FEFO information.
- **Transfer planner:** proposed donor/receiver quantities, feasible routes, constraints, and review status.
- **Transfer approvals:** human review of optimizer-selected recommendations with saved evidence and an audit timeline; decisions never dispatch stock.
- **Evaluation Lab:** reproducible chronological forecast comparisons, the existing three-strategy optimizer benchmark, and CrisisLab disruption runs; unsupported ablations are not presented as measured.
- **Procurement view:** quantity estimate and the forecast, lead-time, safety-stock, and inbound assumptions behind it.
- **CrisisLab:** scenario controls and comparable outcomes for the three policies.
- **Decision explanation panel:** displays evidence and provenance returned by the backend, including limitations.

The browser does not independently invent or hardcode analytical metrics. Visualizations use returned data and identify synthetic records.

### Backend — Python and FastAPI

- **API layer:** request validation, response schemas, orchestration, and clear errors.
- **Data access:** SQLAlchemy models and sessions over SQLite for generated source records and user-reviewed proposals/scenario runs. A separate repository abstraction is not currently implemented.
- **Forecasting module:** demand aggregation, baseline forecasts, uncertainty/quality indicators, and stockout estimates.
- **Expiry module:** usable-stock calculations by batch, FEFO ordering, and at-risk quantity estimates.
- **Procurement module:** lead-time demand and order-quantity calculation.
- **Optimization module:** feasible transfer proposals under stock, expiry, time, and capacity constraints.
- **Simulation module:** applies scenario shocks and evaluates each policy against the same starting state and exogenous inputs.
- **Evaluation module:** orchestrates existing analytics for synthetic datasets, records provenance/configuration/results separately, and does not change operational inventory records.
- **Decision explanation module:** converts actual module outputs into structured evidence and optional natural-language text.

### Storage and analytics

- **SQLite and SQLAlchemy:** normalized local prototype persistence; application services use SQLAlchemy models and sessions directly.
- **Python standard library:** deterministic synthetic data generation, validation, time-series windows, and metric aggregation.
- **SciPy and NumPy:** the existing optimizer uses `scipy.optimize.milp` with NumPy arrays for integer-quantity allocation. The forecasting methods are transparent deterministic baselines; scikit-learn is not used.
- **Recharts:** frontend charting; not an analytics or calculation layer.

## Data flow

1. A fixed-seed generator creates facilities, medicines, suppliers, routes, batch inventory, and roughly 90 days of daily consumption. Records carry a synthetic-data indicator.
2. The API validates the generated/imported records and persists them in SQLite.
3. A dashboard request loads the relevant data through SQLAlchemy-backed services and calls deterministic analytics modules.
4. Forecast and inventory outputs feed risk, expiry, procurement, and transfer calculations. Each response includes its relevant assumptions and source identifiers.
5. The frontend renders returned metrics and explanations. A user may review a transfer proposal; creation of a proposal is not approval or dispatch.
6. CrisisLab creates a scenario from a reproducible baseline, runs all selected policies with shared demand/route/disruption inputs, and returns outcomes plus scenario assumptions.
7. The Evaluation Lab compares existing service outputs on fixed, unit-separated synthetic snapshots and stores evaluation results separately from operational records.

## Implemented API surface

Use JSON over same-origin HTTP in development (Vite proxy to FastAPI), with typed request/response models and explicit units. Version the API under `/api/v1`.

| Endpoint | Responsibility |
|---|---|
| Frontend overview | Aggregates current results from the existing stockout, inventory, expiry, and optimizer APIs; there is no separate summary endpoint |
| `/health`, `/api/v1/readiness` | API, database, dataset, and live service health checks |
| `GET /api/v1/forecasts`, `/api/v1/stockout-risks` | Forecast and stockout intelligence |
| `GET /api/v1/inventory-positions`, `/api/v1/expiry-intelligence` | Inventory positions and batch expiry intelligence |
| `GET /api/v1/transfers/eligibility`, `POST /api/v1/transfers/optimize` | Transfer eligibility and global optimization |
| `/api/v1/transfers/proposals/...` | Generate, list, inspect, review, and audit transfer proposals |
| `GET /api/v1/procurement/recommendations` | Procurement recommendations |
| `/api/v1/crisis-lab/runs...` | Run and retrieve isolated disruption simulations |
| `POST /api/v1/decision-intelligence/ask` | Deterministic evidence-linked decision support |
| `/api/v1/evaluations/runs...` | Run, list, and inspect forecasting, optimization, ablation, and CrisisLab evaluation results |
| `POST /api/v1/demo/restore-baseline` | Authenticated restore of a confirmed deterministic baseline only in an explicitly enabled eligible isolated demo database |

## Prediction architecture

- The existing forecasting service compares naive, seven-day moving-average, and trend-adjusted moving-average baselines on chronological windows. No learned forecasting model is configured.
- Forecast at facility–medicine–day granularity with a stated horizon. Report the method, forecast window, and available history.
- Calculate days of stock from usable quantities and forecast consumption, handling zero/near-zero demand explicitly rather than dividing by zero.
- Estimate a stockout date by consuming forecast demand against available usable stock and clearly state assumptions about inbound orders and unmet demand.
- Use configurable, documented risk thresholds. Treat them as operational heuristics, not clinically validated thresholds.
- With only 90 synthetic days, do not claim reliable seasonality or calibrated prediction intervals. Surface data sufficiency and uncertainty limitations.

## Optimization architecture

For each medicine and planning window, construct candidate donor-to-receiver transfers. Exclude candidates that fail route availability/time, receiving need, donor safety stock, batch expiry by arrival/use, or transport capacity. A small mixed-integer linear model can select integer quantities while prioritizing shortage reduction and then accounting for transport cost and expiry risk. Persist the recommendation inputs, objective components, and solver status for auditability.

The optimizer proposes quantities only. It must not change inventory balances, approve transfers, or imply that a route is booked. If the solver fails or returns no feasible plan, report that state explicitly; do not silently substitute an unvalidated plan.

### Transfer approval and stale-proposal protection

The review workflow stores the complete optimizer response, recommendation snapshot, source-data fingerprint, and append-only status events in separate additive tables. Proposal generation and review require a server-configured local bearer token; the backend maps it to a fixed operator identity and role. Pending proposals may be approved or rejected only while the current dataset fingerprint matches the recorded optimizer inputs. This is prototype authentication, not enterprise SSO or production RBAC. Approval is not physical transfer execution and does not change inventory, movement, or purchase-order records. See [Transfer Approval Workflow](./TRANSFER_APPROVAL_WORKFLOW.md) for token configuration, fingerprint inputs, status rules, API, and limitations.

## Simulation architecture

CrisisLab loads a database-backed baseline into an isolated in-memory snapshot. Disruption configuration changes only snapshot copies of demand, open-order ETAs, route availability, batch expiry, and facility availability. It recalculates eligibility and runs greedy/MILP strategies against the same snapshot. SQLite simulation-run records store request and response JSON only; they do not alter operational inventory or purchase records.

- Define a scenario as a baseline dataset plus explicit demand multiplier/time window, supplier delay, route closures/capacity changes, batch expiry timing, and/or facility disruption.
- Use the same initial inventory and generated shocks for all three strategies in a run.
- **No intervention:** normal replenishment assumptions, no inter-facility transfers.
- **Greedy/nearest:** select eligible nearby donor stock using a documented nearest-first rule; apply the same hard safety, expiry, route, and capacity constraints as applicable.
- **Constraint-aware:** optimize feasible transfers across candidates using the selected objective.
- The current CrisisLab applies supported disruptions to an isolated snapshot and compares strategy outcomes. It does not simulate daily inventory depletion or a time-to-recovery trajectory.
- Report unmet units, expired units, transport cost, and service level (fulfilled demand / requested demand; define zero-demand handling). Include a metric definition and scenario inputs with each result.
- Make runs reproducible with a seed and persist the scenario configuration. Do not compare policies on independently sampled demand.

## AI decision intelligence and safety

The current assistant uses deterministic keyword routing and an allowlist of existing analytical services; no LLM provider or API key is configured. Responses include source-linked evidence, tool statuses, explicit limitations, and human-review-only actions. The assistant does not execute operational changes. See [AI Decision Intelligence](./AI_DECISION_INTELLIGENCE.md) for the request flow, registered tools, fallback behavior, and verified examples. Any future LLM must use structured tool calling over these same allowlisted services and must not alter calculations, invent quantities, or approve transfers.

## Mermaid architecture diagram

```mermaid
flowchart LR
  U[Supply and pharmacy users] --> FE[React dashboard and CrisisLab]
  FE -->|JSON over HTTP| API[FastAPI API and schemas]
  API --> ORCH[Application services]
  ORCH <--> DB[(SQLite via SQLAlchemy)]
  ORCH --> FC[Forecasting]
  ORCH --> EX[Expiry and FEFO]
  ORCH --> PR[Procurement planning]
  ORCH --> OPT[Transfer optimization - SciPy MILP]
  ORCH --> SIM[Scenario simulation]
  FC --> EVID[Structured analytical evidence]
  EX --> EVID
  PR --> EVID
  OPT --> EVID
  SIM --> EVID
  EVID --> DEC[Decision assistant - deterministic allowlist]
  DEC --> API
  GEN[Fixed-seed synthetic data generator] --> DB
  API -->|Metrics, proposals, explanations, runs| FE
```

## Key technical risks

- Short history and sparse consumption can make forecasts unstable; benchmark and expose data limitations.
- Inventory semantics (reserved, damaged, inbound, usable, unit of measure) can invalidate stock and procurement results if not defined consistently.
- Transfer feasibility depends on real handling requirements and operational availability absent from synthetic data.
- Mixed objective weights can hide trade-offs; use documented priorities, show components, and test against simple cases.
- Simulation results can mislead if strategies receive different shocks or if demand fulfillment, lead time, expiry, or costs are modeled inconsistently.
- SQLite is suitable for the single-user demo, not a claim of multi-user production readiness.
- Reservation history and knowledge-event immutability protections are
  implemented and verified for SQLite only.
