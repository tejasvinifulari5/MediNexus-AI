#!/usr/bin/env bash
set -u

: "${PORT:?PORT environment variable must be set}"

expected_refusal="Refused synthetic initialization because the database already contains dataset metadata."

if initialization_output=$(python -m scripts.generate_dataset --only-if-empty 2>&1); then
    if [[ -n "$initialization_output" ]]; then
        printf '%s\n' "$initialization_output"
    fi
else
    initialization_status=$?
    printf '%s\n' "$initialization_output" >&2

    if ! printf '%s\n' "$initialization_output" | grep -Fqx "RuntimeError: ${expected_refusal}"; then
        exit "$initialization_status"
    fi

    printf '%s\n' "Existing dataset metadata found; continuing startup without regeneration." >&2
fi

exec uvicorn app.main:create_app --factory --host 0.0.0.0 --port "${PORT}"
