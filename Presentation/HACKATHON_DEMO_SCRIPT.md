# MediNexus AI — 4:45 live demo script

## Before the presentation

- Use the already prepared isolated demo, if it is available: frontend `http://127.0.0.1:5173/`, backend `http://localhost:8000/`.
- Confirm the visible dataset is labeled synthetic and the API is connected. If
  the live demo has the current generator 1.4.0 baseline, confirm the actual
  dataset ID in the UI; do not assume `synthetic-cbb0a795243c3f8d`, which was
  a historical generator 1.1.0 verification dataset.
- Use saved scenario and review records. Do not regenerate data or repeat decisions on terminal proposals.
- The approval/rejection records are decision-history demonstrations only. No stock is reserved or moved.
- Avoid entering a token during a judge-facing screen share if the credential field could be captured. The Phase 6M rehearsal found that browser accessibility tooling could expose the value of a password field. The script below does not require token entry.

## Timed walkthrough

| Time | Screen / action | Presenter talk track |
|---|---|---|
| 0:00–0:25 | Open with the problem | “Medicine supply teams need to balance demand, usable stock, expiry, procurement lead times, and disruptions. A local shortage can coexist with stock elsewhere. MediNexus explores how data can make those trade-offs easier to inspect.” |
| 0:25–0:55 | Overview / Demo Center | Point out the synthetic-data label and provenance. “This is a deterministic demonstration network: 10 facilities, 20 medicines, five suppliers, and 90 days of generated history. It contains no patient data and is not a representation of a real health system.” |
| 0:55–1:35 | Stockout and expiry pages | Open Stockout Prediction, then Expiry Intelligence. Show one facility–medicine example and its evidence: forecast method, usable stock, inbound context, batch expiry, and unit. “These are estimates based on synthetic requested demand, not clinical advice or verified real-world risk.” |
| 1:35–2:10 | Stock Rescue Network | Show the optimizer strategy comparison and a selected transfer’s evidence. Explain that Do Nothing, Greedy, and Global MILP use the same synthetic snapshot. Mention constraints such as donor safety stock, receiver shortage, batch validity, and route capacity. Do not imply a route is booked. |
| 2:10–2:55 | CrisisLab saved run | Open the verified run `crisis-3f5bf55ae1cd73c8d3e02754`. Its solver status was `optimal`; the saved synthetic run reported 84.18% baseline, 84.01% disrupted, 88.55% Greedy, and 89.65% Global MILP service level, with 62 MILP-selected transfers. “This is one single-period simulation, not a recovery forecast or real-world result.” |
| 2:55–3:55 | Transfer Approvals | Open `/transfer-approvals`. Show the saved approved and rejected records, their optimizer evidence, and audit timelines. The Phase 6N verified records include approval by `operator-01` and rejection by `supervisor-01`. Do not click decision actions or try to repeat either decision. “Approval records an operator decision only; it does not execute a physical transfer or change inventory.” |
| 3:55–4:25 | Evaluation Lab / results | Explain the documented evaluation run: 200 synthetic facility–medicine series, 0 insufficient; service level 84.1834% Do Nothing, 88.6557% Greedy, and 89.7591% Global MILP. These are measurements from one generated dataset and run only. The transport figures are modeled cost units, not a quoted currency. |
| 4:25–4:45 | Close | “MediNexus demonstrates an evidence-led workflow from synthetic forecasts to constrained recommendations and auditable human review. It is a hackathon prototype: the analysis is not clinically validated, and no real medicine transfer takes place.” |

## Presenter guardrails

- Do not describe the 89.7591% result as a real-world improvement, a guarantee, or a clinical outcome.
- Keep the CrisisLab run separate from the Evaluation Lab run; their metrics come from different saved runs.
- Quantities belong to different medicine units and must not be summed as if interchangeable.
- If a page shows an error or a solver is not optimal, report the observed status. Do not substitute a remembered successful result as if it were the live result.
- If the app is unavailable, use the backup plan in `DEMO_FAILURE_RECOVERY.md` and label saved report evidence as previously verified.

## Closing statement

“MediNexus demonstrates how synthetic supply data can support transparent forecasting, constrained planning, and accountable review. It is a prototype—not a clinically validated system—and its approvals never move medicine.”
