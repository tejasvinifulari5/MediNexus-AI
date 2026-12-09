# MediNexus AI frontend

The frontend is a React, TypeScript, Vite and Tailwind application. It calls
the FastAPI service; it does not contain static demo result fixtures.

## Run locally

Use Node.js 20.19+ or 22.12+ as required by Vite 8.
Run the following commands from the `frontend` directory.

```powershell
npm ci
npm run dev
```

In development, Vite proxies `/api` and `/health` to
`http://localhost:8000`. Start the backend separately before opening the app.
The checked-in `frontend/.env.example` is a template and is not loaded
automatically. For an API hosted elsewhere, copy it to `frontend/.env.local`
and set `VITE_API_BASE_URL` to the API origin; do not commit local environment
files.

The Transfer Approvals page requires a server-configured local bearer token.
It resolves the operator identity and role through the API and holds the token
in page memory only; it is not written to local or session storage. The
prototype does not provide enterprise SSO or production-grade identity
management.

## Build and lint

```powershell
npm run build
npm run lint
```

The application includes the Demo Center, synthetic-data health/readiness
checks, CrisisLab, inventory and risk explorers, transfer approvals, and the
Evaluation Lab. Results and evidence are loaded from the connected API.

See the repository-root [DEMO_GUIDE.md](../DEMO_GUIDE.md) for a guided
presentation and isolated demo database instructions.
