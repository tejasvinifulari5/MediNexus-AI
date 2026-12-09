# MediNexus AI — likely judge questions

## 1. What problem are you addressing?

Supply teams need to reason across demand, usable stock, expiry, inbound orders, supplier lead times, and possible transfers. MediNexus demonstrates a single place to inspect those signals and their assumptions.

## 2. Who is the intended user?

The prototype is designed for supply coordinators, facility inventory/pharmacy teams, procurement staff, researchers, and reviewers. These are intended users, not confirmed customers.

## 3. What makes this more than a dashboard?

It connects deterministic forecasts and stock/expiry calculations to optimizer comparisons, an isolated disruption simulator, and a review audit trail. The recommendation evidence is shown with the result.

## 4. What data does it use?

The demonstration uses generated synthetic data: 10 facilities, 20 medicines, five suppliers, 90 days of consumption, batches, purchase orders, routes, and movements. It contains no patient data and is not calibrated to a real network.

## 5. Is the forecast a machine-learning model?

No. The current forecaster compares naive, seven-day moving-average, and trend-adjusted moving-average baselines. These transparent deterministic methods are evaluated on chronological windows; no learned forecasting model is configured.

## 6. Why call it AI if it uses deterministic methods?

The product explores AI-assisted decision support, but the implementation is deliberately explicit: forecasting is baseline analytics, allocation uses mathematical optimization, and the assistant routes to registered analyses. We do not claim a generative or autonomous AI system.

## 7. How do you avoid leaking future demand into the forecast evaluation?

Evaluation keeps time order. It uses an earlier validation window for method selection and a later fixed-origin test window. It does not randomly shuffle observations. One synthetic holdout is not enough to establish generalization.

## 8. How does the Global MILP choose transfers?

It creates integer quantity variables for eligible batch/donor/receiver/route candidates. Constraints limit batch stock, donor safety-stock surplus, receiver shortage, and route-medicine capacity; batch validity through estimated arrival is also checked. The objective uses documented demonstration weights.

## 9. What are the strategy baselines?

Do Nothing selects no transfers. Greedy selects feasible candidates by a documented ordering. Global MILP resolves competing batch, donor, receiver, and route constraints together. They use the same synthetic snapshot.

## 10. What did your measured results show?

In one saved synthetic evaluation run, service level was 84.1834% for Do Nothing, 88.6557% for Greedy, and 89.7591% for Global MILP. Some medicine-level outcomes were worse under MILP than Greedy. These figures are not a general performance claim.

## 11. Are transport costs real currency or quoted costs?

No. They are modeled quantities derived from synthetic route inputs; the dataset does not declare a real currency. They are not vendor quotes or budgets.

## 12. What does CrisisLab simulate?

Supported demand surges, supplier delays, route outages, facility outages, and batch expiry changes are applied to an isolated snapshot. Strategies are compared under the same disruptions. It is a single-period estimate, not a daily recovery trajectory.

## 13. Does an approved proposal move medicine?

No. Approval records an operator decision and an audit event only. It does not reserve stock, create a transfer order, book transport, or change physical inventory.

## 14. How is operator identity established?

The backend maps configured local bearer tokens to fixed prototype identities (`operator-01` and `supervisor-01`). The client does not choose the audit identity. This is not enterprise SSO, multi-user account management, or production-grade RBAC.

## 15. What is the security posture?

Proposal writes fail closed without valid server-configured tokens, and review actions are authenticated. The tokens are prototype credentials and should be handled locally; this is not production identity infrastructure. During rehearsal, browser accessibility tooling exposed a password-field value, so the demo avoids snapshots/recordings while a token is entered.

## 16. Does the system store patient data?

No patient-level data is used. Current application records are synthetic. Any future use of real operational data would require governance, privacy review, and appropriate controls before testing.

## 17. How do you know approvals do not alter inventory?

The review service changes proposal status and appends an audit event. Phase 6M/6N read-only checks compared full row-content hashes for inventory batches, purchase orders, and inventory movements with the Phase 6M baseline; the hashes matched.

## 18. Is the prototype clinically validated or deployed?

No. It is a hackathon prototype using synthetic data. There is no clinical validation, operational deployment evidence, real-world impact measurement, or claim of improved patient outcomes.

## 19. Will it scale to a large regional or national network?

That has not been measured. SQLite and the current MILP configuration support this local demonstration; production scale would require representative workload benchmarks, solver profiling, concurrency testing, and likely a different persistence/operations architecture.

## 20. What would you do next?

First, validate definitions and data quality with governed, de-identified operational data and domain experts. Then conduct rolling-origin, multi-site evaluation against existing planning baselines, model logistics constraints, improve identity/audit controls, and only consider a carefully governed pilot after security, privacy, clinical, operational, and regulatory review.
