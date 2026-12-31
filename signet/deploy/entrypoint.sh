#!/bin/bash
# web | worker | migrate | all | any other command
set -euo pipefail

web() { exec python -m uvicorn app.main:app --host 0.0.0.0 --port "${PORT:-8000}" --workers "${WEB_WORKERS:-2}" --no-access-log --no-server-header; }

case "${1:-web}" in
  web) web ;;
  worker) exec python -m app.worker ;;
  migrate) exec python -m alembic upgrade head ;;
  all)
    # For hosts that run a single container: migrate, then web and worker together.
    # When one of them ends, the container ends, so that the host restarts both.
    python -m alembic upgrade head
    trap 'kill $(jobs -p) 2>/dev/null || true' TERM INT EXIT
    python -m app.worker &
    (web) &
    wait -n
    ;;
  *) exec "$@" ;;
esac
