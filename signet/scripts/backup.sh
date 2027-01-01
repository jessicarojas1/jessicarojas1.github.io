#!/bin/bash
# Back up the database and the local document store, encrypted for a certificate.
#
#   SIGNET_DATABASE_URL=… OBJECTS_DIR=/data BACKUP_CERT=backup.crt scripts/backup.sh /backups
#
# Only the holder of the certificate's private key can read a backup, so this server cannot.
# Create the pair on another computer:
#   openssl req -x509 -newkey rsa:4096 -days 3650 -subj "/CN=signet-backup" -keyout backup.key -out backup.crt
# Needs psql and pg_dump of the same major version as the server, and OpenSSL 3. A newer pg_dump
# writes settings that an older server refuses when the backup is restored.
# OBJECTS_DIR is optional: S3 and Azure containers have their own versioning and replication.
set -euo pipefail
umask 077
target=${1:?Usage: backup.sh <folder>}
: "${SIGNET_DATABASE_URL:?}" "${BACKUP_CERT:?}"
keep_days=${BACKUP_KEEP_DAYS:-30}
url=${SIGNET_DATABASE_URL/+psycopg/}
stamp=$(date -u +%Y%m%dT%H%M%SZ)
work="$target/.partial-$stamp"
mkdir -p "$work"
trap 'rm -rf "$work"' EXIT
seal() { openssl cms -encrypt -binary -stream -outform DER -aes-256-gcm -recip "$BACKUP_CERT" -out "$1"; }

# The database first: every document it names then already exists in the store.
# The application's account sees rows only in a system session. Without the setting, the dump would
# be empty instead of failing, so check it.
export PGOPTIONS="-c app.system=on"
if [ "$(psql "$url" -Atc "SELECT count(*) > 0 FROM organizations")" != t ]; then
  echo "No organization is visible to this database account. Nothing was backed up." >&2; exit 1
fi
server=$(psql "$url" -Atc "SHOW server_version_num")
client=$(pg_dump --version); client=${client#*) }; client=${client%%.*} # "pg_dump (PostgreSQL) 16.4"
if [ "$client" != "$((server / 10000))" ]; then
  echo "pg_dump is version $client, the server $((server / 10000)). Use the same version." >&2; exit 1
fi
pg_dump --format=custom --no-owner --enable-row-security --dbname="$url" | seal "$work/database.dump.cms"
if [ -n "${OBJECTS_DIR:-}" ]; then
  tar -C "$OBJECTS_DIR" -cf - . | seal "$work/objects.tar.cms"
fi
(cd "$work" && openssl dgst -sha256 -r ./*.cms > SHA256SUMS)
mv "$work" "$target/signet-$stamp"
trap - EXIT
find "$target" -maxdepth 1 -type d -name 'signet-*' -mtime "+$keep_days" -exec rm -rf {} +
echo "Backup written to $target/signet-$stamp"
