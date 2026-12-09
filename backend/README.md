# MediNexus AI Backend — Synthetic Supply Intelligence

The backend provides a deterministic synthetic SQLite dataset, demand forecasting, stockout and expiry intelligence, transfer eligibility and optimization, procurement planning, CrisisLab simulation, and a controlled deterministic decision assistant. Operational changes are not performed by the analytics or assistant endpoints.

## Setup and execution

Use Python 3.12 for the documented and tested environment. Run from the
`backend` directory:

```powershell
py -3.12 -m pip install -r requirements.txt
py -3.12 -m scripts.generate_dataset
py -3.12 -m scripts.generate_scenario_coverage
py -3.12 -m pytest
py -3.12 -m uvicorn app.main:create_app --factory --reload
```

The root `.env.example` is a reference, not an automatically loaded file.
Set the documented variables in the backend process environment.
Protected proposal reads, generation, and review require valid tokens
configured through `MEDINEXUS_OPERATOR_01_TOKEN` and
`MEDINEXUS_SUPERVISOR_01_TOKEN`. The API maps them server-side to fixed
identities and roles. Missing or invalid configuration fails closed for
protected proposal and decision-intelligence endpoints. Decision-intelligence
requests use only synthetic datasets, and CrisisLab scenarios returned through
that analysis are not persisted. The optional demo baseline restore also
requires a valid local bearer token and remains disabled unless explicitly enabled for
an isolated demo database. This is prototype local bearer-token
authentication, not enterprise SSO; do not expose the HTTP development server
to an untrusted network.

By default, the database is written to `backend/data/medinexus.db`. Override the output path or generation parameters:

```powershell
py -3.12 -m scripts.generate_dataset --database .\data\demo.db --seed 43 --as-of-date 2026-12-01
```

Alternatively, set `MEDINEXUS_DATABASE_URL` to a SQLAlchemy SQLite URL. The CLI reports the dataset ID, seed, row counts, and validation status. The command replaces the matching configuration-derived dataset in one transaction; rerunning it does not append duplicate rows.

For a presentation, point the API at a dedicated SQLite file instead of the
default database. The Demo Center can restore the seed-42 baseline only when
`MEDINEXUS_DEMO_MODE=1`, the configured file is named `medinexus-demo*.db`,
and its absolute path exactly matches `MEDINEXUS_DEMO_DATABASE_PATH`. Restore
requires explicit confirmation and refuses to replace a baseline that has
proposal, CrisisLab, or evaluation history. Use a new isolated file for a
clean repeated walkthrough. Restore rejects SQLite `file:` URI and
query-option forms and compares the SQLite dialect's resolved DBAPI file
target to the allowlist. This does not eliminate a local filesystem
symlink/reparse-point retargeting race; keep restore disabled unless the
isolated demo filesystem is trusted.

## Module responsibilities

- `app/config.py`: generator configuration, deterministic dataset identity, and default database URL.
- `app/database.py`: SQLAlchemy engine setup, SQLite foreign-key enforcement, and schema creation.
- `app/security.py`: local bearer-token validation and fixed server-side operator/role mapping for transfer-proposal, CrisisLab-run, and evaluation-run writes.
- `app/models.py`: normalized SQLAlchemy tables, relationships, indexes, and database checks.
- `app/services/synthetic_data_generator.py`: fixed-seed catalogs, requested-demand generation, inventory receipt/replay, and report creation.
- `app/services/data_validation.py`: persisted-data provenance, coverage, date, unit, quantity, order-receipt, and movement-balance checks.
- `app/services/forecasting.py`: naive, moving-average, and trend-adjusted baselines plus chronological evaluation and metrics.
- `app/services/stockout_intelligence.py`: database-backed forecasts, batch-usable inventory, stockout projections, and deterministic explanations.
- `app/services/scenario_coverage.py`: read-only demonstration coverage analysis for stockouts, conservative transfer candidates, expiry exposure, and network procurement gaps.
- `app/services/inventory_position.py`: reusable physical, reserved, expired, inbound, demand, safety-stock, and projected-position calculations.
- `app/services/expiry_intelligence.py`: batch-level FEFO expiry exposure and facility/medicine summaries.
- `app/services/transfer_eligibility.py`: independent read-only donor/receiver transfer edge analysis.
- `app/services/procurement_intelligence.py`: network procurement gap and MOQ-aware supplier recommendations.
- `app/services/global_resource_optimizer.py`: SciPy MILP, greedy baseline, and no-transfer baseline for competing transfer allocation.
- `app/services/crisis_lab.py`: snapshot isolation, disruption application, three-policy CrisisLab comparison, and run persistence.
- `app/services/decision_intelligence.py`: fixed intent routing, allowlisted orchestration of existing analytical services, evidence-linked explanations, synthetic-dataset enforcement, and non-persisting CrisisLab analysis.
- `app/services/evaluation.py`: persisted synthetic-data benchmarks using the existing forecasting, global optimizer, and CrisisLab services.
- `app/schemas/demo.py`: typed system health/readiness and isolated demo-restore contracts.
- `app/schemas/forecasting.py`: Pydantic response models and risk-level enums.
- `app/schemas/decision_intelligence.py`: bounded assistant request and response contracts.
- `app/main.py`: versioned FastAPI routes and request filtering.
- `scripts/generate_dataset.py`: command-line generation interface.
- `scripts/generate_scenario_coverage.py`: writes `SYNTHETIC_SCENARIO_COVERAGE.md` from a persisted dataset.
- `tests/`: isolated temporary SQLite databases, analytics arithmetic, API, and invariant/reproducibility coverage.
- `app/schemas/`: typed request and response contracts. `app/repositories/` is an unused package boundary; services currently access data through SQLAlchemy models and sessions.

## Database schema

The schema includes `dataset_metadata`, `facilities`, `medicines`, `suppliers`, `supplier_medicine`, `inventory_batches`, `daily_consumption`, `transport_routes`, `purchase_orders`, and `inventory_movements`.

Forecasting reads requested consumption as the demand target and returns predictions in each medicine's declared quantity unit. It compares all three methods with an earlier selection-validation period and a later chronological test period. Current usable stock excludes expired and reserved units. See the repository-root `FORECASTING_METHODOLOGY.md` for method definitions, metric semantics, risk thresholds, assumptions, and limitations.

The versioned API exposes:

- `GET /health` — API process, database query, and active-dataset provenance.
- `GET /api/v1/readiness` — live forecast, optimizer, non-persisting CrisisLab, and evaluation probes.
- `POST /api/v1/demo/restore-baseline` — authenticated restore of the deterministic baseline only when explicitly enabled for an eligible isolated demo database; confirmation and history safeguards apply.
- `GET /api/v1/forecasts` — filters: `facility_id`, `medicine_id`, `risk_level`, `dataset_id`; `horizon` must be 7 or 14.
- `GET /api/v1/stockout-risks` — filters: `facility_id`, `medicine_id`, `risk_level`, `dataset_id`.
- `GET /api/v1/stockout-risks/{facility_id}/{medicine_id}` — one pair, with optional `dataset_id`.
- `GET /api/v1/inventory-positions` — unified on-hand, reserved, expired, inbound, demand, safety-stock, and projected-position data.
- `GET /api/v1/expiry-intelligence` — batch-level and facility/medicine expiry summaries.
- `GET /api/v1/transfers/eligibility` — independent, read-only transfer-edge candidates with rejection reasons.
- `GET /api/v1/procurement/recommendations` — medicine-level MOQ-aware network procurement recommendations.
- `POST /api/v1/transfers/optimize` — constrained global transfer allocation with do-nothing and greedy baselines.
- `POST /api/v1/crisis-lab/runs` — run a reproducible isolated snapshot comparison.
- `GET /api/v1/crisis-lab/runs/{run_id}` — retrieve a persisted simulation run response.
- `POST /api/v1/decision-intelligence/ask` — authenticated, synthetic-only bounded analysis that returns evidence-linked decision support without persisting CrisisLab runs.
- `POST /api/v1/evaluations/runs` — run and persist a reproducible synthetic-data evaluation suite.
- `GET /api/v1/evaluations/runs` and `/api/v1/evaluations/runs/{run_id}` — list and retrieve evaluation history.
- `GET /api/v1/evaluations/runs/{run_id}/forecasting`, `/optimization`, `/ablation`, and `/crisis` — retrieve saved evaluation comparisons.

The API selects the most recently generated dataset when `dataset_id` is omitted. Run the dataset generator before starting the API. Unknown IDs return 404 and invalid query values return 422.

Risk boundaries default to 2, 5, and 10 days. They can be supplied through `RiskThresholdConfig` when calling `create_app`; the configuration validates finite, ascending, nonnegative thresholds.

All generated records have `is_synthetic = true`. Child rows are scoped by `dataset_id`; composite foreign keys prevent records from referring to facilities, medicines, or supplier coverage in another dataset. SQLite foreign-key enforcement is enabled for every connection.

Evaluation runs are stored in the separate additive `evaluation_runs` table. They store source provenance and result JSON without changing operational rows. The Evaluation Lab compares forecasting methods only on chronological validation/test windows and keeps all quantities separated by medicine and unit. Unsupported optimizer ablations and expiry-wastage estimates are reported as such. See the repository-root `EVALUATION_METHODOLOGY.md` for formulas, configurations, reproducibility procedure, and limitations.

The readiness route executes one actual forecast, the global optimizer, a
non-persisting baseline CrisisLab simulation, and one chronological evaluation
series probe against the selected dataset. It reports each check with sanitized
public failure messages; detailed exceptions are logged server-side. The
CrisisLab probe uses `persist=False`; readiness does not add CrisisLab/evaluation
history or update inventory, purchase orders, or movements.

The synthetic generator creates supplier and medicine coverage for every pair. Opening stock is represented by batches and `opening` movements. Replenishment is represented by purchase orders, linked receipt batches, and `receipt` movements. Received quantities come only from the linked batches; open orders remain inbound supply and are not counted as current on-hand stock. Stockout risk distinguishes current usable inventory from projected inventory containing only confirmed, non-overdue open orders due within 14 days. Overdue open orders remain visible as overdue inbound and are not assumed to arrive immediately.

## Generation sequence

1. Derive a stable dataset ID from seed, configuration, as-of date, and generator version.
2. Create metadata and stable-ID catalogs for facilities, medicines, and suppliers.
3. Generate complete supplier–medicine lead-time coverage.
4. Generate the 90-day requested-demand series, including zero days, using stable, intermittent, and increasing profiles.
5. Size varied opening batches and place replenishment orders at several review points using recent demand, supplier lead times, and target cover. Delivery outcomes include on-time, delayed, and short-delivered orders; deterministic roles create healthy stock, shortage, transfer, expiry, and procurement-gap examples.
6. Replay each pair chronologically: receive linked order batches, write off quantities after expiry, fulfill requested demand by FEFO, and place review-point orders. Persist issues, receipts, and expiry as inventory movements.
7. Store ending balances and reservations on each batch, persist consumption/routes/orders, and validate all rows before commit.

Generation, replacement, and validation run in one transaction. If a failure occurs, the previous matching dataset remains intact. Generation decisions use the configured date rather than the system clock; `generated_at` is informational ISO-8601 UTC metadata and is expected to differ across executions.

## Quantity and date semantics

- Stock, requested demand, fulfilled demand, and movement quantities are nonnegative integer counts in each medicine's declared `quantity_unit`. Units are never summed across medicines.
- `daily_consumption.quantity_requested` represents synthetic demand. `quantity_fulfilled` is calculated by replaying stock and can be lower; it never exceeds requested demand.
- `inventory_batches.quantity_received` is the lot's original received quantity. `quantity_on_hand` is the ending physical balance after issue and expiry movements; `quantity_reserved` is a non-physical allocation bounded by on-hand stock.
- Movement `quantity` is always positive. `opening` and `receipt` increase stock; `issue` and `expiry` decrease it. For each batch, these movements reconcile to `quantity_on_hand`.
- An expiry date is the last date a batch is usable. At the start of the following day, any remainder is written off and recorded as an `expiry` movement. A batch is expired as of the dataset date when `expires_on < as_of_date`.
- Route capacity is a synthetic limit in medicine units per planning period. It is not a physical weight/volume limit, and capacity is interpreted per route rather than combined across unlike medicine units.
- CrisisLab uses an isolated in-memory snapshot and never updates operational inventory, purchase orders, routes, or consumption rows. Run records persist request/response JSON for retrieval only.

## Reproducibility and validation

The default configuration is seed `42`, 10 facilities, 20 medicines, 5 suppliers, 90 historical days, and as-of date `2026-12-01`. The dataset ID is deterministic for the full configuration and generator version. IDs and generated analytical input rows are stable for matching inputs. The generation timestamp is not part of logical reproducibility.

Validation checks foreign keys, expected catalog counts, synthetic provenance, complete consecutive history for each facility–medicine pair, unit agreement, supplier coverage, fulfilled/requested bounds, batch reservations, expiry/receipt dates, batch movement reconciliation, issue/fulfillment reconciliation, route constraints, purchase-order lead-time dates, matching PO/batch attributes, and receipts not exceeding ordered quantity. Database uniqueness and check constraints provide additional protection.

## Known limitations

- Demand profiles, quantities, suppliers, routes, costs, and expiry patterns are illustrative and are not calibrated from real facilities.
- Requested demand is generated before inventory replay; fulfilled demand is stock-constrained. It is not inferred from dispensing records.
- Reservations are a generated ending-stock snapshot and are not historical demand or a physical stock movement.
- Open purchase orders do not have a revised ETA when delayed; stockout projections count only open orders whose expected date is on or after the as-of date and not overdue. Overdue open orders are displayed separately.
- Procurement recommendations are network-level per medicine and do not provide facility allocation, urgency classification, supplier prices/costs, or individual purchase-order IDs and dates. Supplier delivery dates are estimates from the dataset as-of date and listed lead time, not scheduled order ETAs. Suggested quantities are MOQ-aware only when a positive procurement gap exists.
- Transfer-candidate edges are independent analytical checks, not a jointly allocated plan; shared donor inventory and route capacity must be enforced by a future optimizer.
- Route capacity is a simplified per-route/per-planning-period unit limit; cold-chain, licensing, packaging, geography, road conditions, and shared vehicle capacity are not modeled.
- The decision assistant has no configured LLM provider; it uses deterministic keyword routing and fixed response templates. Its CrisisLab supplier-delay preset affects every currently open purchase order by seven days unless a supported delay duration is stated, and persists only the normal CrisisLab run record. It does not alter operational orders, inventory, or transfer records.
- This foundation is for reproducible prototyping only; it is not clinically or operationally validated.
