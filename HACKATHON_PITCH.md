# MediNexus AI — Hackathon Pitch

## Problem

Healthcare supply networks must balance medicine availability, expiry risk,
procurement lead times and disruptions. A local shortage can coexist with
surplus elsewhere, while a batch near expiry may not remain valid through a
transfer journey.

## Existing gap

Inventory snapshots alone do not show projected demand, confirmed incoming
supply, batch validity or how candidate transfers compete for donor stock and
route capacity. Recommendations also need a clear human decision trail.

## MediNexus solution

MediNexus AI is a prototype that connects synthetic demand forecasting,
inventory and expiry intelligence, constrained redistribution, disruption
simulation and human review in one evidence-led workflow. Its Demo Center
guides reviewers through the real application and shows the dataset and
service readiness checks.

## Key innovations

- **Predictive Stockout Intelligence:** chronological demand baselines are
  considered alongside usable stock and confirmed inbound supply.
- **Medicine Expiry Intelligence:** batch expiry context is exposed to help
  assess whether inventory can remain usable through a projected transfer.
- **Global Resource Optimization:** a constrained MILP is compared with
  greedy and do-nothing alternatives; recommendation evidence is retained.
- **CrisisLab:** supported supply disruptions are applied to an isolated
  snapshot for strategy comparison.
- **AI Decision Intelligence:** deterministic routing turns questions into
  evidence-linked calls to registered analyses. No LLM is configured.
- **Human Approval Workflow:** an operator can record an approval or
  rejection with a reason and audit event. Local bearer tokens map to fixed
  server-side operator identities; this is prototype authentication, not
  enterprise SSO.
- **Research Evaluation Lab:** forecasting, redistribution and disruption
  behavior can be rerun and inspected with dataset provenance.

## Technical implementation

The product uses React, TypeScript, Vite and Tailwind on the frontend, with a
FastAPI/Pydantic backend, SQLAlchemy services and SQLite persistence.
Forecasting and optimization reuse existing service implementations.
Evaluation runs are isolated from operational inventory. The deterministic
generator makes the synthetic baseline reproducible.

## Measured synthetic example

One saved run, `a554a693-de41-43ae-bae5-e706c8a54646`, used dataset
`synthetic-cbb0a795243c3f8d` (historical seed-42 verification on generator
1.1.0, as of 2026-12-01). This is not the current generator 1.4.0 baseline:

- 200 facility–medicine forecasting series were evaluated; none were
  insufficient for the configured holdout.
- The lowest macro test MAE was method-dependent: naive for capsules, moving
  average for inhalers, mL, tablets and vials.
- Network service level was 84.1834% for Do Nothing, 88.6557% for Greedy and
  89.7591% for Global MILP. The MILP status was `optimal`.
- Modeled transport cost was 1,703.60 for Greedy and 1,463.29 for Global
  MILP. These are modeled cost units, not a quoted currency.
- Two medicine-level tablet outcomes were worse under MILP than Greedy, even
  though the measured network-level service result was higher.
- Six CrisisLab scenarios completed with optimal solver status. The
  constraint-relaxed ablations were unsupported and have no invented result.

These are measurements from one synthetic run. They are not clinical
validation, statistical significance, proof of generalization, or evidence
of real-world stockout reduction or healthcare impact.

## Responsible-use safeguards

- Synthetic data is clearly labeled and dataset provenance is exposed.
- Health checks execute real probes; unavailable or untested services are not
  displayed as healthy.
- Baseline restore is restricted to an explicitly enabled isolated demo
  database and requires operator confirmation.
- Inventory, purchase orders and movements are not changed by optimization,
  approval, CrisisLab or evaluation.
- Approval is a recorded operator decision only; it does not execute a
  physical transfer.
- Unsupported solver or ablation results are reported rather than fabricated.

## Future scope

Future work could test the workflow with appropriately governed,
de-identified operational data; improve logistics and recovery modeling;
add enterprise identity, token lifecycle and role administration beyond the
local prototype token gate; and run preregistered,
multi-dataset evaluation with suitable statistical methods. Any real-world
use would require clinical, operational, privacy, security and regulatory
review that this prototype does not provide.
