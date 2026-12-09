# MediNexus AI — Forecasting and Stockout Methodology

## Scope and input data

This phase provides deterministic demand baselines and facility–medicine stockout estimates. It does not implement procurement, transfer planning, simulation, or an LLM. All current generated records are synthetic and are not clinically or operationally validated.

The forecast target is `daily_consumption.quantity_requested`, not `quantity_fulfilled`. Fulfilled quantities are censored by the synthetic inventory replay and would understate demand during stockouts. Histories are grouped by dataset, facility, and medicine, ordered by date, and kept in the medicine's declared `quantity_unit`. Missing records are not silently filled as zero; the Phase 1 generator supplies a complete daily series, and this service uses only the observations present.

The forecast generation date is the dataset's configured `as_of_date`, not the computer's current date. Daily predictions are nonnegative numeric quantities; methods may produce fractional expected demand.

## Forecast methods

All methods use recent **requested** daily demand and produce a daily horizon.

1. **Naive baseline:** repeat the last observed daily requested quantity for every forecast day.
2. **Moving average:** calculate the arithmetic mean of the most recent seven observations and repeat it for every forecast day. An all-zero window produces an all-zero prediction, including for intermittent series.
3. **Trend-adjusted moving average:** start with the recent seven-day mean. Estimate the ordinary-least-squares slope of demand against day index over those seven observations, then clip the slope to at most 25% of that mean per seven days. For lead day `h`, predict `max(0, mean + clipped_slope * h)`. This bounds the maximum trend contribution to approximately 50% of the recent mean over 14 days; it is a guardrail, not a learned trend model.

No complex ML method is presumed better. All three are evaluated against the naive baseline.

## Chronological evaluation and selection

Observations are never shuffled.

- A live forecast requires at least **28 daily observations**. Shorter histories return `insufficient` status, no predicted daily values, and no fabricated accuracy metrics.
- Method selection and a final comparison are reported only when at least **56 observations** are available.
- The final evaluation is a fixed-origin 14-day tail holdout. Every candidate is fitted to observations strictly before the test window and evaluated on the same later 14 days.
- To avoid using the reported test period to choose the forecast method, method selection uses a separate, earlier 14-day validation window. At least 28 still-earlier observations are used to fit each candidate. The method with the lowest validation MAE is selected; ties retain enum order (`naive`, `moving_average`, `trend_adjusted_moving_average`).
- The final comparison metrics are then calculated independently on the later 14-day test window. The forecast for the next period uses the selected method refit on all observations available as of the dataset date.
- With 28–55 observations, the seven-day moving average is used as a transparent fallback, but no validation/test comparison is claimed. This is not a reliability guarantee.

The API reports training/test and validation dates and counts, per-method metrics on the final holdout, selection-window metrics, and the selected method's final-holdout metrics.

## Rolling-origin backtest

The Evaluation Lab also reports a separate expanding-window backtest. It starts with 28 training observations, forecasts the next 14 days, advances 14 days, and repeats only while a complete future window remains. Each test window is non-overlapping; every prediction uses only observations before that window's origin. At least two origins are required, so at least 56 complete daily observations are needed. With 90 observations, four origins evaluate 56 distinct days and leave the final six days unused rather than create a partial test window.

All three existing methods are compared on the same origin windows. `moving_average` is exactly the simple seven-day moving-average (SMA-7) baseline; it is not recomputed as a separate algorithm. The reported difference is method MAE/RMSE minus SMA-7 MAE/RMSE, so negative values are lower errors for that measured synthetic sample and positive values are higher errors. No method is selected from these backtest results.

For each facility–medicine series, errors are calculated over its distinct test observations across origins. Results are then macro-averaged per series within each quantity unit. No errors or quantities are pooled across unlike medicine units. If history is incomplete or does not yield two complete origins, the service returns an insufficient-history reason and no rolling metrics.

## Metrics

For actual values `y` and predictions `p` over `n` observations:

- **MAE** = `sum(abs(p - y)) / n`
- **RMSE** = `sqrt(sum((p - y)^2) / n)`
- **WAPE** = `sum(abs(p - y)) / sum(y)`

If total actual demand is zero, WAPE is undefined and returned as `null` with `wape_defined: false`; it is not replaced with zero. MAE and RMSE remain defined. The service reports per-series evaluation metrics so values in different medicine units are not pooled or summed across products. Any portfolio-level comparison must explicitly explain how it aggregates unit-specific errors.

## Forecast response

`GET /api/v1/forecasts` supports `horizon=7` or `horizon=14` (default 14), facility and medicine filters, risk-level filtering, and an optional dataset ID. Each record includes facility/medicine IDs and names, quantity unit, selected method, as-of generation date, daily predicted demand, 7- and 14-day totals, historical daily average, evaluation metrics/comparison when available, history sufficiency, and limitations.

The 7-day endpoint view still computes the 14-day risk classification and 7-/14-day totals consistently; it only truncates the returned daily points to seven. This avoids changing risk status when a caller changes the display horizon.

## Usable inventory and stockout estimate

For each facility–medicine pair, usable stock as of the dataset date is:

`sum(quantity_on_hand for batches with expires_on >= as_of_date) - sum(quantity_reserved for those same batches)`

The result is bounded below by zero. The schema currently has no separate damaged, quarantined, or unavailable inventory state. A batch expiring on the as-of date remains usable because the dataset's expiry convention treats expiry date as the last usable day. Expired batch balances are excluded.

The service computes **estimated days of stock** as usable stock divided by mean predicted daily demand over the next 14 days. If average predicted demand is zero, days of stock and stockout date are `null` (unless usable stock is already zero).

The **stockout date** is not derived from this ratio alone:

1. Simulate usable inventory depletion against each forecast day's predicted demand, in date order.
2. Record the first forecast date on which predicted demand exceeds remaining stock, and sum unmet demand over the modeled 14 days.
3. If stock remains after day 14 but the forecast mean is positive, continue a daily depletion projection at that constant mean to estimate a later stockout date. This tail projection does not add to the 14-day unmet-demand figure.
4. If stock reaches exactly zero at the end of the modeled horizon, the estimated first subsequent stockout is the following day under the positive-mean continuation assumption.
5. If usable stock is already zero, return an immediate stockout date equal to the as-of date. With no history, unmet demand remains unknown (`null`).

`expected_unmet_demand_over_forecast_horizon` is limited to unmet demand in the explicit forecast days (14 days for risk records); it is not an estimate of all future shortages.

The Phase 3A dataset contains linked purchase orders and replenishment receipts. The stockout API reports **both** a current on-hand-only risk view and a projected view that adds open orders with expected dates on or after the as-of date. Received quantities are represented in batches and are never added again. Overdue open orders are reported separately and are excluded from projected inbound.

## Risk thresholds

These are configurable demonstration heuristics based on estimated days of stock, not clinically validated thresholds. The defaults are held in `RiskThresholdConfig`; pass a validated instance to `create_app(..., risk_thresholds=...)` or to the analytics service functions to override them:

| Category | Rule |
|---|---|
| Critical | Usable stock is zero, or estimated days of stock are at most 2 |
| High | More than 2 and at most 5 days |
| Medium | More than 5 and at most 10 days |
| Low | More than 10 days, or zero predicted demand with positive usable stock |
| Insufficient data | Fewer than 28 observations when usable stock is positive |

Zero usable stock remains critical even if the historical demand series is insufficient; the response separately labels demand history as insufficient. The risk explanation is assembled deterministically from the calculated inventory, forecast, date, and history values. It includes recent trend direction, active reserved quantity excluded, expired quantity excluded, and observation count. No LLM is used.

## Limitations

- The Phase 1 history is 90 days of synthetic requested demand; its profile shapes and quantities are not calibrated to real facilities.
- With limited data, intermittent demand can produce unstable means, and the trend cap does not create statistical confidence intervals.
- A single holdout is useful for a reproducible baseline comparison but cannot establish generalization across seasons, facilities, or real medicine supply chains.
- WAPE is unit-specific and can be undefined for zero-demand series. Compare models within series or report a clearly defined aggregation; do not combine tablet, vial, and mL errors as if equivalent.
- The service does not model demand substitution, prescriptions, case mix, shelf-life handling restrictions, batch quarantine, cold-chain constraints, or inbound ETA revisions. Open overdue orders are not assumed to arrive. Transfer edges are independent proposals and procurement recommendations are advisory only.
- Risk categories and date estimates are operational illustrations only and must not be interpreted as clinical advice.

## Phase 2 baseline run (before the Phase 3A inventory revision)

The implementation was run against the persisted default synthetic dataset `synthetic-a0e5521397bdf003`, as of `2026-12-01`. This is a reproducible prototype check, not external validation.

- **200** facility–medicine combinations were forecast and evaluated; all had 90 observations and passed the 28-observation sufficiency threshold.
- All three methods were compared on the same independent final 14-day test window (`2026-11-18`–`2026-12-01`). The selection window was the preceding 14 days (`2026-11-04`–`2026-11-17`); the validation fit used the earlier 62 observations.
- Method selection on the earlier validation window chose naive for 115 series, seven-day moving average for 65, and trend-adjusted moving average for 20.
- Macro-averaged per-series final-test scores were:

| Method | Mean series MAE | Mean series RMSE | Mean series WAPE |
|---|---:|---:|---:|
| Naive | 3.0029 | 4.0000 | 0.8241 (82.41%) |
| Seven-day moving average | 2.5795 | 3.0213 | 0.7326 (73.26%) |
| Trend-adjusted moving average | 2.8277 | 3.3262 | 0.7557 (75.57%) |

These are unweighted macro averages over 200 unit-specific series; quantities such as tablets, capsules, and mL are not pooled. WAPE is unitless but is still averaged per series. On this generated dataset the moving average had the lowest macro-average error on the test window, but the earlier validation stage selected naive for most individual series. This variation is why the service selects per series using validation and does not claim that a method is universally superior.

Stockout-risk records for the same run were **199 critical, 0 high, 0 medium, 1 low, and 0 insufficient-data**. Of the 199 critical records, 198 had zero usable stock and one had positive stock with at most two estimated days of supply. This unusually high critical count reflects the generated data's depleted ending inventories; it is not a realistic population estimate. The one low-risk record has positive usable stock and zero forecast demand.

Three computed critical examples:

| Facility / medicine | Selected method | Usable stock | Average forecast/day | 7-day / 14-day demand | Stockout date | Unmet demand in 14 days |
|---|---|---:|---:|---:|---|---:|
| Synthetic Care Center 01 / Synthetic Medicine 01 | Moving average | 0 tablets | 6.0000 tablets | 42 / 84 tablets | 2026-12-01 (immediate) | 84 tablets |
| Synthetic Care Center 01 / Synthetic Medicine 02 | Naive | 0 capsules | 5.0000 capsules | 35 / 70 capsules | 2026-12-01 (immediate) | 70 capsules |
| Synthetic Care Center 01 / Synthetic Medicine 03 | Trend-adjusted moving average | 0 mL | 1.7781 mL | 14.5714 / 24.8929 mL | 2026-12-01 (immediate) | 24.8929 mL |

All records remain synthetic. The near-universal zero usable-stock outcome should be reviewed as a Phase 1 generator limitation before presenting the risk distribution as a representative scenario.

## Forecast check on the Phase 3A dataset

The Phase 3A historical check used `synthetic-cbb0a795243c3f8d`, generator
1.1.0, seed 42 and as-of date `2026-12-01`. It is not the current generator
1.4.0 baseline. The same chronological evaluation design was run across 200
facility–medicine combinations, each with 90 requested-demand observations. The stockout API reports current usable-inventory risk and a separate projected view that includes only confirmed, non-overdue open purchase orders. The risk counts below describe current usable inventory versus forecast demand.

Validation selected naive for 111 series, seven-day moving average for 72, and trend-adjusted moving average for 17. Macro-average per-series final 14-day holdout metrics were:

| Method | Mean series MAE | Mean series RMSE | Mean series WAPE |
|---|---:|---:|---:|
| Naive | 2.5529 | 3.4907 | 70.49% |
| Seven-day moving average | 2.2942 | 2.7318 | 71.40% |
| Trend-adjusted moving average | 2.4626 | 2.9674 | 72.77% |

These are unweighted averages of unit-specific series metrics. The moving average has the lowest mean MAE and RMSE, while naive has the lowest mean WAPE; no method is uniformly best. The risk distribution is **35 critical, 18 high, 28 medium, 119 low, and 0 insufficient-data**. This distribution is still a synthetic demonstration, not an estimate of real facility risk. The scenario coverage report contains the actual stockout, healthy-stock, transfer, expiry, and procurement examples from this dataset.

## Phase 3B supply-intelligence check

The historical persisted `synthetic-cbb0a795243c3f8d` dataset was queried with
the reusable inventory-position, expiry, transfer-eligibility, and procurement
services:

- 200 facility–medicine positions, including 7,509 confirmed inbound units and 553 overdue open-order units.
- 31 positions applied the positive-recent-demand safeguard because the raw selected forecast was zero.
- 734 batch records: 10 expired, 3 within 7 days, 10 within 30 days, and 7 within 60 days.
- 125 independent eligible transfer edges and 1,675 rejected pair candidates. Eligible edges do not represent an allocation and do not mutate stock.
- 4 medicine-level procurement gaps with 947 suggested units in total.

These figures are direct calculations from the synthetic persisted dataset. The 125 edges include routes and batch validity checks but are independent proposals; shared donor quantity and route capacity are not globally allocated in this phase.
