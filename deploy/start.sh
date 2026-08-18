#!/usr/bin/env bash
# Start the app. Defaults to localhost-only; override with HOST/PORT.
#
#   ./deploy/start.sh                 # http://127.0.0.1:8000
#   HOST=0.0.0.0 ./deploy/start.sh    # LAN/VPS — requires an access token
set -euo pipefail

cd "$(dirname "$0")/.."
HOST="${HOST:-127.0.0.1}"
PORT="${PORT:-8000}"
WORKERS="${WORKERS:-1}"

[ -x .venv/bin/uvicorn ] || { echo "Run ./deploy/install.sh first."; exit 1; }

# The app refuses to serve unauthenticated on a public interface; tell it which
# interface it is actually on so that check is accurate.
export PROPERTYAUDIT_BIND_HOST="$HOST"

# SQLite + an in-process job queue means one worker. Scaling out would need a
# shared queue and Postgres; for a single operator it would only add failure modes.
cd backend
exec ../.venv/bin/uvicorn app.main:app --host "$HOST" --port "$PORT" --workers "$WORKERS"
