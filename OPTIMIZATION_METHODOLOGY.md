# MediNexus AI — Global Resource Optimization Methodology

## Scope

Phase 4 resolves competing transfer requests across the synthetic network. It consumes the existing inventory positions, batch records, routes, confirmed inbound, shortage estimates, and transfer-eligibility data. It does not mutate inventory, create purchase orders or transfer orders, approve transfers, or execute a shipment.

All quantities and units come from the persisted synthetic dataset. The optimizer is a planning aid and is not clinically or operationally validated.

## Decision variables

For every feasible combination of:

- Donor facility
- Receiver facility
- Medicine
- Unexpired and unreserved donor batch
- Available directed route

the model creates one integer quantity variable `x`.

The candidate is built only when:

- The donor has usable stock above its safety-stock requirement.
- The receiver has positive projected 14-day unmet demand after usable stock and confirmed non-overdue inbound are considered.
- The route is available.
- The batch has positive unreserved quantity and remains valid through estimated arrival.
- The candidate upper bound is positive.

## Mandatory constraints

1. Sum of allocations from a batch does not exceed unreserved batch quantity.
2. Sum of allocations from a donor-medicine pair does not exceed usable stock minus safety stock.
3. Sum of allocations to a receiver-medicine pair does not exceed projected shortage.
4. For each route-medicine pair, sum of allocations does not exceed route capacity. This avoids pooling incompatible medicine quantity units.
5. A medicine variable is created only for a receiver with projected demand and shortage.
6. Every allocation is nonnegative and integer.
7. Batch, route, facility, medicine, and quantity-unit relationships are dataset-derived.

## Objective

Let `x_i` be the integer quantity of candidate `i`, `S_i` be its 14-day receiver shortage, `U_i` be the urgency bonus, `E_i` be 1 for a batch expiring within 30 days and otherwise 0, `C_i` be route cost per quantity unit, and `Cmax` be the maximum candidate cost.

The exact scalar objective is:

`minimize sum_i [(-10000 / max(S_i, 1) - U_i - 500*E_i/max(S_i,1) + C_i/Cmax) * x_i]`

where `U_i` is:

- `3000` for critical receiver stock (at most 2 estimated days)
- `1500` for high receiver stock (more than 2 and at most 5 estimated days)
- `500` for medium receiver stock (more than 5 and at most 10 estimated days)
- `0` for low receiver stock

Estimated days use unexpired usable receiver stock divided by safeguarded 7-day average demand.

The coefficients are challenge demonstration weights. Unit-specific quantities are not pooled in the objective or network metrics.

This is a deterministic weighted objective rather than a clinical priority ranking. The coefficients are challenge demonstration assumptions, not learned or validated healthcare weights.

## Solver

The engine uses `scipy.optimize.milp` with:

- Integer integrality for every transfer quantity variable
- Upper bounds derived from batch quantity, donor surplus, receiver shortage, and route capacity
- Linear constraints in sparse matrix form
- SciPy's default presolve and integrality settings

The service reports `optimal`, `infeasible`, `solver_failed`, `solver_failure`, or `no_eligible_candidates`. A failed or infeasible solve never creates a fallback allocation automatically.

## Strategy baselines

All strategies use the same persisted inventory position and 14-day demand assumptions.

### Do nothing

- No transfers are allocated.
- Transportation cost is zero.
- Quantity transferred is zero.
- Projected unmet demand uses usable stock plus confirmed inbound only.

### Greedy

Candidates are processed once in descending receiver-shortage ratio, then earlier batch expiry, then lower transport cost, then stable candidate ID. Greedy allocation checks remaining batch quantity, donor surplus, receiver shortage, route-medicine capacity, and route-medicine shared use while selecting candidates.

### Global MILP

The MILP resolves competing batch, donor, receiver, and route constraints simultaneously. It does not mutate the greedy or do-nothing starting state.

## Metrics

For each facility-medicine pair:

- **Projected unmet demand** = maximum of 14-day safeguarded demand minus usable stock, confirmed 14-day inbound, and any accepted/donor-adjusted transfer amount.
- **Pair service level** = `(demand - unmet) / demand`, capped between zero and one. Zero-demand pairs use a service level of 1.0.
- **Network service level** = unweighted mean across facility-medicine pair service levels, avoiding pooling incompatible medicine units.
- **Transportation cost** = sum of allocated quantity multiplied by route cost per unit.
- **Quantity transferred** = reported per medicine and unit and may also be reported as a scalar only as an aggregate count in non-unit-mixed contexts.
- **Facilities protected** = pairs that had projected unmet demand before the strategy and zero unmet demand after it.
- **Expiry-risk quantity rescued** = sum of allocated quantities whose source batch expires within 30 days of the as-of date and has positive unreserved stock. Each allocated unit is counted once even if the batch is eligible for multiple candidate edges. It is not a simulated physical wastage saving.

Transport cost and quantity values from the persisted dataset are computed from actual records.

## Dataset check

The existing dataset was queried without regeneration. The actual MILP and baseline results are not hardcoded and should be reproduced through the API or service.

As of implementation, the platform reports:

- Do-nothing, greedy, and global-MILP strategies with the same starting inventory and demand assumptions.
- Independent selected and unselected transfer explanations.
- Rejection and solver status details.

Exact totals can change only if the persisted dataset changes.

## Limitations

- The model is a single-period allocation and does not reschedule later shortages.
- It does not model cold-chain, licensing, handling class, real geography, or vehicle routing.
- Route capacity is the existing synthetic planning-period unit limit.
- The objective and weights are demonstration assumptions.
- It does not account for donor demand changes caused by a transfer across later periods.
- Batch consumption ordering and transport arrival are not simulated day by day.
- Selected transfers are proposals only and require human review outside the API.
