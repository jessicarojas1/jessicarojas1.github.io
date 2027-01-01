#!/bin/bash
# Signet with an empty database, for the browser tests. Needs a built frontend (npm run build),
# an EMPTY database in SIGNET_E2E_DATABASE_URL, and the backend's Python in PYTHON.
set -euo pipefail
port=$1
here=$(cd "$(dirname "$0")/.." && pwd)
PYTHON=${PYTHON:-python}
cd "$here/../backend"
. tests/env.sh
state=$here/e2e/.state
rm -rf "$state"
mkdir -p "$state/mail" "$state/objects" "$state/metrics"
export PYTHONPATH=. SIGNET_ENVIRONMENT=development SIGNET_DATABASE_URL=${SIGNET_E2E_DATABASE_URL:?}
export SIGNET_BASE_URL=http://localhost:$port SIGNET_STATIC_DIR=${SIGNET_STATIC_DIR:-$here/dist}
export SIGNET_MAIL_DIR=$state/mail SIGNET_STORAGE_PATH=$state/objects
export SIGNET_METRICS_TOKEN=browser-tests-metrics-token PROMETHEUS_MULTIPROC_DIR=$state/metrics
"$PYTHON" -m alembic upgrade head
SIGNET_BOOTSTRAP_PASSWORD=first-password-for-tests "$PYTHON" -m app.cli bootstrap \
  --organization "Example Company" --email admin@example.com --name "Alex Admin"
trap 'kill $(jobs -p) 2>/dev/null || true' TERM INT EXIT
"$PYTHON" -m app.worker &
"$PYTHON" -m uvicorn app.main:app --host 127.0.0.1 --port "$port" --workers 2 --no-access-log &
wait
