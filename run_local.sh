#!/usr/bin/env bash
# Starts Touchdown on http://localhost:8040 with the university websites feature.
# Switches: TOUCHDOWN_UNI_SYNC=0, TOUCHDOWN_AI=0, TOUCHDOWN_REVIEWS=0, for example: TOUCHDOWN_AI=0 ./run_local.sh
cd "$(dirname "$0")"
# .env holds DEEPSEEK_API_KEY (never in git). What is set on the command line wins.
if [ -f .env ]; then while IFS="=" read -r k v; do
  case "$k" in ""|\#*) ;; *) [ -n "${!k+x}" ] || export "$k=$v" ;; esac
done < .env; fi
export TOUCHDOWN_UNI_SYNC="${TOUCHDOWN_UNI_SYNC:-1}"
exec venv/bin/python -m uvicorn app.main:app --port 8040 --reload --reload-dir app
