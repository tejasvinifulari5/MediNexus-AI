# MediNexus AI Demo Guide

This walkthrough uses the real API and deterministic synthetic dataset. It
does not create sample screenshots, fabricated run history, or physical
transfer activity.

## Requirements

- Python 3.12 and packages in `backend/requirements.txt`
- Node.js 20.19+ or 22.12+ as required by Vite 8
- npm

## Start an isolated demo environment

Open both PowerShell sessions with the project root as their working
directory. Start the backend with a dedicated database file; do not use the
default `medinexus.db` for a resettable presentation:

```powershell
Set-Location .\backend
py -3.12 -m pip install -r requirements.txt
$env:MEDINEXUS_DATABASE_URL = 'sqlite:///./data/medinexus-demo.db'
$env:MEDINEXUS_DEMO_MODE = '1'
$env:MEDINEXUS_DEMO_DATABASE_PATH = (Join-Path (Get-Location) '.\data\medinexus-demo.db')
py -3.12 -m uvicorn app.main:create_app --factory --reload
```

In another PowerShell window:

```powershell
Set-Location .\frontend
npm ci
npm run dev
```

Open the Vite URL printed in the terminal. The development proxy forwards
`/api` and `/health` to the backend.

The demo API creates the schema but does not generate a dataset at startup.
Open **Demo Center** and use **Restore isolated baseline**. Type the exact
confirmation phrase shown in the page before submitting. The current generator
baseline uses seed `42`, generator `1.4.0`, 10 facilities, 20 medicines,
5 suppliers, 90 historical days, and as-of date `2026-12-01`. Its
configuration-derived dataset ID is
`synthetic-20a39982a91171d1`.

The older `synthetic-cbb0a795243c3f8d` ID and generator `1.1.0` identify a
historical verification run. They are not the current restore baseline.

The backend permits restore only when demo mode is explicitly enabled, the
configured SQLite filename matches `medinexus-demo*.db`, and its absolute
path exactly matches `MEDINEXUS_DEMO_DATABASE_PATH`. It refuses to replace
the baseline if transfer proposal, CrisisLab, or evaluation history exists.
This keeps audit and experiment records intact. For a clean repeat, start a
new database such as `medinexus-demo-run2.db` and update both the database URL
and path allowlist; existing files are not deleted. The default
`backend/data/medinexus.db` is never eligible for the restore API.

Analytics routes resolve only datasets marked synthetic. Persisting a
CrisisLab or evaluation run requires a valid local operator token; read-only
synthetic analytics remain unauthenticated, so keep the backend on localhost
and never point it at operational data.

Transfer proposal generation and review also require server-configured local
tokens. Generate two distinct values with
`py -3.12 -c "import secrets; print(secrets.token_urlsafe(32))"` and configure
them outside the repository as `MEDINEXUS_OPERATOR_01_TOKEN` and
`MEDINEXUS_SUPERVISOR_01_TOKEN`. The backend maps those tokens to the fixed
`operator-01` and `supervisor-01` identities; the browser never chooses an
identity or role. The UI holds the entered token in page memory only. If the
tokens are missing or invalid, proposal writes are disabled and fail closed.

The dataset generator CLI is also available for a fresh isolated database:

```powershell
Set-Location .\backend
py -3.12 -m scripts.generate_dataset --database .\data\medinexus-demo-run2.db --seed 42 --as-of-date 2026-12-01
```

That generator replaces only a matching deterministic dataset ID in the
specified database. Choose a new demo file rather than running it against a
database containing records you want to retain.

## Readiness and provenance

The Demo Center shows:

- Browser-to-API connectivity and backend health.
- A live database query and persisted dataset provenance.
- Forecast, global optimizer, non-persisting CrisisLab, and evaluation probes.
- Dataset ID, synthetic status, seed, generator version, as-of date and history length.

`GET /health` checks the API route, database and dataset. Opening or refreshing
Demo Center calls `GET /api/v1/readiness`, which executes real service probes;
the optimizer and CrisisLab probes can take several seconds. The CrisisLab
probe is non-persisting, and none of these readiness checks modify operational
inventory, purchase orders, movements, proposal reviews, or evaluation history.

## Suggested walkthrough

1. **Network overview** — show actual network size and dataset provenance.
2. **Stockout prediction** — inspect critical/high-risk facility–medicine pairs,
   forecast evidence and confirmed inbound context.
3. **Inventory and expiry** — compare usable stock with expiry dates and batch
   status; keep units attached to each medicine.
4. **Stock rescue opportunities** — inspect eligible edges and the rejection
   reasons that constrain redistribution.
5. **Global optimization** — run the optimizer from Demo Center or Stock Rescue.
   Compare the returned solver status, service projection, and transfer evidence.
6. **Proposal generation** — in Transfer Approvals, enter a configured local
   bearer token, verify the server-resolved identity and ask the backend to
   generate proposals from optimizer selections.
7. **Human review** — inspect the original recommendation and audit history.
   Supply a reason before approving or rejecting. The identity comes from the
   backend token mapping; this prototype auth is not enterprise SSO.
8. **CrisisLab** — choose a disruption and an entity from the loaded dataset,
   then run the isolated simulation.
9. **Strategy comparison** — compare Do Nothing, Greedy and Global MILP output,
   solver status and modeled transport cost. Quantities remain attached to
   medicine and unit.
10. **Evaluation Lab** — inspect any saved evaluation runs. If none exist, run
    the suite deliberately and explain the chronological holdout and its
    synthetic-data limitations.

## Expected outputs

All counts, proposals, solver responses and run records are loaded from the
current backend database. An empty proposal or experiment history is shown as
empty; it is not seeded with fake events.

For the seed-42 baseline, the documented evaluation example is run
`a554a693-de41-43ae-bae5-e706c8a54646`. It is one synthetic measurement, not
proof of generalization or healthcare impact. See
`EVALUATION_METHODOLOGY.md` for the exact results and limitations.

## Recovery steps

- **API unavailable:** check the backend terminal and `GET /health`; restart
  the backend from the `backend` directory.
- **Database unavailable:** confirm the configured SQLite URL and that its
  containing directory is writable. Never delete or replace the default
  database as a recovery shortcut.
- **No dataset:** verify the isolated database filename and demo-mode flag,
  then restore through Demo Center with the required phrase.
- **Restore refused:** the dataset has saved review or simulation/evaluation
  history. Preserve it and start the backend against a new
  `medinexus-demo*.db` file.
- **A service probe fails:** use its displayed error, retry the readiness
  check, and inspect backend logs. A failed check is not reported as healthy.
- **Frontend cannot reach API:** confirm the Vite proxy target and backend
  port; if using another API origin, configure `VITE_API_BASE_URL` in
  `frontend/.env.local`.
- **Solver is infeasible or errors:** report the returned status; do not
  describe a failed result as a successful recommendation.

## Responsible-use note

The dataset is synthetic and has a 90-day history. Forecasts, costs,
availability, and disruption outcomes are simulations. Approval records an
operator decision only; no physical medicine transfer or inventory change is
implemented. No clinical validation, real-world deployment, or real-world
stockout reduction is claimed. Local bearer-token authentication protects
proposal writes but does not provide enterprise identity management, TLS for
arbitrary deployments, or a full RBAC system.
