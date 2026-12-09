# MediNexus AI

**Predict shortage risk. Surface expiry exposure. Support decisions.**

MediNexus AI is a healthcare supply-chain intelligence prototype for forecasting medicine stockout risk, monitoring batch expiry, planning procurement, evaluating transfer proposals, and simulating supply disruptions. Its generated datasets are synthetic and are not clinically or operationally validated.

## Current modules

- Executive overview, Demo Center, inventory, stockout, expiry, stock rescue, procurement, CrisisLab, AI Decision Intelligence, Transfer Approvals, and Evaluation Lab pages.
- FastAPI analytics services with typed responses and SQLite persistence.
- CrisisLab strategy comparisons, a controlled evidence-linked decision assistant, and an auditable human review workflow for optimizer-selected transfer proposals.
- A reproducible Evaluation Lab for chronological forecast holdouts, existing redistribution baselines, and deterministic CrisisLab disruption benchmarks.
- Deterministic synthetic dataset generation, live readiness probes, and a protected isolated-demo baseline restore.

## Run locally

Backend, from the project root:

```powershell
Set-Location .\backend
py -3.12 -m pip install -r requirements.txt
py -3.12 -m scripts.generate_dataset
py -3.12 -m uvicorn app.main:create_app --factory --reload
```

Frontend, in a second terminal from the project root:

```powershell
Set-Location .\frontend
npm ci
npm run dev
```

Use Python 3.12 and Node.js 20.19+ or 22.12+ (Vite 8 requirement). In
development, the Vite proxy forwards `/api` and `/health` to
`http://localhost:8000`. For another API origin, copy
`frontend/.env.example` to `frontend/.env.local` and set `VITE_API_BASE_URL`;
the Vite development server reads that frontend-local file.

The backend defaults to SQLite at `backend/data/medinexus.db`. For a live demo,
prefer an isolated database and restore its baseline from the Demo Center:

```powershell
Set-Location .\backend
$env:MEDINEXUS_DATABASE_URL = 'sqlite:///./data/medinexus-demo.db'
$env:MEDINEXUS_DEMO_MODE = '1'
$env:MEDINEXUS_DEMO_DATABASE_PATH = (Join-Path (Get-Location) '.\data\medinexus-demo.db')
py -3.12 -m uvicorn app.main:create_app --factory --reload
```

Transfer proposal reads, generation, and review, plus persisted CrisisLab and
evaluation run creation, require two distinct high-entropy backend environment
tokens: `MEDINEXUS_OPERATOR_01_TOKEN` and
`MEDINEXUS_SUPERVISOR_01_TOKEN`. The server maps them to `operator-01`
(`reviewer`) and `supervisor-01` (`supervisor`); identity and role are never
accepted from the browser request. Generate tokens with
`py -3.12 -c "import secrets; print(secrets.token_urlsafe(32))"` and configure
them through a secure local environment mechanism. Do not commit or log token
values; run the generator separately for each identity and handle its output
as a secret. `.env.example` contains blank placeholders and is not auto-loaded.
Without valid server configuration, proposal write actions fail closed. This
is prototype-level local bearer-token authentication, not enterprise SSO or
role-management. Use it only on localhost or over a trusted HTTPS connection.

The optional baseline restore endpoint also requires a valid local bearer
token, `MEDINEXUS_DEMO_MODE` explicitly enabled, and an exact absolute
`MEDINEXUS_DEMO_DATABASE_PATH` matching the configured database. The database
must be a dedicated SQLite file named `medinexus-demo*.db`; restore also
requires typing its confirmation phrase and refuses to replace a baseline
that has proposal, CrisisLab, or evaluation history. Keep it disabled on
public services unless deliberately configuring an isolated demo environment.
Choose a new isolated demo database file for a clean repeated walkthrough;
existing files are not deleted.

`GET /health` checks API, database, and dataset provenance. The Demo Center's
`GET /api/v1/readiness` runs actual forecasting, optimizer, CrisisLab and
evaluation probes; those probes do not create run records or change inventory.
Analytics and simulation/evaluation reads only resolve datasets marked
synthetic. Creating persisted CrisisLab or evaluation runs requires a valid
local operator token. Read-only synthetic analytics, optimizer and decision
intelligence endpoints are not generally authenticated; keep the prototype
bound to localhost and do not configure it with operational data.

## Documentation

- [Project overview](PROJECT_OVERVIEW.md)
- [System architecture](SYSTEM_ARCHITECTURE.md)
- [Technical overview](TECHNICAL_OVERVIEW.md)
- [Demo guide](DEMO_GUIDE.md)
- [Hackathon pitch](HACKATHON_PITCH.md)
- [Dataset design](DATASET_DESIGN.md)
- [Implementation plan](IMPLEMENTATION_PLAN.md)
- [AI Decision Intelligence](AI_DECISION_INTELLIGENCE.md)
- [Transfer Approval Workflow](TRANSFER_APPROVAL_WORKFLOW.md)
- [Evaluation Methodology](EVALUATION_METHODOLOGY.md)
- [Backend documentation](backend/README.md)
- [Frontend documentation](frontend/README.md)
- [Render deployment settings](RENDER_DEPLOYMENT.md)

The decision assistant currently uses deterministic intent routing and registered analytics only. It does not configure an LLM provider or perform inventory, procurement, or transfer actions.
Transfer approvals record a human decision only; they do not execute physical transfers or change inventory.
Transfer-review identity and role are mapped server-side from local bearer tokens; the prototype does not provide enterprise SSO or multi-user role administration.

## Submission limitations

- All datasets and impact experiments are synthetic. No result demonstrates
  real-world clinical effectiveness, operational savings, or patient outcomes.
- Reservation history and append-only protections are implemented and tested
  for SQLite only.
- The restore endpoint is disabled unless explicitly configured for an
  isolated `medinexus-demo*.db` database. It is not a general reset mechanism.
- The complete backend suite after the Phase 6Y-4B impact-simulation
  implementation is not verified as passed: the latest terminal run was
  interrupted and its final result is unknown.
- The 30-seed-replication × 3-seed × 8-scenario impact matrix was not
  completed. No full-matrix impact percentage or improvement claim is made.
