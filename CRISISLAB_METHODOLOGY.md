# MediNexus AI — CrisisLab Methodology

## Scope

CrisisLab applies one or more supported disruptions to an isolated in-memory copy of the persisted synthetic network. It compares:

1. Do Nothing
2. Greedy Redistribution
3. Global MILP Optimization

CrisisLab never changes inventory batches, purchase orders, routes, daily consumption, or other operational records. Simulations are advisory and are not clinically or operationally validated.

## Scenario inputs

A scenario can include:

- Demand surge: one or more medicine-specific percentage increases.
- Supplier delay: one or more open purchase orders delayed by a configurable number of days.
- Route outage: one or more selected directed routes made unavailable.
- Facility outage: one or more selected facilities made unavailable.
- Batch expiry: one or more selected batches made unavailable from the snapshot.

The API validates all dataset IDs, facility IDs, medicine IDs, route IDs, batch IDs, and purchase-order IDs before executing.

## Snapshot isolation

The service loads the existing facility-medicine inventory positions, batch balances, routes, open/received purchase orders, and forecasts into in-memory copies. No SQLAlchemy operational row is updated by the simulation.

Disruptions are applied to this snapshot only:

- Demand surges multiply affected 7-/14-day safeguarded forecasts and safety-stock buffers.
- Supplier delay moves open-order expected dates in the snapshot. Orders moved beyond 14 days no longer contribute to 14-day confirmed inbound.
- Route outages set the snapshot route unavailable.
- Facility outages remove the facility as a donor and receiver and set the facility's usable and inbound snapshot quantities to zero for network metrics.
- Batch expiry moves the snapshot batch expiry before the as-of date.

All three strategies receive the same disrupted positions, batches, routes, demand, and confirmed-inbound assumptions.

## Strategy methodology

### Do Nothing

No transfer is selected. The disrupted snapshot is evaluated using its usable stock and confirmed 14-day inbound only.

### Greedy Redistribution

Independent candidates are rebuilt after all disruptions. The greedy rule prioritizes receiver shortage ratio, earlier expiry, lower transportation cost, and stable IDs. It applies remaining:

- Source-batch quantity
- Donor-medicine safety-stock surplus
- Receiver-medicine shortage
- Route-medicine capacity

### Global MILP

The global model rebuilds batch-specific integer quantity variables after disruptions. It applies:

- Batch quantity limits
- Donor-medicine safety-stock surplus limits
- Receiver-medicine shortage limits
- Route-medicine capacity limits
- Batch validity through estimated arrival
- Facility availability
- Route availability

The objective retains the Phase 4 shortage, urgency, expiry, and cost terms.

## Metrics

For facility-medicine pair `p`:

`unmet(p) = max(0, disrupted safeguarded 14-day demand - disrupted usable stock - disrupted confirmed 14-day inbound - receiver transfers + donor transfers)`

Facility-outage pairs use zero usable and confirmed inbound for the disrupted metric.

Medicine shortage:

`sum(unmet(p)) across every facility for the medicine`

Network service level:

`mean(max(0, min(1, (demand(p) - unmet(p)) / demand(p))))`

Pairs with zero demand use service level 1.0.

Other metrics:

- **Projected unmet demand:** sum of medicine-specific unmet quantities.
- **Network service level:** unweighted mean across facility-medicine pairs; incompatible units are not pooled.
- **Transfer quantity:** sum by medicine-unit pair and total integer count for the strategy.
- **Transportation cost:** sum of allocated quantity multiplied by route cost per unit.
- **Facilities protected:** pair count for which projected unmet existed initially and becomes zero.
- **Expiry-risk quantity rescued:** allocated quantity from snapshot batches expiring within 30 days and valid at arrival.
- **Eligible transfers:** candidate count after disruption.
- **Selected transfers:** count of positive strategy allocations.

All unmet demand is treated as lost demand over the 14-day horizon, not backordered demand.

## Determinism

The run ID is deterministic for a dataset ID, canonical scenario request, and source snapshot fingerprint. Repeating an identical request against unchanged records returns the previously persisted run response; changing source records creates a new run identity. Metrics are computed only from fixed dataset records and explicit scenario inputs.

The simulation timestamp records actual UTC creation or retrieval metadata but does not affect analytical results.

The run record stores scenario request and response JSON only. It is not an operational transfer record and does not alter inventory.

## Known limitations

- This is a one-period 14-day planning estimate, not a daily simulation.
- Batch availability is a snapshot quantity, not a FEFO daily replay.
- Daily consumption, replenishment receipts, and later-period expiry are not re-simulated.
- Cold-chain, licensing, staff capacity, geographic accessibility, and handling constraints are not modeled.
- Route disruption disables only the selected directed route.
- Solver failure or infeasibility produces no optimized fallback allocation.
- Results are synthetic demonstration values and not evidence of real-world effectiveness.
