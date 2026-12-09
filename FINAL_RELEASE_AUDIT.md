# MediNexus AI — Final Release Audit

This audit is a historical release report. Its 1.1.0 baseline ID and test
results describe the implementation state that existed at audit time. They
are not evidence that the later 1.4.0/impact-simulation implementation passed
the complete backend suite. Later terminal runs must be cited only from their
actual completed evidence.

## Release recommendation

**READY WITH LIMITATIONS.** The application, complete backend suite, isolated
demo restore protections, frontend production build, and browser route checks
passed. A fresh backend virtual environment installed dependencies and passed
`pip check`, but Windows Application Control blocked SQLAlchemy's native
extension when importing the package from that environment. Do not bypass that
policy; repeat the clean backend runtime check on an approved machine.

## 1. Project architecture audit

- **Frontend:** React 19, TypeScript, Vite 8, Tailwind CSS, React Router,
  Recharts, Lucide, and Axios. The overview aggregates existing API results;
  there is no separate `/api/v1/summary` endpoint.
- **Backend:** Python 3.12, FastAPI, Pydantic, SQLAlchemy, SQLite, NumPy, and
  SciPy. Services implement synthetic data generation, chronological
  forecasting, stockout and expiry intelligence, procurement, eligibility,
  global MILP optimization, CrisisLab, deterministic decision intelligence,
  proposal review, and evaluation. Proposal generation and review use
  server-configured local bearer tokens mapped to fixed operator identities.
- **Persistence:** SQLAlchemy `create_all` plus a small additive SQLite
  compatibility change in `backend/app/database.py`; there is no Alembic
  migration history. A separate repository implementation is not present.
- **Operational boundaries:** optimization and proposal review do not execute
  transfers; evaluation and readiness use analytical snapshots/probes. Crisis
  and evaluation history is stored separately from operational stock rows.
- **Local operator auth:** `operator-01` (`reviewer`) and `supervisor-01`
  (`supervisor`) are resolved from distinct environment-configured bearer
  tokens. Client bodies cannot supply identity or role; the frontend holds the
  token in memory only. This prototype gate is not enterprise SSO or a full
  RBAC/token-lifecycle system.
- **Dependencies and configuration:** added explicit Pydantic and NumPy direct
  requirements because application code imports them. Backend variables are
  process environment settings; `.env.example` is a reference and is not
  auto-loaded. Vite uses `VITE_API_BASE_URL`; an empty value uses its local
  development proxy. No LLM integration or API key is configured.
- **Documentation corrections:** aligned the system architecture with
  implemented APIs and the single-period CrisisLab model; removed an
  unsupported “prevent wastage” tagline; corrected the demo generator command
  to use Python 3.12 from `backend`; clarified the unused repository boundary.
  Markdown links were checked after these updates.

No broken imports were observed in the available Python 3.12 environment. The
new clean-venv import blocker is an operating-system policy error, not evidence
of a missing dependency.

## 2. Clean installation commands and results

Environment versions:

| Command | Result |
|---|---|
| `py -3.12 --version` | Python 3.12.10 |
| `node --version` | v24.19.0 |
| `npm --version` | 11.17.0 |

Commands were run against temporary audit copies/databases, not the user's
operational database or existing frontend build output.

| Command / check | Actual result |
|---|---|
| `py -3.12 -m venv <temporary-audit-dir>\backend-venv` | Created successfully. |
| `<venv>\Scripts\python.exe -m pip install -r backend\requirements.txt` | Succeeded. Fresh resolution included FastAPI 0.119.1, HTTPX 0.27.2, NumPy 2.5.5, Pydantic 2.14.4, pytest 8.4.2, SciPy 1.18.1, SQLAlchemy 2.1.10, and Uvicorn 0.56.0. |
| `<venv>\Scripts\python.exe -m pip check` | `No broken requirements found.` |
| `<venv>\Scripts\python.exe -c "import sqlalchemy"` | **Blocked:** Windows Application Control denied loading `_immutabledict_cy`; no policy workaround was attempted. Generator/runtime commands in that venv are consequently unverified. |
| `py -3.12 -m scripts.generate_dataset --database <temporary-db> --seed 42 --as-of-date 2026-12-01` | Passed using the available Python 3.12 installation. Validation passed: 10 facilities, 20 medicines, 5 suppliers, 734 batches, 18,000 consumption observations, 29 routes, and 615 purchase orders. |
| `py -3.12 -m pytest -q -p no:cacheprovider` (from `backend`) | **110 passed**, one upstream Starlette/AnyIO deprecation warning, 74.32 seconds. |
| `npm ci` (temporary clean frontend copy) | Succeeded; 114 packages installed, 121 audited, 0 vulnerabilities reported by npm. |
| `npm run build` (same copy) | Production build succeeded with TypeScript check. Vite 8.4.1 reports a 974.27 kB minified main chunk, above its 500 kB advisory threshold. |
| `npm run dev -- --host 127.0.0.1 --port 5173` | Started successfully against the local FastAPI development proxy. |

The backend has no fully pinned lockfile; dependency ranges can resolve to
newer compatible releases. The frontend `package-lock.json` is present and
`npm ci` was used.

## 3. Isolated demo restoration results

The test database used the documented `medinexus-demo*.db` naming convention.
No destructive reset was run against the default database.

| Check | Result |
|---|---|
| Restore with demo mode disabled | HTTP 409; no restore. |
| Restore request without confirmation / with invalid phrase | HTTP 422 for each. |
| Restore with demo mode enabled, isolated SQLite database, exact confirmation | HTTP 200; validation passed. |
| Restored provenance | Dataset `synthetic-cbb0a795243c3f8d`, seed 42, generator 1.1.0, as-of date 2026-12-01, synthetic=true. |
| Repeated restore | HTTP 200; deterministic dataset rows remained identical. Informational `generated_at` changed as expected. |
| Proposal, CrisisLab, or evaluation history present | Restore returned HTTP 409 for each tested history category. |
| History guard integrity | A blocked history-bearing restore left `generated_at`, batch row count, and batch quantity total unchanged; temporary verification rows were removed. |
| Readiness after restore | Healthy; the demo health/readiness probes did not create evaluation/CrisisLab history or change operational inventory. |
| Default operational database | Restore remained disabled and returned HTTP 409 even with demo mode enabled. Pre/post SHA-256 values matched. |

Missing/invalid confirmation and a blocked history restore were also checked
with the demo flag enabled. The restore endpoint requires all of: explicit
demo-mode opt-in, SQLite, an eligible isolated filename, exact confirmation,
and no protected history for the baseline dataset.

## 4. Default database integrity

The pre/post SHA-256 comparison of `backend/data/medinexus.db` matched during
the default-database restore-protection test. The complete tests, dataset
generation, and live evaluation checks used temporary databases. Readiness
and evaluation checks did not change inventory batches, purchase orders, or
inventory movements. No proposal approval/rejection in this audit executed a
physical transfer.

## 5. Backend test results

Command: `py -3.12 -m pytest -q -p no:cacheprovider` from `backend`.

**Result: 110 passed, 1 deprecation warning, exit code 0.**

Focused transfer-approval suite (`tests/test_transfer_approval.py`): **10
passed**.

The suite includes forecasting, optimizer, CrisisLab, evaluation,
proposal-review authentication and identity mapping, stale-proposal,
restoration, and operational-data non-mutation coverage. The live evaluation
against a temporary database evaluated 200 forecasting series (0 insufficient),
completed six CrisisLab scenarios, and reported optimizer status `optimal`.

## 6. Frontend production build

`npm ci` and `npm run build` passed in a temporary clean copy after the local
bearer-token UI changes. TypeScript validation passed. The build emits a
974.27 kB minified main-chunk advisory; it is not a build failure. The lint
command (`npm run lint`) was attempted in the isolated install but Windows
Application Control blocked Oxlint's native binding, so lint is **not
verified**.

## 7. API and browser verification

Live checks returned:

- `GET /health`: HTTP 200, overall `ready`; API, database, and dataset healthy.
- `GET /api/v1/readiness`: HTTP 200, overall `ready`; forecasting, optimizer,
  CrisisLab, and evaluation all healthy.
- Readiness provenance: `synthetic-cbb0a795243c3f8d`.

Browser verification covered Overview, Inventory, Stockout Intelligence,
Expiry Intelligence, Procurement, Stock Rescue, Transfer Approvals, CrisisLab,
AI Decision Intelligence, Evaluation Lab, and Demo Center. All 11 routes
loaded without browser HTTP errors and passed the mobile-width horizontal
overflow check. Empty histories remain empty; no fabricated proposals or
review events were inserted in the earlier route audit.

After adding proposal authentication, a separate seed-42 SQLite database and
temporary frontend copy were used for an authenticated browser smoke test.
The API health check returned `ready`; the browser verified the `operator-01`
mapping, generated 62 proposals from the actual optimizer result, opened
proposal evidence and audit history, and successfully approved one and rejected
one proposal after confirmation. The UI refreshed statuses and audit notes,
then cleared the token from page memory. At a 390 px viewport, the approvals
page had no horizontal overflow (381 px scroll width equals client width).
These actions affected only the temporary synthetic database. Backend tests
assert inventory batches, movements, and purchase orders remain unchanged.

## 8. Security and privacy scan

- A security review identified that transfer-proposal generation and
  approve/reject actions previously trusted caller-supplied operator labels.
  Those writes now require a server-mapped bearer token; client-supplied
  identity/role fields are rejected, and authorization tests cover the mapping
  and fail-closed cases.
- A targeted scan found no actual credentials or personal information in
  configuration. Token-like values in the approval tests are deterministic
  test fixtures only; `.env.example` token values are blank. This is not a
  substitute for a dedicated secret scanner or human review.
- `.env.example` files are templates. They contain no credentials; the new
  local operator-token values are blank placeholders.
- The core application needs no API key. No LLM provider is configured.
- `.env.example` has only blank token placeholders. Proposal write endpoints
  fail closed when token configuration is missing, weak, or duplicated.
- The original audit found proposal listing/detail/audit reads unauthenticated.
  The 2026-12-08 security-hardening follow-up below records the current
  authenticated behavior for those reads and the optional demo restore route.
- CrisisLab and evaluation run endpoints can persist simulation/evaluation
  records without authentication; those records use synthetic inputs and do
  not mutate operational stock. Demo baseline restore remains restricted by
  explicit demo mode, SQLite filename, confirmation, and history checks.
- `.gitignore` excludes local environment files, virtual environments,
  dependency directories, databases and SQLite sidecars, logs, Python/test
  caches, and generated build output, while preserving `.env.example`.
- No source was uploaded or sent to external services for this audit.

## 9. Dependency and license findings

Backend direct dependencies and constraints:

| Dependency | Constraint |
|---|---|
| FastAPI | `>=0.110,<0.120` |
| HTTPX | `>=0.27,<0.28` |
| NumPy | `>=1.26,<3.0` |
| Pydantic | `>=2.6,<3.0` |
| pytest | `>=8.0,<9.0` |
| SciPy | `>=1.14,<2.0` |
| SQLAlchemy | `>=2.0,<3.0` |
| Uvicorn | `>=0.27,<1.0` |

`pytest` is included in the shared backend requirements for the documented
test command; it is a development/test dependency. Backend versions are
range-constrained, not locked.

Frontend direct runtime dependencies: Axios `^1.22.0`, Lucide React
`^1.88.0`, React and React DOM `^19.3.1`, React Router `^7.18.7`, and Recharts
`^3.11.3`. Direct development dependencies: `@tailwindcss/vite` `^4.3.5`,
`@types/node` `^26.6.6`, `@types/react` `^19.3.0`, `@types/react-dom`
`^19.3.0`, `@vitejs/plugin-react` `^6.3.0`, Oxlint `^1.94.0`, Tailwind CSS
`^4.3.5`, TypeScript `~7.0.2`, and Vite `^8.4.0`. The npm lockfile is present.

Package metadata exposes MIT licensing for FastAPI, Pydantic, pytest, and
SQLAlchemy; BSD licensing for HTTPX, SciPy, and Uvicorn; frontend metadata
identifies MIT for the declared packages except Lucide React (ISC) and
TypeScript (Apache-2.0). This is a package-metadata review, not a complete
transitive dependency or legal license audit. **There is no root `LICENSE`
file.** The project owner should choose and approve a license before public
distribution; none was added.

## 10. GitHub release manifest

The workspace is **not a Git repository**. No Git repository was initialized,
and there is no repository status/configuration to report. No commit, push, or
publication was performed.

**Intended submission files (source-only package):**

- Root: `.gitignore`, `.env.example`, `README.md`, `PROJECT_OVERVIEW.md`,
  `SYSTEM_ARCHITECTURE.md`, `TECHNICAL_OVERVIEW.md`, `DEMO_GUIDE.md`,
  `HACKATHON_PITCH.md`, `EVALUATION_METHODOLOGY.md`,
  `TRANSFER_APPROVAL_WORKFLOW.md`, forecasting/CrisisLab/data methodology and
  audit documentation, and other existing project documentation.
- Backend: `backend/requirements.txt`, `backend/README.md`, Python application
  modules, generator scripts, and tests.
- Frontend: `frontend/package.json`, `frontend/package-lock.json`,
  `frontend/.env.example`, `frontend/README.md`, Vite/TypeScript/Tailwind
  configuration, public assets, and application source.

**Excluded from submission:** `backend/data/` and all local SQLite databases
and sidecars; `.venv`/`venv`; `node_modules`; `dist`; Python bytecode and
caches; test/build caches; logs; temporary audit files; local `.env` files.
The source and required lockfile/manifests are retained. Large local data was
not deleted.

## 11. Curated submission size

The source-only candidate set was counted recursively, with local databases,
environments, dependencies, caches, build output, logs, and non-example env
files excluded. The candidate contains **120 files** and totals **1,245,378
bytes (1.245 MB; 1.188 MiB)**, well below the 10 MB challenge limit. The largest
included files at recount were:

| File | Bytes |
|---|---:|
| `frontend/package-lock.json` | 99,898 |
| `backend/app/services/decision_intelligence.py` | 52,657 |
| `backend/app/services/crisis_lab.py` | 47,277 |
| `frontend/src/pages/EvaluationLabPage.tsx` | 41,941 |
| `backend/app/main.py` | 39,234 |
| `frontend/src/pages/TransferApprovalsPage.tsx` | 37,152 |
| `backend/app/services/evaluation.py` | 35,172 |
| `backend/app/services/global_resource_optimizer.py` | 34,406 |
| `frontend/src/pages/DemoCenterPage.tsx` | 32,652 |
| `backend/app/services/synthetic_data_generator.py` | 31,600 |

Excluded local footprint (mutually exclusive categories, current workspace):
virtual environments 257,073,276 bytes; `node_modules` 197,295,761 bytes;
SQLite database 28,463,104 bytes; build output 1,021,197 bytes; Python/tool
caches 1,127,397 bytes. These local files remain untouched and are excluded
from the submission manifest.

## 12. Remaining limitations

- Clean backend runtime execution in a fresh virtual environment is blocked
  by the local Windows Application Control policy. Dependency installation
  and `pip check` passed; runtime execution must be repeated in an approved
  environment.
- One synthetic dataset and a 90-day history do not establish forecasting
  generalization, statistical significance, clinical validity, or real-world
  impact.
- CrisisLab is a single-period simulation and does not model daily recovery.
- Constraint-relaxed optimizer ablations are unsupported; no counterfactual
  result is fabricated.
- Local token auth is prototype-level; there is no enterprise SSO, account
  administration, token rotation service, or production-grade RBAC.
- Transfer approvals only record a decision. Physical execution is not
  implemented.
- Local bearer authentication protects transfer proposal reads, generation,
  review, and the optional demo baseline restore. The prototype still has no
  general API authentication, so other simulation and evaluation run
  endpoints remain unauthenticated.
- Backend requirements are not fully locked; the Vite build has a large-chunk
  warning; no root license has been selected.

## 13. Exact manual steps before public submission

1. Choose and add a root `LICENSE` only after the project owner approves the
   license terms.
2. Repeat clean backend install, dataset generation, tests, and health checks
   on a Python 3.12 environment where the operating system permits the
   SQLAlchemy extension to load. Do not bypass the current Application
   Control policy.

3. Configure distinct high-entropy operator and supervisor tokens outside
   source control and distribute each only through an approved secure channel.
4. Review the final source-only manifest and scan the actual release archive
   for credentials and personal information.
5. If a public GitHub submission is approved, initialize/configure Git and
   publish only through the developer's explicit authorized workflow. No
   repository, commit, or publication was created by this audit.

## Security hardening follow-up — 2026-12-08

- Transfer proposal list, detail, and audit reads now require a configured
  local bearer token. Missing/invalid credentials return HTTP 401; missing or
  insecure server-side token configuration fails closed with HTTP 503.
- The optional demo baseline restore endpoint now requires the same
  server-validated local bearer authentication in addition to its existing
  demo-mode, eligible isolated SQLite filename, explicit confirmation, and
  protected-history checks. It remains disabled unless demo mode is explicitly
  enabled.
- Approval/rejection authentication and the documented reviewer/supervisor
  permission model were not changed; either valid role may still approve or
  reject.
- Focused security tests: **17 passed**, one existing Starlette/AnyIO
  deprecation warning.
- Full backend suite: **113 passed**, one existing Starlette/AnyIO deprecation
  warning, exit code 0. Both runs used pytest temporary SQLite databases and
  temporary storage; no operational database was accessed.

## Measured synthetic example

The documented seed-42 Evaluation Lab run reported 200/200 forecast series
with sufficient data. Network service level was 84.1834% for Do Nothing,
88.6557% for Greedy, and 89.7591% for Global MILP; the Global MILP solver
status was `optimal`. Modeled transport costs were 1,703.60 for Greedy and
1,463.29 for Global MILP, in non-currency model units. All six supported
CrisisLab benchmark scenarios completed. Relaxed-constraint ablations were
unsupported. These are measurements from a single synthetic experiment, not
healthcare impact or proof of generalization.
