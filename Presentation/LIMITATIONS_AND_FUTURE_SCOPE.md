# Limitations and future scope

## Current status

MediNexus AI is a hackathon prototype using synthetic data. It is **not production-ready**, clinically validated, operationally validated, or evidence of real-world impact. All demonstrations must preserve that distinction.

## Limitations

### Data and generalization

- All facilities, medicines, demand, suppliers, batches, routes, costs, and disruptions are generated. They do not represent real institutions or typical medicine supply.
- Synthetic impact-simulation results are not genuine historical transfer
  outcomes. The full 30×3×8 experiment matrix was not completed, and no
  full-matrix impact percentage is reported.
- The default history is 90 days. It is too short to establish annual seasonality, rare-event behavior, or reliable generalization.
- Requested demand is synthetic; fulfilled demand is constrained by generated stock and is not a substitute for real demand records.
- There is no external validation cohort, prospective evaluation, statistical significance analysis, or independently replicated multi-site result.

### Forecasting

- Forecasts are deterministic naive, moving-average, and trend-adjusted moving-average baselines—not learned models.
- Risk cutoffs are configurable operational heuristics, not clinically validated thresholds.
- A fixed-origin chronological holdout is useful for reproducibility but does not prove robust forecast accuracy across time or facilities.
- Prediction intervals are not calibrated confidence estimates. Demand substitution, case mix, treatment protocols, and other clinical context are not modeled.

### Transfer optimizer

- The MILP objective weights and route capacity/cost inputs are demonstration assumptions.
- The model is a single planning-period allocation. It does not re-optimize future demand or model daily depletion, receiving-facility consumption, or later expiry.
- Real geography, vehicle routing, cold-chain, licensing, packaging, staff capacity, handling rules, and local transfer policy are not represented.
- Solver failure or infeasibility is surfaced; there is no validated fallback plan.
- Selected quantities are proposals, not booked or physically executable movements.

### CrisisLab and evaluation

- CrisisLab applies supported changes to an isolated snapshot and compares strategies for a single period. It does not produce a time-to-recovery trajectory.
- “Expiry rescue” is a modeled proxy, not measured wastage avoided. No real disposal or savings is verified.
- Evaluation results are tied to one synthetic dataset/run. Unsupported constraint ablations are marked unsupported rather than fabricated.
- Network service level is an unweighted mean over facility–medicine pairs. It is not a patient-weighted clinical measure.

### Human review and security

- Approval/rejection stores a review record only; it cannot change stock or execute a transfer.
- Reservation history and append-only protection are implemented for SQLite
  only, not other database dialects.
- Demo baseline restore is disabled unless explicitly enabled for an eligible
  isolated `medinexus-demo*.db` database.
- Local bearer-token mapping is a prototype gate, not enterprise SSO, managed identity, full RBAC, or a token lifecycle/revocation service.
- SQLite is suitable for the local single-user demonstration, not a production multi-user deployment.
- The rehearsal found that browser accessibility tooling could expose the value of a password input. Do not inspect, record, or snapshot the UI while a credential is present.
- Application audit rows are append-only through the application API, but direct privileged database access is not tamper-proof.

## Future scope

1. **Data governance:** define a lawful, privacy-protective path to governed, de-identified historical data; document provenance, units, missingness, and retention.
2. **Domain validation:** review inventory semantics, expiry conventions, risk thresholds, safety-stock rules, and workflow requirements with supply, pharmacy, clinical, and regulatory stakeholders.
3. **Forecast evaluation:** use rolling-origin backtests across independent periods and sites; report calibration, uncertainty, baselines, and subgroup/unit-level behavior.
4. **Operational optimization:** validate objective weights and add realistic route, handling, cold-chain, licensing, shared vehicle, and receiving constraints. Benchmark solver time and infeasibility handling.
5. **Simulation realism:** model daily receipts, consumption, depletion, expiry, and recovery; validate scenario inputs and compare against historical disruptions where authorized.
6. **Identity and audit:** introduce reviewed enterprise identity, least privilege, managed token/session lifecycle, transport security, monitoring, and tamper-evident audit storage before any deployment.
7. **Scalability and reliability:** load-test concurrent users and large datasets; assess database, migration, backup, access control, and recovery architecture.
8. **Prospective pilot gate:** only after independent technical, privacy, clinical, operational, security, and regulatory approval; measure outcomes prospectively and do not infer impact from synthetic runs.

## Safe presentation language

Say “synthetic scenario,” “modeled service level,” “optimizer recommendation,” and “recorded review decision.” Do not say “clinically validated,” “prevented stockouts,” “saved medicine,” “automatically transferred stock,” or “ready for production.”
