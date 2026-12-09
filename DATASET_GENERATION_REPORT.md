# MediNexus AI — Synthetic Dataset Generation Report

## Result

This is a historical Phase 3A report. It records generator `1.1.0`; it is not
a description of the current generator `1.4.0` baseline.

The Phase 3A default dataset was regenerated and validated. It is a deterministic mixed-supply **showcase profile**: generator role rules deliberately produce different stock outcomes, late/partial deliveries, expiry exposure, and a network procurement gap. Those rules are synthetic scenario design, not patterns inferred from real healthcare facilities.

| Property | Result |
|---|---|
| Dataset ID | `synthetic-cbb0a795243c3f8d` |
| Generator version | `1.1.0` |
| Seed | `42` |
| As-of date | `2026-12-01` |
| Historical period | `2026-09-03` through `2026-12-01` (90 days) |
| Generation timestamp | `2026-12-06T12:17:46.527321+00:00` |
| Synthetic-data indicator | `true` |
| Validation status | Passed |

## Persisted records and replenishment

| Table or record type | Rows / quantity |
|---|---:|
| Facilities | 10 |
| Medicines | 20 |
| Suppliers | 5 |
| Supplier–medicine links | 100 |
| Inventory batches | 734 |
| Opening-stock batches | 200 |
| PO-linked receipt batches | 534 |
| Daily consumption observations | 18,000 |
| Directed transport routes | 29 |
| Purchase orders | 615 |
| Inventory movements | 11,722 |

Purchase-order states are **534 received**, **81 open**, and **0 cancelled**. Total ordered quantity is 66,038 medicine-specific units; linked receipts total 56,413 units. The 71 short-delivered received orders account for 1,563 unreceived units. Of the 534 received orders, 89 arrived after their expected date, with an average delay of 6.54 days (maximum 10). Five open orders were overdue at the as-of date and are conservatively excluded from in-horizon incoming supply. Supplier lead times range from 3 to 27 days (mean 14.75); minimum order quantities range from 1 to 5.

PO-linked receipt batches are the source of physical replenishment. Open orders are not added to batch on-hand quantities. Each receipt batch is linked to one received order; actual receipts are summed from those batches, and validation rejects receipts above the order quantity.

## Inventory and demand reconciliation

All counts below are computed from the persisted dataset. Stock-cover bands use each pair's 90-day mean **requested** demand: low is at most 2 days, moderate is over 2 through 10 days, and high is over 10 days. These bands are descriptive, not clinically validated.

| Inventory state | Facility–medicine pairs |
|---|---:|
| Zero usable stock | 33 |
| Positive usable stock | 167 |
| Low cover | 2 |
| Moderate cover | 37 |
| High cover | 128 |

| End-of-period batch quantity | Amount |
|---|---:|
| Total on hand | 14,470 |
| Reserved | 584 |
| Unexpired usable stock | 13,886 |
| Expired-batch on hand | 0 |
| Unexpired-batch on hand | 14,470 |
| Unexpired-batch reserved | 584 |

The arithmetic totals above span tablets, capsules, mL, vials, and inhalers; they are reconciliation totals only and are not comparable physical units. There are 10 expired batches (2,185 units originally received) and 724 batches unexpired at the as-of date. Two positive-stock batches expire within 30 days.

The 18,000 demand rows contain 73,654 requested units and 56,192 fulfilled units; 17,462 requested units were unfulfilled. Fulfilled demand exactly reconciles to issue movements. Inventory movements total 15,130 opening units and 56,413 receipt units, offset by 56,192 issue units and 881 expiry-write-off units:

`15,130 + 56,413 - 56,192 - 881 = 14,470 ending on-hand units`

Expired balances are written off on the day after their expiry date (the expiry date is the last usable day). All 10 expired batches have zero ending stock. Inventory is replayed chronologically and issued by FEFO; fulfilled demand is derived from stock availability rather than generated independently.

## Forecast and scenario coverage

The Phase 2 stockout service evaluated 200 facility–medicine combinations against the new dataset. Its current-stock risk counts are **35 critical, 18 high, 28 medium, and 119 low**. It does not account for incoming purchase orders; these are on-hand-only risk estimates. Forecast evaluation selected naive for 111 series, seven-day moving average for 72, and trend-adjusted moving average for 17. On the independent 14-day test window, mean per-series MAE was 2.5529 for naive, 2.2942 for moving average, and 2.4626 for trend-adjusted moving average. These results are synthetic and are not a claim of real-world forecasting accuracy.

The generated scenario-coverage analysis found:

- **85** standalone donor-to-receiver candidate edges after preserving donor safety stock, checking usable donor batches through arrival, enforcing directed route availability/capacity, and subtracting non-overdue open orders due within 14 days from receiver need.
- **31** pairs with a zero 7-day forecast but positive requested demand in the latest 14 days; recent demand is used in the donor safety buffer, and such cases are flagged.
- **2** positive-stock batches expiring within 30 days; the largest example has 148 unreserved mL and estimated remainder of 28 mL at expiry under the documented demand approximation.
- **1** medicine with an estimated 14-day network procurement gap after known near-term inbound: Synthetic Medicine 20 has 0 usable inhalers, 666.75 forecast inhalers of demand, 97 inhalers on open orders due within 14 days, and an estimated remaining gap of 569.75 inhalers.
- An upcoming stockout example: Synthetic Care Center 10 has 7 usable tablets of Synthetic Medicine 01 against 110 forecast tablets over 14 days; estimated stockout is 2026-12-02. Its open 229-tablet order is expected 2026-12-08, after that stockout estimate.
- A healthy-stock example: Synthetic Care Center 10 has 300 usable mL of Synthetic Medicine 18, or 116.67 estimated days at the selected forecast rate.

The generated coverage report contains the actual examples, route details, transfer quantities, purchase-order status, and limitations: [SYNTHETIC_SCENARIO_COVERAGE.md](./SYNTHETIC_SCENARIO_COVERAGE.md).

## Verification

- `py -3.12 -m scripts.generate_dataset` completed and reported **validation passed**.
- `py -3.12 -m scripts.generate_scenario_coverage --dataset-id synthetic-cbb0a795243c3f8d` generated the scenario report from persisted rows.
- The complete backend suite passed after implementation: **52 passed**, with one upstream Starlette/AnyIO deprecation warning.
- The generator validator passed during atomic generation; `PRAGMA foreign_key_check` returned no violations.
- Tests use temporary SQLite databases. Same seed, configuration, and generator version reproduce the same logical dataset; generation timestamp is metadata and changes on a subsequent generation.

## Important decisions and limitations

- Generation order is catalogs → requested-demand series → opening stock and supplier orders → chronological receipts, expiry write-offs, FEFO issues, and fulfillment. This prevents unrelated random inventory and consumption totals.
- The default uses deterministic role assignments for the transfer, shortage, healthy-stock, expiry, and procurement-gap examples. They are part of the versioned synthetic generator and are not empirical prevalence claims or manually edited inventory rows.
- The batch ending balance is the physical inventory source of truth. Movements are the audit trail; purchase-order receipts are linked to batches and are not counted a second time.
- Stockout API forecasts still exclude incoming orders. The coverage analysis separately recognizes non-overdue open orders expected within 14 days for transfer and procurement gap estimates. Overdue open orders have no revised ETA and are not trusted as near-term supply.
- Transfer-candidate edges are independent examples, not a simultaneous allocation. A future optimizer must prevent double-allocation of donor quantities and route capacity.
- Route capacity, supplier reliability, demand, costs, and expiry patterns are synthetic. Route travel time does not establish geographic proximity, cold-chain suitability, licensing, or actual delivery feasibility.
- The 14-day shortage/procurement horizon, risk thresholds, safety-stock proxy, and estimated expiry remainder are demonstration assumptions, not clinical or operational recommendations.
