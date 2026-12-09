# MediNexus AI — Implementation Plan

## Development phases and dependencies

### Phase 0 — Define the vertical slice

- Confirm quantity units, as-of date semantics, risk thresholds, forecast horizon, and scenario service-level definition.
- Agree that the MVP is a single-user synthetic-data decision-support demo.
- **Exit:** written assumptions and API response shapes for one facility–medicine risk case.

### Phase 1 — Data model and reproducible synthetic dataset

- Define SQLite schema and repository boundaries for facilities, medicines, batches, consumption, suppliers/lead times, routes, and optional inbound orders.
- Generate 8–10 facilities, 15–20 medicines, approximately 90 days of deterministic consumption, and varied expiry/route cases.
- Add data validation and a fixed seed; label all generated records synthetic.
- **Depends on:** Phase 0.
- **Exit:** repeated generation with the same seed yields the same logical dataset; validation catches invalid fixtures.

### Phase 2 — Deterministic analytics foundation

- Implement usable-stock and FEFO calculations.
- Implement baseline demand forecasting, chronological evaluation, days-of-stock, stockout estimate, and risk classification.
- Implement expiry-at-risk quantity estimates and procurement quantity calculation with explicit lead-time and inbound assumptions.
- **Depends on:** Phase 1.
- **Exit:** focused unit tests cover zero demand, low/negative usable stock prevention, near-expiry batches, missing lead time, and inbound stock treatment.

### Phase 3 — Transfer proposal engine

- Build donor/receiver eligibility from forecast risk and surplus above safety stock.
- Apply expiry-by-arrival, route availability/travel time, transfer need, and capacity constraints.
- Compare a documented nearest-first baseline with a SciPy mixed-integer model; show objective components and solver status.
- Persist proposals separately from inventory state and require explicit human review.
- **Depends on:** Phases 1–2.
- **Exit:** tests prove constraints are not violated and infeasible/no-candidate cases are explicit.

### Phase 4 — Global resource optimization

- Expand independent transfer edges into batch-specific MILP variables.
- Use SciPy to resolve shared donor batches, receiver shortages, batch expiry, and route capacity.
- Compare do-nothing, greedy, and global-MILP strategies on identical inventory and demand assumptions.
- Return selected transfers, unselected explanations, solver status, objective value, and network metrics.
- **Depends on:** Phase 3 eligibility and inventory-position services.
- **Exit:** hand-calculated and dataset tests prove deterministic constraints, no inventory mutation, explicit solver failure, and baseline metrics.

### Phase 4 — CrisisLab

- Define deterministic scenario parameters for demand spikes, supplier delay, route disruption, approaching expiry, and facility disruption.
- Simulate daily stock and service outcomes for no intervention, greedy/nearest, and constraint-aware policies using identical inputs.
- Report unmet demand, wastage, transport cost, and service level with definitions and scenario provenance.
- **Depends on:** Phases 1–3; the shared inventory and transfer rules must exist first.
- **Exit:** repeated runs reproduce results, and tests verify a known small scenario and strategy metric calculations.

### Phase 5 — FastAPI integration

- Add validated, versioned endpoints in the dependency order below.
- Return structured analytical evidence and synthetic-data provenance with relevant responses.
- Add explicit errors for invalid inputs, missing required data, solver failures, and unavailable optional services.
- **Depends on:** Phases 1–4 (API scaffolding may start in parallel with data-model work if contracts are stable).
- **Exit:** API integration tests exercise representative success and error cases.

### Phase 6 — React dashboard and review flows

- Build summary, facility/medicine inventory, stockout, expiry, procurement, and transfer-proposal views.
- Add CrisisLab controls and comparative charts with Recharts.
- Ensure all metrics come from API data, mark synthetic data, and show assumptions and units.
- Keep proposals clearly distinct from approved actions.
- **Depends on:** API contracts from Phase 5; frontend shell can begin earlier against agreed response examples.
- **Exit:** end-to-end demo flow works from dashboard to scenario comparison without fabricated values.

### Phase 7 — Integration, demo hardening, and handoff

- Run tests and type/build checks; test deterministic data generation and scenario replay.
- Check accessibility basics, empty/error/loading states, and a clean local startup path.
- Prepare a short demo that explains limitations, shows an actionable risk, reviews a transfer proposal, and compares CrisisLab outcomes.
- **Depends on:** Phases 1–6.

## API implementation order

1. `GET /api/v1/facilities` and `GET /api/v1/facilities/{id}/inventory`
2. `GET /api/v1/forecasts` and `GET /api/v1/expiry-risks`
3. `GET /api/v1/summary` derived from the same tested analytics, not separately hardcoded
4. `POST /api/v1/procurement/plan`
5. `POST /api/v1/transfers/plan`
6. `POST /api/v1/crisis-lab/runs` and `GET /api/v1/crisis-lab/runs/{run_id}`
7. Optional explicit proposal review endpoint only if the demo needs persisted review status; it must not dispatch or alter physical inventory.

## Testing strategy

- **Unit tests:** stock arithmetic, FEFO order, forecast edge cases, stockout date, risk thresholds, procurement formula, route eligibility, and metric definitions.
- **Property/invariant tests:** quantities remain nonnegative; transfers never exceed donor surplus, receiver need, batch availability, or route capacity; batch feasibility includes arrival/expiry; proposal generation leaves inventory unchanged.
- **Determinism tests:** same seed and scenario produce equivalent datasets/results; compare policies using identical demand and disruption inputs.
- **Optimizer tests:** small hand-checkable cases, infeasible constraints, no eligible route, and solver failure/status reporting.
- **API tests:** schema validation, missing IDs/data, units, response provenance, and explicit error behavior.
- **Frontend tests:** user-visible loading/error/empty states, synthetic labeling, metric rendering from API responses, and transfer proposal versus approval distinction.
- **Integration/e2e:** generate dataset, view risk, request procurement/transfer recommendations, and run all CrisisLab strategies.
- **Forecast evaluation:** chronological holdout against a simple baseline with a documented error metric; do not imply statistical or clinical validation from synthetic test performance.

## Hackathon priorities

### Must-have

1. Reproducible, visibly synthetic dataset with valid relationships.
2. Accurate, explainable stock/expiry calculations and one transparent forecast baseline.
3. Feasibility-checked transfer proposals requiring human approval.
4. CrisisLab comparing all three strategies with consistent metrics and identical scenario inputs.
5. Polished end-to-end dashboard that uses actual API outputs.

### Should-have

- Procurement planning with lead times and explicit assumptions.
- Chronological comparison of one candidate ML model with the baseline.
- Optional template-first AI explanation, with deterministic fallback and evidence references.

### Defer unless the must-have path is complete

- OR-Tools migration or advanced multi-period routing.
- Real external supplier, transport, or mapping integrations.
- Authentication, multi-tenant production deployment, and live inventory ingestion.
- LLM-generated recommendations, autonomous agents, or automatic approvals.

## Key unresolved risks to review before implementation

- What quantity unit and medicine equivalence rules are valid for transfer and forecast calculations?
- Is the MVP's demand denominator requested quantity, historical consumption, or another measure? Synthetic records should preserve the distinction.
- Should inbound purchase orders be included in the first procurement calculation, or explicitly omitted in the MVP?
- What counts as “wastage” in CrisisLab: only expired on-hand units, or also unusable/disrupted units?
- Which objective priority should the optimizer use when reducing unmet demand conflicts with transport cost and expiry risk?
- Do any medicines require cold-chain or other handling constraints? If unknown, the demo must state that this is not modeled.
- A 90-day history cannot support robust seasonality assumptions; the MVP needs a clear baseline and uncertainty presentation.
