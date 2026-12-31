#!/usr/bin/env bash
# Run Signet for local development: scripts/dev.sh [setup|run]
#
# Needs Python 3.12 with the backend installed, Node, and a PostgreSQL 16 database whose URL is in
# SIGNET_DATABASE_URL. Keys and the first password are generated once into backend/var/dev.env,
# which git ignores. They are for this machine only.
set -euo pipefail
cd "$(dirname "$0")/../backend"
python="${PYTHON:-python3}"
: "${SIGNET_DATABASE_URL:?Set SIGNET_DATABASE_URL to an empty PostgreSQL 16 database}"
env_file=var/dev.env
if [ ! -f "$env_file" ]; then
  mkdir -p var/mail
  key() { "$python" -c 'import base64, os; print(base64.b64encode(os.urandom(32)).decode())'; }
  umask 077
  cat > "$env_file" <<EOF
SIGNET_ENVIRONMENT=development
SIGNET_MASTER_KEY=$(key)
SIGNET_AUDIT_KEY=$(key)
SIGNET_JWT_SECRET=$(key)
SIGNET_BOOTSTRAP_PASSWORD=$("$python" -c 'import secrets; print(secrets.token_urlsafe(15))')
SIGNET_BASE_URL=http://localhost:${PORT:-8000}
SIGNET_STATIC_DIR=../frontend/dist
SIGNET_MAIL_DIR=var/mail
EOF
fi
set -a; . "$env_file"; set +a
export PYTHONPATH=.

setup() {
  "$python" -m alembic upgrade head
  "$python" -m app.cli bootstrap --organization "Example Company" --email admin@example.com --name "Alex Admin" \
    || echo "The database already has an administrator."
  echo "Sign in as admin@example.com with SIGNET_BOOTSTRAP_PASSWORD from backend/$env_file"
}

run() {
  trap 'kill 0' EXIT
  "$python" -m app.worker &
  "$python" -m uvicorn app.main:app --host 127.0.0.1 --port "${PORT:-8000}"
}

"${1:-run}"
