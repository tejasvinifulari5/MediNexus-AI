# Render Deployment — MediNexus AI Synthetic Demo

This is a local synthetic prototype. It is not production-ready and does not
execute real medicine transfers.

## Backend service

- Root directory: `backend`
- Runtime: Python 3.12
- Build command: `pip install -r requirements.txt`
- Start command:
  `uvicorn app.main:create_app --factory --host 0.0.0.0 --port $PORT`
- Health check: `/health`
- Recommended readiness check: `/api/v1/readiness` should be considered
  diagnostic, not liveness, because it executes live service probes.

Environment variables:

| Name | Purpose |
|---|---|
| `MEDINEXUS_DATABASE_URL` | SQLite SQLAlchemy URL for the demo database |
| `MEDINEXUS_CORS_ALLOWED_ORIGINS` | Comma-separated frontend origins |
| `MEDINEXUS_DEMO_MODE` | Keep `0`; restore remains disabled |
| `MEDINEXUS_OPERATOR_01_TOKEN` | Protected-action bearer token, configured externally |
| `MEDINEXUS_SUPERVISOR_01_TOKEN` | Protected-action bearer token, configured externally |

Do not place real secret values in source control or configuration files.

## SQLite limitation

SQLite is the only supported database dialect. Render ephemeral storage is not
durable across restarts/deployments unless persistent storage is configured.
The demo should use an explicitly isolated SQLite database and an operator
documented initialization step.

## Synthetic initialization

Run once against a fresh database after the schema/database directory is
available:

```powershell
python -m scripts.generate_dataset --only-if-empty --database /path/to/fresh/medinexus-demo.db
```

Set `MEDINEXUS_DATABASE_URL` to the same SQLite file URL before starting the
API. The `--only-if-empty` flag refuses initialization if any dataset metadata
already exists, preventing overwrite or duplicate-history replacement.

Do not use `MEDINEXUS_DEMO_MODE=1` or the restore endpoint for this process.

## Frontend static service

- Root directory: `frontend`
- Build command: `npm ci && npm run build`
- Publish directory: `dist`
- Required build variable: `VITE_API_BASE_URL=<deployed backend origin>`

Set `MEDINEXUS_CORS_ALLOWED_ORIGINS` on the backend to the exact frontend
origin, for example `https://medinexus-web.onrender.com`.

## CORS

The backend uses an environment allowlist. It does not allow arbitrary origins.
The frontend origin must match the allowlist exactly. No credential or
wildcard-origin mode is enabled.

## Deployment blocker

SQLite persistence and a durable synthetic seed must be decided before public
deployment. Separately deployed frontend/backend services require CORS and
`VITE_API_BASE_URL`.
