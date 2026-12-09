# MediNexus AI — project explanation

## 30-second introduction

MediNexus AI is a synthetic-data healthcare supply-chain intelligence prototype. It connects demand forecasting, usable-stock and expiry analysis, procurement estimates, constrained transfer planning, disruption simulation, and human review records. Its purpose is to help a presenter explore how supply data can support decisions—not to make clinical decisions or move medicine.

## The problem

Supply teams must reason across changing demand, batch expiry, open purchase orders, supplier lead times, facility stock, and route constraints. A static stock count does not explain projected shortage or whether a possible transfer is feasible. Recommendations also need their assumptions and review history to be visible.

## The solution

The application reads a reproducible synthetic dataset and exposes analytical results through a local API and dashboard. Users can inspect the evidence behind a stockout or expiry signal, compare redistribution strategies, simulate a disruption on an isolated snapshot, and record a reasoned approval or rejection of an optimizer-selected proposal.

## Main capabilities

1. **Stockout intelligence:** deterministic daily-demand baselines, usable-stock calculations, confirmed inbound context, estimated stockout dates, and heuristic risk categories.
2. **Expiry intelligence:** batch-level expiry context, usable quantities, and first-expiry-first-out (FEFO) review information.
3. **Transfer optimization:** independent Do Nothing and Greedy baselines compared with a Global MILP allocation subject to batch, donor safety-stock, receiver shortage, expiry, and route-medicine capacity constraints.
4. **Procurement planning:** illustrative per-medicine quantity estimates using forecast demand, lead time, safety stock, usable inventory, and confirmed inbound supply.
5. **CrisisLab:** supported demand, supplier, route, facility, and batch disruptions applied to an isolated in-memory snapshot; policies receive the same scenario inputs.
6. **Transfer Approvals:** review evidence and record an approval or rejection with an audit event. This does not reserve stock, create a transfer order, or cause physical movement.
7. **Evaluation Lab:** reproducible chronological forecast comparisons, the existing redistribution benchmark, and supported CrisisLab scenarios.
8. **AI Decision Intelligence:** deterministic intent routing to registered analytics and evidence-linked explanations.

## Architecture and technology

- **Frontend:** React, TypeScript, Vite, Tailwind CSS, React Router, Axios, and Recharts.
- **Backend:** Python 3.12, FastAPI, Pydantic, SQLAlchemy, NumPy, and SciPy.
- **Persistence:** SQLite for the local prototype’s synthetic dataset and saved proposal, audit, simulation, and evaluation records.
- **Analytics:** transparent deterministic forecast baselines plus a mixed-integer linear program (MILP) using SciPy’s optimizer.
- **Data path:** synthetic generator → SQLite → FastAPI analytics/services → typed JSON responses → frontend evidence and charts.

## What “AI” means here

The project does **not** configure a large language model or a learned time-series forecasting model. Forecasting uses three deterministic baselines: naive, seven-day moving average, and trend-adjusted moving average. Evaluation uses chronological validation/test windows. The resource optimizer is a constrained mathematical optimization model, not an AI agent. The decision assistant routes questions deterministically to an allowlist of existing analyses; it does not invent calculations or execute actions.

## Verified evidence and how to state it

The existing release audit reports **110 backend tests passed** on the earlier
implementation and a successful frontend production build. These numbers do
not prove the later impact-simulation source passes the full suite. A later
complete backend run after the impact-simulation implementation was interrupted,
so its final result is unknown.

It also records one historical synthetic evaluation run across 200
facility–medicine series and one saved optimizer comparison:

- Do Nothing service level: 84.1834%
- Greedy service level: 88.6557%
- Global MILP service level: 89.7591%
- Greedy modeled transport cost: 1,703.60
- Global MILP modeled transport cost: 1,463.29

These are single-run synthetic measurements. Cost values are modeled units, not a declared real currency. These results do not prove generalization, statistical significance, real-world savings, lower stockouts, or improved patient outcomes.

Phase 6M/6N rehearsal records also verified the isolated demo workflow, proposal audit identities, and unchanged inventory-related table hashes. The recorded approval/rejection outcomes are synthetic rehearsal records only.

## Responsible-use boundary

All current generated facilities, medicines, consumption, routes, costs, and outcomes are synthetic. The prototype is not production-ready or clinically/operationally validated. Local bearer-token authentication is a prototype gate, not enterprise SSO or full role administration. Approval and rejection only record a decision. Physical transfer execution, purchasing, clinical recommendations, and patient-level data are out of scope.
