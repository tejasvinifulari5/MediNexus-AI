# MediNexus AI — Inventory Realism Audit

## Scope and method

This is a read-only audit of the persisted synthetic dataset
`synthetic-a0e5521397bdf003`, with an as-of date of **2026-12-01** and a
90-day history from **2026-09-03 through 2026-12-01**. The SQLite database was
queried directly; inventory was independently summed from batch rows and
compared with inventory movements and the stockout service. No source code or
database records were changed.

All records are synthetic. Stock quantities use the unit declared for each
medicine. Totals across tablets, capsules, mL, vials, and inhalers are shown
only as arithmetic reconciliation totals; they are not physically comparable
portfolio quantities.

For the inventory bands below, stock cover is usable inventory divided by the
90-day mean of **requested** daily demand for that facility–medicine pair:

- **Zero:** usable inventory is zero.
- **Low:** positive usable inventory covers at most 2 days.
- **Moderate:** more than 2 and at most 10 days.
- **High:** more than 10 days.

These are descriptive audit bands, not clinical or operational thresholds.

## 1. Actual inventory distribution

The database contains 10 facilities, 20 medicines, and 200 facility–medicine
combinations:

| Inventory state | Combinations | Share |
|---|---:|---:|
| Zero usable stock | 198 | 99% |
| Positive usable stock | 2 | 1% |
| Low cover (positive, ≤2 days) | 1 | — |
| Moderate cover (>2–10 days) | 1 | — |
| High cover (>10 days) | 0 | — |

The low/moderate/high bands are subsets of the positive-stock count. The two
nonzero combinations are:

| Facility | Medicine | Unit | Usable stock | 90-day requested average | Historical-demand cover |
|---|---|---|---:|---:|---:|
| Synthetic Care Center 03 | Synthetic Medicine 11 | tablets | 14 | 4.30/day | 3.26 days (moderate) |
| Synthetic Care Center 05 | Synthetic Medicine 13 | mL | 5 | 2.64/day | 1.89 days (low) |

### Distribution by facility

| Facility | Positive facility–medicine pairs | Usable stock |
|---|---:|---|
| Synthetic Care Center 01 | 0 | None |
| Synthetic Care Center 02 | 0 | None |
| Synthetic Care Center 03 | 1 | 14 tablets |
| Synthetic Care Center 04 | 0 | None |
| Synthetic Care Center 05 | 1 | 5 mL |
| Synthetic Care Center 06 | 0 | None |
| Synthetic Care Center 07 | 0 | None |
| Synthetic Care Center 08 | 0 | None |
| Synthetic Care Center 09 | 0 | None |
| Synthetic Care Center 10 | 0 | None |

### Distribution by medicine

| Medicine | Unit | Facilities with positive stock | Network usable stock |
|---|---|---:|---:|
| Synthetic Medicine 01 | tablets | 0 | 0 |
| Synthetic Medicine 02 | capsules | 0 | 0 |
| Synthetic Medicine 03 | mL | 0 | 0 |
| Synthetic Medicine 04 | vials | 0 | 0 |
| Synthetic Medicine 05 | inhalers | 0 | 0 |
| Synthetic Medicine 06 | tablets | 0 | 0 |
| Synthetic Medicine 07 | capsules | 0 | 0 |
| Synthetic Medicine 08 | mL | 0 | 0 |
| Synthetic Medicine 09 | vials | 0 | 0 |
| Synthetic Medicine 10 | inhalers | 0 | 0 |
| Synthetic Medicine 11 | tablets | 1 | 14 |
| Synthetic Medicine 12 | capsules | 0 | 0 |
| Synthetic Medicine 13 | mL | 1 | 5 |
| Synthetic Medicine 14 | vials | 0 | 0 |
| Synthetic Medicine 15 | inhalers | 0 | 0 |
| Synthetic Medicine 16 | tablets | 0 | 0 |
| Synthetic Medicine 17 | capsules | 0 | 0 |
| Synthetic Medicine 18 | mL | 0 | 0 |
| Synthetic Medicine 19 | vials | 0 | 0 |
| Synthetic Medicine 20 | inhalers | 0 | 0 |

### Batch totals and expiry

| Batch measure | Count or quantity |
|---|---:|
| Batches | 600 |
| Original quantity received across batches | 45,235 |
| Current on-hand across batches | 19 |
| Current reserved quantity | 0 |
| Current usable, unexpired quantity | 19 |
| Batches expired before the as-of date | 200 |
| Original receipts represented by expired batches | 18,795 |
| On-hand quantity remaining in expired batches | 0 |
| Batches expiring 1–30 days after the as-of date | 200 |
| Original receipts represented by those near-expiry batches | 14,079 |
| On-hand quantity in near-expiry batches | 0 |
| Batches expiring more than 30 days after the as-of date | 200 |
| On-hand quantity in those batches | 19 |
| Expiry write-offs recorded in inventory movements | 399 |

“Original receipts represented by expired/near-expiry batches” is a historical
batch attribute, **not** current expired or at-risk stock. All 200 batches
expiring within 30 days have zero on hand. Thus the dataset has upcoming
expiry dates, but no remaining near-expiry quantity to act on.

The current 19 units are 14 tablets and 5 mL. Current reserved quantity is zero
in every batch, so reservations do not explain the near-universal usable-stock
result. There is no separate damaged, quarantined, or unavailable inventory
state in the schema.

## 2. Inventory generation trace and root cause

The source generator first creates daily requested demand, then generates
three batches per facility–medicine pair and replays receipts, expiry, and
FEFO issues chronologically. Fulfilled demand is derived from available batch
stock; it is not generated independently. Batch on-hand is the final balance,
while movements are the audit trail.

For the 90-day default configuration, each combination receives:

1. Opening stock on day 0, sized to approximately 22 average-demand days.
2. A receipt on day 30, sized to approximately 16 average-demand days.
3. A receipt on day 60, sized to approximately 14 average-demand days.

Each amount is perturbed by a random factor from 0.7 to 1.3. That is nominally
about **52 demand-days of supply spread over 90 demand-days**, with no further
replenishment. The first batch expires on day 30; the second expires 1–30 days
after the as-of date; the third expires 180 days after it. Demand can also
increase over the history, and intermittent demand can produce large spikes.

The persisted quantities corroborate this as the root cause:

- Requested demand: **79,390**.
- Fulfilled demand: **44,817**.
- Unfulfilled requested demand: **34,573**.
- Opening stock plus subsequent receipts: **45,235**.
- Fulfillment by successive 30-day periods: **18,254**, **14,169**, and
  **12,394**; unfulfilled requested demand grew from **5,791** to **11,836**
  to **16,946** over those same periods.
- Of the 200 combinations with issue movements, the last issue was before
  the as-of date in **199**; one had an issue on the as-of date.

The raw sums above combine different medicine units and are useful only as
bookkeeping evidence, not as a meaningful cross-product physical total.
Comparisons within a facility–medicine pair are unit-consistent.

### Reconciliation and bug assessment

The aggregate movement balance reconciles exactly:

`45,235 opening/receipt quantity = 44,817 issued + 399 expiry write-offs + 19 ending on-hand`

This balances exactly. The persisted movement counts are 200 opening records,
400 receipt records, 8,167 issue records, and 34 expiry records (8,801 total).
The validator also checks receipt-to-batch matching, movement balance for each
batch, issue-to-fulfillment reconciliation, and that fulfilled demand does not
exceed requested demand. The stored database's `PRAGMA foreign_key_check`
returned no violations.

**Finding:** Near-universal depletion is caused primarily by the generated
replenishment quantities and schedule being too small for 90 days of generated
demand, with later-period demand growth contributing. It is not explained by
reserved stock, a stockout-service calculation bug, duplicate counting, or
unreconciled movements. Expiry write-offs occurred, but the 399 written-off
quantity is small relative to the cumulative demand gap; expiry is not the
primary cause.

## 3. Stock calculation cross-check

The stockout service calculates inventory from batch ending balances, not by
adding movements to batch quantities:

`usable = max(0, sum(unexpired quantity_on_hand) - sum(unexpired quantity_reserved))`

It includes batches whose expiry date is **on or after** 2026-12-01 and excludes
those with earlier expiry dates. This matches the generator and dataset
documentation convention that the expiry date is the last usable day.

Independent batch aggregation returned 19 usable units, matching the
stockout-service records. In this dataset:

- Expired batch on-hand is zero, so excluding expired stock removes no
  remaining quantity at the as-of date.
- Reserved stock is zero, so reservation exclusion also removes no quantity.
- The 19 unexpired on-hand units are included once.
- Movement totals reconcile to batch balances and are not double-counted.
- Batch, consumption, and movement quantities match each medicine's declared
  unit in the persisted validation logic.

Therefore the stockout service's inventory arithmetic is consistent with the
stored batch state. The extreme result is present in the generated inventory
itself.

## 4. Does the dataset support the challenge demonstrations?

| Challenge case | Evidence in current dataset | Assessment |
|---|---|---|
| Upcoming shortage | 198 pairs have zero usable stock; the forecast service reports 199 critical risks and 1 low risk. | **Yes, but overrepresented.** It demonstrates depletion, not a balanced range of shortage risk. |
| Approaching expiry | 200 batches expire within 30 days, but every one has zero on-hand quantity. | **No actionable expiry case.** Expiry dates exist, but no remaining quantity can be saved or redistributed. |
| Surplus donor and shortage receiver | Based on selected 14-day forecasts, only Medicine 11 has both a facility with forecast surplus and facilities with forecast shortage. | **Only a fragile candidate; not a credible safety-stock-preserving example.** |
| Feasible transfer with donor safety stock | Two available direct routes from Center 03 exist, but the only donor's forecast is zero because its latest requested demand is zero. | **Not robustly demonstrated.** The forecast-based safety buffer is zero, while recent observed demand implies the donor has no 7-day historical buffer available. |
| Procurement need | All 20 medicines have supplier coverage; supplier lead times range from 3–27 days and minimum order quantities from 1–5. There are no purchase orders. | **A need can be illustrated, but procurement planning is not implemented.** The network has no usable stock for 18 medicines. |

### Transfer diagnostic and its limitation

Using the selected 14-day forecast mechanically, Medicine 11 at Synthetic Care
Center 03 has 14 usable tablets and forecasts zero demand for both the next 7
and 14 days. The other facilities with projected 14-day demand have no stock.
This yields one medicine with a nominal forecast “surplus” and a shortage
elsewhere. Two available directed routes lead from Center 03:

| Route | Destination | Travel time | Capacity | Cost per unit | Destination forecast demand over 14 days |
|---|---|---:|---:|---:|---:|
| route-0008 | Synthetic Care Center 04 | 13.48 hours | 339 units/period | 1.39 | 168 tablets |
| route-0009 | Synthetic Care Center 08 | 13.82 hours | 320 units/period | 0.16 | 48 tablets |

Under the selected forecast, either route could carry up to the donor's full
14 tablets as an **individual alternative**; the same 14 tablets cannot be
sent on both routes. This is not a robust transfer recommendation:

- Center 03 requested **30 tablets in the last seven observed days** and
  **387 tablets in the full 90 days** (4.30/day average).
- Its most recent daily request was zero, so the selected naive method repeats
  zero demand for all forecast days.
- A seven-day safety buffer based even on its full-history average is about
  **30.1 tablets**, greater than its 14 usable tablets. On observed last-week
  demand, it requested 30 tablets, also greater than the available stock.

Thus a zero safety-stock requirement makes the candidate appear feasible only
because of a zero-valued point forecast. A nonzero historical-demand safety
buffer leaves no transferable surplus. Route records are directed synthetic
travel-time/capacity data; facilities have no coordinates, so the audit
cannot establish geographic nearness. No transfer optimizer or approval
workflow exists yet.

### Concrete examples

| Example | Stored and computed evidence |
|---|---|
| Synthetic Care Center 04 / Synthetic Medicine 11 | 0 usable tablets; selected naive forecast is 12/day, 168 tablets over 14 days; risk is critical and the service estimates immediate stockout on 2026-12-01. |
| Synthetic Care Center 05 / Synthetic Medicine 13 | 5 usable mL versus 126 mL forecast over 14 days (9/day); risk is critical, estimated stockout is 2026-12-02, and forecast-horizon unmet demand is 121 mL. No other facility holds usable stock of this medicine. |
| Synthetic Care Center 03 / Synthetic Medicine 11 | 14 usable tablets, but a zero-demand naive forecast despite 30 requested tablets in the latest seven days. It is classified low risk by the forecast service; this is a false-surplus warning for transfer planning, not evidence of a safe donor. |
| Synthetic Care Center 04 / Synthetic Medicine 11, batch `SYN-BDF003-000212` | Expires 2026-12-03, but has 0 on-hand from its original 120 tablets. It is an approaching expiry date, not a recoverable expiry surplus. |

## 5. Recommendations for a later data-generation revision

1. Size and schedule receipts against the full generated demand trajectory, not
   fixed aggregate coverage days that total less than the simulation horizon.
   Keep stock replay, FEFO, fulfillment, and movement reconciliation intact.
2. Deliberately include a controlled mixture of ending states: healthy stock,
   genuine short cover, and a small set of positive at-risk expiry batches.
   Derive all results from those persisted records rather than hardcoding
   dashboard metrics.
3. Include at least one donor with usable surplus **after** a documented
   nonzero safety-stock calculation, a receiver with a forecast gap, and an
   available route with sufficient capacity and arrival before relevant batch
   expiry. Test that transfer feasibility against demand history as well as a
   point forecast.
4. Preserve at least one network-wide procurement gap with supplier coverage
   and lead-time evidence, without counting received orders as inbound supply
   twice.
5. Add a few nonzero reservations if reservation-exclusion behavior is meant
   to be demonstrated by the default dataset.
6. Re-run the same batch, demand, movement, and stock-service reconciliation
   tests after revising the synthetic scenario; do not tune only the final
   headline risk counts.

These are recommendations only. No generator, source, or database changes
were made as part of this audit.

## 6. Limitations and unresolved data-model risks

- The demand process, batch sizing, costs, lead times, and routes are
  synthetic and are not calibrated against real facilities.
- Requested demand is generated independently of what the facility can
  fulfill, which is appropriate for exposing unmet demand in this simulation
  but is not evidence of real-world consumption.
- Reservations are an ending snapshot rather than dated inventory events.
- Receipts are represented by batches and movements but are not linked to
  purchase orders. The purchase-order table is empty, and incoming supply is
  not included in the stockout calculation.
- Route capacity is synthetic medicine units per planning period, not shared
  vehicle, weight, volume, packaging, or cold-chain capacity.
- The route graph lacks geographic coordinates, transfer handling rules, and
  actual dispatch timing. Travel time alone does not establish that a transfer
  is operationally safe or “nearby.”
- There is no inventory status for damaged, quarantined, or otherwise
  unavailable batches.
- The risk bands and forecasts are demonstrations, not clinically validated
  recommendations. In particular, the Medicine 11 donor example shows how an
  intermittent series ending in zero can make a naive forecast understate
  short-term donor demand.

## 7. Phase 3A after-generation comparison

The generator was revised to version `1.1.0` and the default configuration was
regenerated as dataset `synthetic-cbb0a795243c3f8d`, as of **2026-12-01**.
The prior Phase 1 dataset remains in the SQLite database for comparison. These
are actual persisted-dataset calculations; all quantities are synthetic and
span incompatible medicine units, so portfolio totals below are reconciliation
totals only.

### Inventory distribution

Stock-cover categories use the same audit definition as before: usable
inventory divided by 90-day mean requested demand; low is at most 2 days,
moderate is over 2 through 10 days, and high is over 10 days.

| Inventory state | Before (200 pairs) | After (200 pairs) |
|---|---:|---:|
| Zero usable stock | 198 (99%) | 33 (16.5%) |
| Positive usable stock | 2 (1%) | 167 (83.5%) |
| Low cover | 1 | 2 |
| Moderate cover | 1 | 37 |
| High cover | 0 | 128 |
| Critical stockout-risk records | 199 | 35 |
| High / medium / low risk records | 0 / 0 / 1 | 18 / 28 / 119 |

After regeneration there are **14,470** units on hand, **584** reserved, and
**13,886** unexpired usable. Ten expired batches have zero ending on-hand and
zero reserved quantities; the 724 unexpired batches hold 14,470 on hand, of
which 584 is reserved and 13,886 is usable. The ten expired batches represent
2,185 units originally received. Two positive-stock batches expire within 30
days.

#### Positive stock by facility

| Facility | Positive-stock pairs | Usable stock (mixed units) |
|---|---:|---:|
| Synthetic Care Center 01 | 15 | 1,914 |
| Synthetic Care Center 02 | 17 | 1,554 |
| Synthetic Care Center 03 | 16 | 1,013 |
| Synthetic Care Center 04 | 17 | 1,346 |
| Synthetic Care Center 05 | 17 | 1,477 |
| Synthetic Care Center 06 | 15 | 684 |
| Synthetic Care Center 07 | 18 | 1,238 |
| Synthetic Care Center 08 | 19 | 2,111 |
| Synthetic Care Center 09 | 18 | 1,339 |
| Synthetic Care Center 10 | 15 | 1,210 |

#### Positive stock by medicine

| Medicine | Unit | Facilities with positive stock | Network usable stock |
|---|---|---:|---:|
| Synthetic Medicine 01 | tablets | 9 | 794 |
| Synthetic Medicine 02 | capsules | 8 | 531 |
| Synthetic Medicine 03 | mL | 10 | 1,113 |
| Synthetic Medicine 04 | vials | 9 | 569 |
| Synthetic Medicine 05 | inhalers | 8 | 583 |
| Synthetic Medicine 06 | tablets | 9 | 868 |
| Synthetic Medicine 07 | capsules | 10 | 1,068 |
| Synthetic Medicine 08 | mL | 8 | 410 |
| Synthetic Medicine 09 | vials | 8 | 428 |
| Synthetic Medicine 10 | inhalers | 8 | 867 |
| Synthetic Medicine 11 | tablets | 9 | 719 |
| Synthetic Medicine 12 | capsules | 9 | 615 |
| Synthetic Medicine 13 | mL | 10 | 948 |
| Synthetic Medicine 14 | vials | 9 | 570 |
| Synthetic Medicine 15 | inhalers | 8 | 732 |
| Synthetic Medicine 16 | tablets | 8 | 801 |
| Synthetic Medicine 17 | capsules | 8 | 846 |
| Synthetic Medicine 18 | mL | 9 | 1,051 |
| Synthetic Medicine 19 | vials | 10 | 373 |
| Synthetic Medicine 20 | inhalers | 0 | 0 |

### Root cause and changes

The original root cause remains as diagnosed: its 90-day history received
approximately 52 demand-days of supply and had no replenishment after the
scheduled receipts. The movement replay and stockout batch calculation were
not the source of the 198 zero-stock pairs.

Version 1.1.0 now derives demand first, sizes varied opening lots and recurring
orders at demand-review points using supplier lead times and target cover, and
replays receipts, expiry, FEFO issues, and fulfillment chronologically. The
default run has 200 opening batches and **534 purchase-order-linked receipt
batches**. It contains 615 purchase orders: 534 received, 81 open, and none
cancelled. Total ordered quantity is 66,038; receipt batches reconcile to
56,413, with 71 short deliveries totalling 1,563 units. Eighty-nine received
orders arrived late (mean delay 6.54 days; maximum 10); five open orders were
overdue and are not treated as reliable near-term supply.

Demand and stock still reconcile: 73,654 requested units, 56,192 fulfilled,
17,462 unfulfilled; movement quantities are 15,130 opening + 56,413 receipt -
56,192 issue - 881 expiry = 14,470 ending on-hand. The generated database
passed dataset validation and `PRAGMA foreign_key_check` returned no rows.
There is no double counting: on-hand comes from ending batch balances, while
movements are the trail and open POs are separate future supply.

### Demonstrated cases from persisted records

1. **Upcoming stockout:** Synthetic Care Center 10 / Synthetic Medicine 01
   has 7 usable tablets against 110 forecast tablets over 14 days; the
   on-hand-only estimate is a stockout on **2026-12-02**. Its open 229-tablet
   order is expected **2026-12-08**, after the estimate.
2. **Healthy inventory:** Synthetic Care Center 10 / Synthetic Medicine 18
   has 300 usable mL and 116.67 forecast days of stock.
3. **Transfer donor and receiver:** Synthetic Care Center 08 can offer
   **87 mL** of Synthetic Medicine 13 to Synthetic Care Center 09. The donor
   has 215 usable mL and retains 34 mL safety stock; the receiver's net
   14-day shortage after its in-horizon open orders is 87 mL. The directed
   available route has 7.32-hour travel time and 242-unit capacity; arrival is
   estimated for 2026-12-02. This remains a proposal, not an approved transfer.
4. **Approaching expiry:** Synthetic Care Center 10 has batch
   `SYN-3C3F8D-000713` of Synthetic Medicine 13 with 160 mL on hand, 12
   reserved, and 148 mL unreserved. It expires on 2026-12-16; the documented
   forecast approximation estimates 28 mL remaining at expiry.
5. **Network procurement gap:** Synthetic Medicine 20 has no network usable
   inhalers, 666.75 forecast inhalers of 14-day demand, and 97 inhalers on
   non-overdue open orders due within the horizon. Estimated remaining gap:
   **569.75 inhalers**. The fastest supplier has a 6-day lead time and MOQ 3.

The persisted scenario report also counts **85 standalone candidate edges**
after accounting for in-horizon open orders at receivers, donor safety stock,
valid donor batches, route availability, and capacity. These edges are not a
joint solution: stock and route capacity can overlap across multiple
candidates. There are 31 zero-7-day-forecast pairs with positive recent
requested demand; the donor safety calculation uses recent history and flags
these cases rather than treating a zero forecast as sole evidence of surplus.

### Suitability and remaining caveats

The revised dataset now demonstrates shortages, healthy stock, conservative
transfer opportunities, positive near-expiry stock, and a network procurement
gap. The default is a **deterministic mixed-supply showcase profile**: specific
generator role rules intentionally create coverage cases. It is not a
statistically representative or naturally sampled healthcare network.

Forecast and stockout API results still exclude incoming orders. Scenario
coverage uses non-overdue open orders expected within 14 days for transfer
shortage and procurement-gap calculations, but does not calculate procurement
quantities or allocate transfers. The route graph lacks geographic coordinates
and operational constraints. Risk bands, safety-stock proxies, supply
patterns, and expiry estimates remain synthetic and non-clinically validated.
See [SYNTHETIC_SCENARIO_COVERAGE.md](./SYNTHETIC_SCENARIO_COVERAGE.md) for the
full generated report and further assumptions.
