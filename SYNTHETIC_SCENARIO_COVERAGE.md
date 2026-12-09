# Synthetic Scenario Coverage Report

## Dataset and scope

This report describes a historical generator 1.1.0 dataset and is not the
current generator 1.4.0 baseline.

- Dataset ID: `synthetic-cbb0a795243c3f8d`
- As-of date: 2026-12-01
- Facilities / medicines: 10 / 20
- All source records are synthetic. Examples below are calculated from the persisted dataset and the stockout/forecast services.

## Coverage summary

| Measure | Actual result |
|---|---:|
| Facility–medicine combinations with zero usable stock | 33 |
| Combinations with positive usable stock | 167 |
| Stockout-risk records | critical: 35, high: 18, low: 119, medium: 28 |
| Standalone transfer candidate edges passing inventory, safety, batch-date, route, and capacity checks | 85 |
| Zero 7-day forecast pairs with positive requested demand in the last 14 days (conservatively flagged) | 31 |
| Positive-stock batches expiring within 30 days | 2 |
| Expired batches at the as-of date | 10 |
| Actual expiry write-off movement quantity | 881 |
| Purchase orders: total / received / open | 615 / 534 / 81 |
| Delayed or overdue-open orders | 94 |
| Received orders with a short delivery | 71 |
| Medicines with a forecast-based network procurement gap | 1 |

Transfer candidates are **standalone edges**, not a jointly allocated plan. A donor’s stock can appear in more than one edge; an optimizer must enforce shared donor and route capacity across selected transfers.

## Deterministic demand and safety assumptions

- Receiver shortage is `max(0, forecast demand over 14 days - current usable inventory - non-overdue open orders due within 14 days)`.
- Donor safety stock is the maximum of the selected forecast’s next-7-day demand, requested demand in the latest 7 days, and half the latest 14-day requested demand (a rounded 7-day recent-demand proxy).
- A zero 7-day forecast with positive recent requested demand is flagged; the safety buffer still uses observed demand and a zero forecast alone cannot create a transferable surplus.
- Candidate quantity is the integer minimum of donor stock above safety, receiver shortage, available route capacity, and unreserved donor batch quantity valid on arrival.
- Arrival date is the dataset as-of date plus the ceiling of route travel hours divided by 24. This is a deterministic demonstration rule, not dispatch planning.
- Procurement compares network usable inventory plus open, non-overdue orders expected within 14 days against the sum of facility 14-day forecasts. Overdue open orders are not treated as reliable in-horizon supply.
- Expiry exposure is an estimate: unreserved batch stock less the forecasted demand at that facility through the expiry date, floored at zero. It is not a guaranteed wastage quantity.

## 1. Upcoming stockout

| Facility | Medicine | Usable stock | Forecast demand (14 days) | Estimated stockout | Risk |
|---|---|---:|---:|---|---|
| Synthetic Care Center 10 | Synthetic Medicine 01 | 7 tablets | 110.00 tablets | 2026-12-02 | critical |

The stockout service excludes incoming orders. Open orders for this pair: 229 tablets expected 2026-12-08 (open). These expected dates are not modeled in its stockout date.

## 2. Healthy inventory

The example below has at least 14 estimated days of stock using the selected forecast.

| Facility | Medicine | Usable stock | Forecast average/day | Estimated days of stock |
|---|---|---:|---:|---:|
| Synthetic Care Center 10 | Synthetic Medicine 18 | 300 mL | 2.57 mL/day | 116.67 |

## 3–4. Transferable donor surplus and same-medicine receiver shortage

The first rows below are distinct-medicine examples among the 85 eligible standalone edges.

| Medicine | Donor | Receiver | Candidate quantity | Donor stock / safety retained | Receiver 14-day shortage after inbound | Available route | Transit | Capacity | Arrival |
|---|---|---|---:|---|---:|---|---:|---:|---|
| Synthetic Medicine 13 | Synthetic Care Center 08 | Synthetic Care Center 09 | 87 mL | 215 usable; 34 retained | 87.00 mL after 0 inbound | synthetic-cbb0a795243c3f8d-route-0023 | 7.32 h | 242 | 2026-12-02 |
| Synthetic Medicine 14 | Synthetic Care Center 02 | Synthetic Care Center 07 | 85 vials | 110 usable; 25 retained | 105.00 vials after 0 inbound | synthetic-cbb0a795243c3f8d-route-0006 | 15.21 h | 184 | 2026-12-02 |
| Synthetic Medicine 05 | Synthetic Care Center 05 | Synthetic Care Center 06 | 77 inhalers | 98 usable; 21 retained | 276.00 inhalers after 18 inbound | synthetic-cbb0a795243c3f8d-route-0016 | 1.50 h | 267 | 2026-12-02 |

These are synthetic proposals for evaluation only. No inventory is changed and no transfer is approved.

## 5. Approaching-expiry batch

| Facility | Medicine | Batch | On hand | Reserved | Unreserved stock | Expires | Forecast demand before expiry | Estimated remainder at expiry |
|---|---|---|---:|---:|---:|---|---:|---:|
| Synthetic Care Center 10 | Synthetic Medicine 13 | `SYN-3C3F8D-000713` | 160 mL | 12 | 148 mL | 2026-12-16 | 120.00 mL | 28.00 mL |

Expired batches are written off through `expiry` inventory movements; their ending on-hand balance is zero. The report counts actual expiry movement quantities rather than treating original batch receipts as wastage.

## 6. Network procurement gap

| Medicine | Network usable stock | Forecast demand (14 days) | Non-overdue open inbound due in horizon | Estimated gap | Fastest supplier lead time | Minimum order quantity | Overdue open quantity not counted |
|---|---:|---:|---:|---:|---:|---:|---:|
| Synthetic Medicine 20 | 0 inhalers | 666.75 inhalers | 97 inhalers | 569.75 inhalers | 6 days | 3 inhalers | 0 inhalers |

This is a demonstrated network gap, not an implemented procurement recommendation. No purchase quantity is automatically calculated or ordered.

## Limitations

- The risk thresholds, selected forecasts, demand proxy for safety stock, and 14-day planning horizon are illustrative, not clinically validated.
- Routes, supplier performance, and data are synthetic. Route travel time does not establish geographic proximity or real operational availability.
- The candidate list does not solve allocation conflicts between transfers.
- Open orders do not carry a revised estimated arrival date after a delay; overdue quantities are conservatively excluded from in-horizon supply.
