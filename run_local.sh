#!/usr/bin/env bash
# Starts Touchdown on http://localhost:8040 with the university websites feature.
# Without the feature: TOUCHDOWN_UNI_SYNC=0 ./run_local.sh
cd "$(dirname "$0")"
export TOUCHDOWN_UNI_SYNC="${TOUCHDOWN_UNI_SYNC:-1}"
exec venv/bin/python -m uvicorn app.main:app --port 8040 --reload --reload-dir app
