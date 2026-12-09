# MediNexus AI — Dataset Design

## Data status and reproducibility

The demo dataset is entirely **synthetic**. It must be labeled as such in the UI and API. Do not include patient identifiers or represent generated facilities, suppliers, consumption, costs, or routes as real.

Use a fixed, configurable seed (with a documented default) and deterministic generation order. Persist the seed and generator version with a generated dataset or simulation run so results can be reproduced. Avoid dependence on current wall-clock time: use a fixed dataset start date or an explicit seed/date input.

## Relational entities

Use stable IDs and foreign keys. Store dates as ISO-8601 dates/timestamps and quantities in explicit, consistent units. Suggested entities:

### `facilities`

| Field | Meaning |
|---|---|
| `id` | Stable synthetic facility ID |
| `name` | Clearly synthetic display name |
| `region` | Synthetic region/group |
| `latitude`, `longitude` | Optional generated coordinates for illustrative distance only |
| `is_active` | Whether the facility participates in a scenario |
| `is_synthetic` | Always true for generated rows |

Generate 8–10 facilities. Coordinates and distances must not imply actual locations or reliable road travel times.

### `medicines`

| Field | Meaning |
|---|---|
| `id` | Stable catalog ID |
| `name` | Generic medicine name or clearly labeled synthetic catalog entry |
| `strength`, `form`, `unit` | Consistent display and quantity unit |
| `category` | Optional demonstrative category |
| `is_synthetic` | True for generated catalog data |

Generate 15–20 essential-medicine catalog entries. Any real generic names are catalog labels only; do not imply that the associated generated demand or risk is real.

### `inventory_batches`

| Field | Meaning |
|---|---|
| `id` | Stable batch ID |
| `facility_id`, `medicine_id` | Foreign keys |
| `supplier_id` | Supplier foreign key; nullable for opening stock if needed |
| `purchase_order_id` | Nullable link to the purchase order that created a replenishment batch |
| `batch_code` | Synthetic code |
| `quantity_on_hand` | Remaining physical quantity |
| `quantity_reserved` | Quantity unavailable for new demand |
| `received_on`, `expires_on` | Batch dates |
| `unit_cost` | Optional synthetic cost in a declared currency |
| `storage_class` | Optional handling class, only if used by constraints |

Usable quantity is nonnegative `quantity_on_hand - quantity_reserved`, further excluding expired, quarantined, or otherwise unavailable stock if those states are modeled. Make the chosen as-of date explicit. Do not double-count the same stock in batch and summary records.

### `daily_consumption`

| Field | Meaning |
|---|---|
| `facility_id`, `medicine_id`, `date` | Composite key or stable row ID plus unique constraint |
| `quantity_requested` | Demand used for simulation and service-level denominator |
| `quantity_fulfilled` | Historical fulfilled quantity |
| `is_synthetic` | True for generated rows |

Generate approximately 90 consecutive daily observations for each selected facility–medicine pair, including zero-demand days. Keep requested and fulfilled quantities distinct; fulfilled dispensing can be stock-limited and is not automatically equivalent to true demand.

### `suppliers`

| Field | Meaning |
|---|---|
| `id`, `name` | Stable ID and synthetic name |
| `is_synthetic` | True for generated rows |

### `supplier_medicine` (or `supplier_lead_times`)

| Field | Meaning |
|---|---|
| `supplier_id`, `medicine_id` | Composite key |
| `lead_time_days` | Nonnegative nominal delivery lead time |
| `minimum_order_quantity` | Optional nonnegative order constraint |

Supplier coverage may be sparse, but every procurement calculation must have an explicit selected supplier/lead time or return a missing-input state.

### `purchase_orders` (optional MVP input)

| Field | Meaning |
|---|---|
| `id`, `facility_id`, `supplier_id`, `medicine_id` | Order identity and references |
| `quantity_ordered`, `ordered_on`, `expected_on`, `received_on` | Ordered quantity and expected/actual timing |
| `status` | Explicit bounded status, such as open, received, or cancelled |

If purchase orders are not implemented, document that inbound supply is excluded instead of implying it was considered.

### `transport_routes`

| Field | Meaning |
|---|---|
| `id`, `origin_facility_id`, `destination_facility_id` | Directed facility pair |
| `travel_time_hours` | Nonnegative modeled transit time |
| `capacity_units` | Nonnegative scenario capacity for the stated planning period |
| `cost_per_unit` | Optional synthetic linear cost and declared currency |
| `is_available` | Baseline availability; scenarios may disrupt it |

Routes are directed unless a reverse route is separately defined. Document whether capacity is shared across medicines and transfers. Use a simple capacity assumption for the MVP and apply it consistently in the optimizer and simulation.

### `transfer_proposals` and `simulation_runs` (persistence)

- A transfer proposal records medicine, source/destination, batch or eligible batch set, quantity, route, estimated arrival, constraint checks, rationale, creation time, and review status. Status must distinguish proposed from approved/rejected; planning never mutates stock.
- A simulation run records seed, generator/scenario version, baseline dataset reference, scenario parameters, policy configuration, metric definitions, and results.

## Entity relationships

```mermaid
erDiagram
  FACILITIES ||--o{ INVENTORY_BATCHES : stores
  MEDICINES ||--o{ INVENTORY_BATCHES : identifies
  SUPPLIERS o|--o{ INVENTORY_BATCHES : supplies
  FACILITIES ||--o{ DAILY_CONSUMPTION : records
  MEDICINES ||--o{ DAILY_CONSUMPTION : measures
  SUPPLIERS ||--o{ SUPPLIER_MEDICINE : offers
  MEDICINES ||--o{ SUPPLIER_MEDICINE : sourced_as
  FACILITIES ||--o{ PURCHASE_ORDERS : places
  SUPPLIERS ||--o{ PURCHASE_ORDERS : receives_from
  MEDICINES ||--o{ PURCHASE_ORDERS : orders
  FACILITIES ||--o{ TRANSPORT_ROUTES : route_endpoint
  FACILITIES ||--o{ TRANSFER_PROPOSALS : source_or_destination
  MEDICINES ||--o{ TRANSFER_PROPOSALS : transfers
```

## Synthetic data generation strategy

1. Create a fixed set of 8–10 facilities and 15–20 catalog entries, with stable IDs.
2. Generate a directed route network with travel times and capacities. Ensure the graph includes both reachable and constrained/unreachable pairs so the planner can be tested; do not equate geographic distance with actual transport time.
3. Generate one or more suppliers and supplier–medicine lead times with bounded, documented ranges.
4. Generate daily requested consumption for roughly 90 days using fixed-seed distributions. Use varied baseline rates and modest noise; optionally include a few explicitly tagged patterns (intermittency or a trend) for demonstration. Avoid making every series regular or every scenario a predictable success.
5. Generate varied opening stock and replenishment orders using recent requested demand, supplier lead times, and target cover. Link every generated receipt batch and receipt movement to its purchase order; represent delivery delays and partial quantities explicitly.
6. Assign batch expiries across healthy, approaching-expiry, and expired-at-baseline cases. Replay demand chronologically with FEFO, write off remaining stock after its last usable day, and persist the resulting fulfilled demand and movement trail.
7. Leave open orders as incoming supply, not on-hand stock. Any planning calculation that uses them must distinguish non-overdue in-horizon orders from delayed/overdue orders and must not add received quantities a second time.
8. Validate and persist all rows atomically. Store seed, dataset generation time or fixed as-of date, and generator version.

Use ranges chosen for readable demo charts, not claims about typical real facilities. If scenario events introduce demand spikes or delays, store the exact event parameters rather than relying on unrecorded random draws.

## Data validation rules

- Enforce foreign keys and uniqueness for facility/medicine/date consumption and supplier/medicine coverage.
- Require nonempty IDs and valid dates; `expires_on >= received_on` unless a deliberately invalid fixture is being tested.
- Require demand, stock, reservations, orders, route capacity, lead time, travel time, and costs to be finite and nonnegative.
- Require `quantity_reserved <= quantity_on_hand`; calculate usable quantity consistently and never permit negative usable stock.
- Reject or explicitly classify expired/unavailable stock at the selected as-of date.
- Require route origin and destination to exist and differ. Enforce direction and period for route capacities.
- Check that forecast and simulation time ranges do not silently include missing days; distinguish missing records from zero demand.
- Validate medicine units before aggregation or transfer. Never add quantities across incompatible units or strengths.
- Keep synthetic provenance visible in API output and user-facing views.
- Reject malformed scenario parameters (negative delays, invalid multipliers, unknown facilities, or out-of-range durations) with a clear validation error.
- Retain solver status and infeasibility information; do not silently coerce invalid or infeasible plans into recommendations.
