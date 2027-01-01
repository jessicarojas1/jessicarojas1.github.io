#!/bin/bash
# Restore a backup into an EMPTY database and an EMPTY folder. Refuses anything else.
#
#   SIGNET_DATABASE_URL=… OBJECTS_DIR=/data BACKUP_CERT=backup.crt BACKUP_KEY=backup.key scripts/restore.sh /backups/signet-…
#
# Afterwards, start Signet with the original SIGNET_MASTER_KEY and SIGNET_AUDIT_KEY and run
#   python -m app.cli verify-audit
set -euo pipefail
umask 077
from=${1:?Usage: restore.sh <backup folder>}
: "${SIGNET_DATABASE_URL:?}" "${BACKUP_CERT:?}" "${BACKUP_KEY:?}"
url=${SIGNET_DATABASE_URL/+psycopg/}
(cd "$from" && openssl dgst -sha256 -r ./*.cms | diff - SHA256SUMS) || { echo "The backup is damaged." >&2; exit 1; }
server=$(psql "$url" -Atc "SHOW server_version_num")
client=$(pg_restore --version); client=${client#*) }; client=${client%%.*} # "pg_restore (PostgreSQL) 16.4"
if [ "$client" != "$((server / 10000))" ]; then
  echo "pg_restore is version $client, the server $((server / 10000)). Use the same version." >&2; exit 1
fi
tables=$(psql "$url" -Atc "SELECT count(*) FROM pg_tables WHERE schemaname = 'public'")
if [ "$tables" != 0 ]; then
  echo "The target database is not empty." >&2; exit 1
fi
if [ -f "$from/objects.tar.cms" ]; then
  : "${OBJECTS_DIR:?This backup contains documents. Set OBJECTS_DIR.}"
  mkdir -p "$OBJECTS_DIR"
  if [ -n "$(ls -A "$OBJECTS_DIR")" ]; then echo "$OBJECTS_DIR is not empty." >&2; exit 1; fi
fi
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
# Decrypt completely before use: the authentication tag is checked at the end.
open_sealed() { openssl cms -decrypt -binary -inform DER -in "$1" -recip "$BACKUP_CERT" -inkey "$BACKUP_KEY" -out "$2"; }
open_sealed "$from/database.dump.cms" "$work/database.dump"
export PGOPTIONS="-c app.system=on"
pg_restore --no-owner --exit-on-error --single-transaction --dbname="$url" "$work/database.dump"
if [ -f "$from/objects.tar.cms" ]; then
  open_sealed "$from/objects.tar.cms" "$work/objects.tar"
  tar -C "$OBJECTS_DIR" -xf "$work/objects.tar"
fi
echo "Restored $from"
