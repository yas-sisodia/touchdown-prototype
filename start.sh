#!/usr/bin/env bash
# Starts Touchdown in the background, so it keeps running when the terminal closes. Stop it with ./start.sh stop
cd "$(dirname "$0")" || exit 1
mkdir -p data
pkill -f "uvicorn app.main:app --port 8040" && sleep 1
[ "$1" = stop ] && { echo "Touchdown stopped."; exit 0; }
venv/bin/python -c 'import os,subprocess
subprocess.Popen(["./run_local.sh"], stdin=subprocess.DEVNULL, stdout=open("data/server.log","a"), stderr=subprocess.STDOUT, start_new_session=True)'
for _ in $(seq 40); do
  curl -s -o /dev/null http://localhost:8040/healthz && { echo "Touchdown runs on http://localhost:8040"; exit 0; }
  sleep 0.5
done
echo "Touchdown did not start. The reason is at the end of data/server.log:"; tail -5 data/server.log; exit 1
