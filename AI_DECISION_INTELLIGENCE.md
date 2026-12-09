# AI Decision Intelligence

## Status and scope

The assistant is a deterministic, evidence-linked decision-support module. No LLM provider, SDK, or API-key integration is present in the application code or dependencies; runtime secret files were not inspected and are not read by this module. Every response reports `response_mode: "deterministic_fallback"`; the frontend labels this mode explicitly.

The assistant provides explanations and proposals only. It does not update inventory, purchase orders, routes, or transfers, and it does not approve any operational action.

## Architecture and request flow

1. The frontend submits a typed question to `POST /api/v1/decision-intelligence/ask`. It may include the current `dataset_id`.
2. FastAPI validates a trimmed question of 1–1,000 characters and rejects unexpected request fields.
3. The backend resolves the selected dataset and maps question keywords to a bounded analysis plan. Unsupported questions run no tools.
4. The plan invokes only entries in `TOOL_REGISTRY`. Tool names cannot be supplied by the user.
5. Registered tools call existing analytics services. They do not duplicate forecasting, eligibility, procurement, optimization, or simulation calculations.
6. The response contains a deterministic summary, tool execution statuses, source-linked evidence, evidence-referenced recommended next steps, calculated impacts when available, and limitations.
7. The frontend keeps the question/answer thread in component state for the current page session. It does not persist conversations to the backend.

```mermaid
flowchart LR
    U[User question] --> V[FastAPI request validation]
    V --> D[Dataset resolution]
    D --> R[Deterministic intent router]
    R --> A[Allowlisted tool registry]
    A --> S[Existing analytics services]
    S --> E[Evidence and result shaping]
    E --> X[Deterministic response builder]
    X --> F[Typed assistant response]
    F --> UI[React Decision Intelligence page]
    S -->|CrisisLab only| C[(CrisisLab run record)]
```

## Registered tools

| Tool name | Existing implementation | Behavior |
|---|---|---|
| `get_inventory` | `get_inventory_positions`, using `get_forecasts` | Returns facility–medicine inventory positions, with physical, reserved, usable, incoming, forecast, safety-stock, and projected fields kept per medicine unit. |
| `get_stockout_risks` | `get_stockout_risks` | Returns backend-classified stockout records, including risk, demand, stockout date, confirmed inbound, risk explanation, and contributing factors. |
| `get_expiry_alerts` | `get_expiry_intelligence`, using `get_forecasts` | Returns batch-level expiry statuses, expiry dates, at-risk quantities, and estimated wastage from the expiry service. |
| `get_procurement_recommendations` | `get_procurement_recommendations`, using inventory positions | Returns network-level per-medicine gaps, lead-time demand, inbound quantities, suggested quantities, and supplier options exposed by that service. |
| `find_eligible_transfers` | `get_transfer_eligibility`, using inventory positions | Returns backend eligibility edges, rejection counts/reasons, route data, and eligible donor-batch identifiers. Edges are not a jointly allocated plan. |
| `run_global_optimizer` | `get_transfer_optimization` | Returns the existing solver status, selected transfer proposals, network metrics, and do-nothing/greedy comparisons. Proposals are not executed. |
| `run_crisis_simulation` | `run_crisis_lab` | Runs a supplier-delay scenario against an isolated snapshot and compares its established strategies. It does not modify operational records. |

Tool results and evidence are deliberately bounded. Record-oriented tools surface at most six evidence records per answer; totals/counts remain the values returned by their underlying service. The optimizer returns its network metrics and up to six selected-transfer evidence records. CrisisLab returns the calculated scenario and strategy summaries, plus at most six transfer evidence records per strategy.

## Deterministic routing and CrisisLab preset

The fallback uses fixed keyword groups to select an intent:

- Stockout/shortage questions → `get_stockout_risks`.
- Expiry, batch, or wastage questions → `get_expiry_alerts`.
- Procurement questions → `get_procurement_recommendations`.
- Redistribution/transfer/optimizer questions → `find_eligible_transfers` and `run_global_optimizer`.
- General inventory/network questions → inventory, stockout, expiry, and procurement tools.
- Supplier-delivery-delay questions → `run_crisis_simulation`.

Other questions receive an `unsupported_question` response with no tool execution. Question text is never interpreted as code, SQL, or a tool name.

For a supplier-delay question without a stated duration, the assistant uses the explicit seven-day preset. A stated duration from 1 through 365 days is passed to CrisisLab. The scenario delays every currently open purchase order by that duration; it does not infer a supplier, route, or affected facility. If there are no open purchase orders, the assistant reports that no simulation was run. CrisisLab persists its normal run request/response record for replay; operational purchase-order, inventory, route, and consumption rows remain unchanged.

## API contract

Request:

```json
{
  "question": "Which medicines have the highest stockout risk?",
  "dataset_id": "optional-dataset-id"
}
```

The response includes:

- `response_mode`: always `deterministic_fallback` in this implementation.
- `answer_status`: `answered`, `partial`, `insufficient_evidence`, or `unsupported_question`.
- `situation_summary`.
- `tools_used`: each registered tool's status, summary, bounded result, and explicit error when it failed.
- `evidence`: source reference, source tool, actual returned details, and an evidence ID.
- `recommended_actions`: each action has evidence references and requires human review.
- `expected_impact`: only metrics actually calculated by the optimizer or CrisisLab; network-service-level baseline/evaluated values are percentages, and their change is in percentage points.
- `limitations`: synthetic-data and operational safety notices, plus applicable service assumptions.

## Verified example responses

The following summaries were returned by the local API against synthetic dataset `synthetic-cbb0a795243c3f8d` (`as_of_date: 2026-12-01`). They verify the response shape and integrations, not real-world conditions. Results will differ for another generated dataset.

| Question | Verified response summary | Tools |
|---|---|---|
| “Which medicines have the highest stockout risk?” | 35 critical, 18 high, 28 medium, and 119 low facility–medicine risk records; six evidence records returned. | `get_stockout_risks` |
| “Which medicine batches need urgent attention?” | 10 expired batches, 3 expiring within 7 days, 13 within 30 days, and 20 within 60 days. | `get_expiry_alerts` |
| “Which medicines need procurement planning?” | 4 medicine-level positive gaps; confirmed inbound for 11 medicines. | `get_procurement_recommendations` |
| “Where can we redistribute available stock?” | Eligibility returned 125 candidate edges; the optimizer reported `optimal` and selected 62 transfer proposals. One calculated network service-level impact was returned. | `find_eligible_transfers`, `run_global_optimizer` |
| “What happens if supplier deliveries are delayed?” | The seven-day scenario delayed 81 open purchase orders; service level moved from 84.2% before disruption to 79.3% before redistribution. The response included calculated strategy comparisons. | `run_crisis_simulation` |
| “Explain the current network supply situation.” | 200 inventory positions; 35 critical and 18 high stockout risks; 10 expired batches and 3 expiring within 7 days; 4 medicine-level procurement gaps. | Inventory, stockout, expiry, and procurement tools |

## Safety and data integrity

- The backend exposes a fixed tool registry; request fields cannot select tools or pass tool arguments.
- Arbitrary Python, SQL, shell commands, and unrestricted database access are not available.
- The assistant does not receive or expose provider credentials; no provider is configured.
- Quantities are reported with medicine/unit context. The assistant does not pool unlike medicine units into network totals.
- For network-service-level impacts, baseline/evaluated values are percentages and the change is reported in percentage points.
- Optimizer transfers are proposals only. Procurement recommendations do not create orders. CrisisLab changes an in-memory snapshot and persists only its own replay record.
- Every generated action references evidence returned by a registered tool. Failed tools are surfaced; if useful evidence is unavailable, the response states that limitation instead of inventing a result.
- Synthetic data and simulated impacts are not clinical validation, real-world observations, or proof of shortage prevention.
- Human review is required before acting on any recommendation.

## Limitations

- Intent detection is keyword-based and supports a bounded set of question categories; it is not general natural-language reasoning.
- The fallback cannot answer questions requiring facility-specific optimization controls, custom route/facility disruptions, supplier selection criteria not returned by the backend, or external data.
- Supplier-delay scenarios apply one duration to all open purchase orders, not a selected supplier's orders.
- Procurement recommendations are network-level per medicine and do not provide facility allocation or supplier prices.
- Evidence is capped for readability; tool results identify when records were truncated.
- Synthetic route, demand, supplier, expiry, and cost assumptions are illustrative and are not calibrated or operationally validated.
