#!/bin/bash
# web | worker | migrate | all | any other command
set -euo pipefail

storage=${SIGNET_STORAGE_PATH:-/data}

# Only where the image was built with SIGNET_IMAGE_USER=0. Root prepares what the host mounted,
# then this script starts again without root and without a way back to it.
if [ "$(id -u)" = 0 ]; then
  mkdir -p "$storage"
  [ "$(stat -c %u "$storage")" = 10001 ] || chown -R 10001:10001 "$storage"
  if [ -d /etc/secrets ]; then # Render's secret files, for example the seal certificate
    install -d -m 0700 /run/signet
    cp -rL /etc/secrets/. /run/signet/
    chown -R 10001:10001 /run/signet
  fi
  export HOME=/home/signet # root's home would make the database driver fail
  exec setpriv --reuid=10001 --regid=10001 --clear-groups --inh-caps=-all --no-new-privs "$0" "$@"
fi

check_storage() {
  [ "${SIGNET_STORAGE_BACKEND:-local}" = local ] || return 0
  mkdir -p "$storage" 2>/dev/null || true
  if [ ! -w "$storage" ]; then
    echo "Signet (user $(id -u)) cannot write to $storage. Make this user the owner of the disk." >&2
    exit 1
  fi
}

# The web processes add up their counters here. Only used when SIGNET_METRICS_TOKEN is set.
web() {
  PROMETHEUS_MULTIPROC_DIR=$(mktemp -d)
  export PROMETHEUS_MULTIPROC_DIR
  exec python -m uvicorn app.main:app --host 0.0.0.0 --port "${PORT:-8000}" --workers "${WEB_WORKERS:-2}" \
    --timeout-graceful-shutdown 20 --no-proxy-headers --no-access-log --no-server-header
}

case "${1:-web}" in
  web)
    check_storage
    web
    ;;
  worker)
    check_storage
    exec python -m app.worker
    ;;
  migrate) exec python -m alembic upgrade head ;;
  all)
    # For hosts that run a single container: migrate, then web and worker together.
    check_storage
    python -m alembic upgrade head
    # The first administrator, for hosts without a command line. Does nothing later on.
    if [ -n "${SIGNET_BOOTSTRAP_EMAIL:-}" ]; then
      python -m app.cli bootstrap --if-empty
    fi
    unset SIGNET_BOOTSTRAP_PASSWORD
    stopped=
    trap 'stopped=1' TERM INT
    python -m app.worker &
    (web) &
    wait -n || true
    # Asked to stop: let both finish what they are doing. Otherwise one of them ended by itself:
    # end the other one too and report a failure, so that the host restarts both.
    kill -TERM $(jobs -p) 2>/dev/null || true
    while [ -n "$(jobs -pr)" ]; do wait || true; done
    [ -n "$stopped" ] || exit 1
    ;;
  *) exec "$@" ;;
esac
