# Live demo failure-recovery checklist

## Safety first

- The demonstration must use the isolated synthetic database. Never switch to `backend/data/medinexus.db` or any operational database as a recovery shortcut.
- Do not regenerate data, restore a baseline, or overwrite a database during the presentation. The current rehearsal database contains proposal and audit history; preserve it.
- Never bypass authentication, paste a token into chat/logs, or show a populated token field in a screenshot, recording, or accessibility snapshot.
- Do not represent a failed live result as successful. Use the verified report as a clearly labeled backup.

## Before presenting

- Frontend: `http://127.0.0.1:5173/`
- Backend health: `http://localhost:8000/health`
- Readiness: `http://localhost:8000/api/v1/readiness`
- Confirm the page shows API connected and the actual synthetic dataset ID.
  The historical generator 1.1.0 ID
  `synthetic-cbb0a795243c3f8d` is not proof that the live database uses the
  current generator 1.4.0 baseline.
- Confirm a pending proposal exists before planning any new review. Previously approved/rejected records are terminal; do not submit them again.

## Backend or API unavailable

1. Check `GET /health` and the backend terminal. Do not treat a running process alone as proof of health.
2. Check that the backend is listening on the expected loopback endpoint and the process environment still points to the isolated rehearsal database.
3. If only a readiness probe fails, read its component status and detail. A failed optimizer or evaluation probe must be described as failed, not healthy.
4. Do not change database configuration or start another server until the isolated path and runtime credentials have been confirmed by the demo operator.
5. If it cannot be restored safely, switch to the backup talk track and the Phase 6M/6N verified evidence. State that the live API is unavailable.

## Frontend or proxy failure

1. Check `http://127.0.0.1:5173/` and the browser’s API-connected indicator.
2. In development, Vite proxies `/api` and `/health` to `http://localhost:8000`. The verified backend binds to IPv6 loopback, so preserve the documented `localhost` proxy target.
3. If the UI is down but the API is healthy, use the backend health/readiness result and switch to the approved backup material. Do not alter source files or create a new build during the presentation.
4. If using a different API origin, only the authorized operator should change the local frontend configuration and confirm it targets the isolated backend.

## Network / browser failure

- Confirm the browser can open the two local URLs above.
- Check that the demo machine is using the expected local ports and has not accidentally routed API calls to another host.
- Reload once only after the backend health check is successful. If connectivity remains uncertain, stop live interactions and use backup material.
- Do not use shared browser automation or accessibility snapshots while a bearer token is in the input field; prior rehearsal tooling exposed a password-field value.

## Authentication failure

1. Confirm the operator is using the correct local credential for the intended identity; the backend maps identity and role server-side.
2. If verification returns unauthorized, clear the field and clipboard, then use the approved current-user local retrieval procedure. Do not put credential values in terminal output, screenshots, chat, logs, URLs, or notes.
3. If verification still fails, do not bypass the token check or try credentials from another environment. Show the saved audit entries read-only or switch to the backup.
4. After use, clear the token field and clipboard. Avoid tools that may serialize the accessibility tree while the value is present.

## Database or dataset issue

- Readiness must report the expected synthetic dataset and database health.
- If provenance is missing or does not match the rehearsal dataset, stop before generating proposals or recording review actions.
- Never run the generator against the operational database. Do not run Demo Center restore against the current history-bearing rehearsal database; restore is restricted and proposal history must be preserved.
- If corruption is suspected, preserve the current file and request an authorized, separately isolated recovery copy. Do not delete, overwrite, or reset the rehearsal or operational database.

## Optimizer, CrisisLab, or evaluation failure

- Show the returned solver/probe status and explain it accurately.
- Do not invent a transfer, alter constraints to force a result, or substitute saved metrics as if they were generated live.
- If a saved run is shown instead, identify it as a previously verified synthetic run and distinguish it from a current run.

## Backup plan

1. Present the project explanation, architecture, synthetic-data provenance, and limitations in `PROJECT_EXPLANATION.md`.
2. Use the saved results documented in `HACKATHON_DEMO_SCRIPT.md`, labeling them as verified rehearsal/evaluation results—not new live output.
3. Show the existing approval/rejection audit only if the page is read-only and connected to the expected isolated dataset.
4. Close by stating what could not be verified live. Do not claim production readiness, clinical validation, real-world impact, or physical transfer execution.
