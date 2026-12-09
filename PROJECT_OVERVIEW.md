# MediNexus AI — Project Overview

**Tagline:** Monitor shortage risk. Surface expiry exposure. Support decisions.

## Problem statement

Healthcare facilities can lack timely, actionable visibility into medicine demand, usable stock, batch expiry, supplier lead times, and nearby facilities that may be able to help. Static reorder points and disconnected inventory records can therefore contribute to avoidable stockouts, expired surplus, and unnecessary procurement.

MediNexus AI is a decision-support prototype for exploring these risks with reproducible synthetic data. Its forecasts and recommendations are analytical estimates, not clinical advice or proof of real-world effectiveness.

## Product vision

Give supply and pharmacy teams a shared, explainable view of what may run short, what may expire, and which actions are worth reviewing. Connect forecasts to traceable inventory and logistics inputs, and let users compare intervention strategies in a controlled simulation.

## Target users

- **Facility pharmacists and inventory managers:** monitor stock, expiry, and replenishment.
- **Regional supply coordinators:** review possible transfers between facilities.
- **Procurement teams:** plan purchases against demand and supplier lead times.
- **Researchers and hackathon judges:** inspect assumptions and compare policies in CrisisLab.

These are intended user groups for the prototype, not confirmed customers.

## Core features

1. **Predictive stockout intelligence**
   - Forecast daily demand over a configurable planning horizon.
   - Calculate days of stock from usable on-hand quantity and forecast demand.
   - Estimate stockout dates and classify risk using documented thresholds.
2. **Expiry intelligence**
   - Track inventory by batch, expiry date, and quantity.
   - Estimate quantities likely to remain unused before expiry.
   - Suggest first-expiry-first-out (FEFO) issue order and review actions.
3. **Resource redistribution**
   - Identify potential donors and receivers from forecast demand and usable stock.
   - Propose transfers subject to donor safety stock, batch expiry, route time, and route capacity.
   - Require a human decision; the system never approves or dispatches a transfer.
4. **Procurement planning**
   - Estimate a target quantity from forecast demand over supplier lead time and a review buffer, plus safety stock, less usable inventory and confirmed inbound supply.
   - Show the inputs and assumptions behind each estimate; users retain purchasing authority.
5. **AI decision intelligence**
   - Present concise explanations assembled from actual forecast, inventory, route, and optimization outputs.
   - Keep deterministic calculations authoritative. If an optional language-model service is not configured, show a deterministic explanation rather than fabricate an answer.
6. **CrisisLab**
   - Simulate demand spikes, supplier delays, route disruptions, approaching expiry, and facility disruptions.
   - Compare no intervention, greedy/nearest-facility redistribution, and constraint-aware optimization under the same scenario.

## Unique innovations

- A closed decision loop connecting demand risk, batch expiry, logistics feasibility, and procurement rather than presenting disconnected charts.
- CrisisLab makes policy trade-offs visible by reporting unmet demand, expired/wasted quantity, transport cost, and service level side by side.
- Recommendation explanations reference the measured inputs and constraints that produced them.
- Synthetic data generation uses a fixed seed and is visibly labeled as synthetic, making demonstrations repeatable without implying access to patient or facility data.

## Scope and limitations

### Hackathon MVP includes

- 8–10 synthetic facilities, 15–20 essential-medicine catalog entries, approximately 90 days of daily consumption, batches, suppliers, and a small transport network.
- A single-user dashboard, analytical API, recommendations requiring review, and repeatable scenario comparisons.
- Deterministic baseline forecasting and a constraint-aware transfer planner.

### Explicitly out of scope

- Clinical decision-making, patient-level data, real purchasing, automatic transfer approval or dispatch, live supplier integrations, route navigation, and production-grade authentication or multi-tenant controls.
- Claims of clinical validation, operational validation, or real-world deployment.
- A general-purpose autonomous AI agent.

### Important limitations and assumptions

- Ninety days is short for learning seasonality or unusual annual patterns. Forecasts should be compared with simple baselines and labeled as uncertain.
- Synthetic consumption cannot establish real facility behavior, and generated correlations should not be presented as evidence.
- Stockout dates depend on the forecast horizon, stock usability, and assumptions about inbound supply and demand fulfillment.
- “Waste avoided” in a simulation is an estimate based on modeled expiry and consumption, not observed savings.
- Synthetic impact-simulation measurements are experimental assumptions,
  not real-world transfer outcomes or healthcare impact.
- Transfer feasibility is an estimate; actual handling rules, licensing, cold-chain requirements, and local policies require domain review before any real-world use.
