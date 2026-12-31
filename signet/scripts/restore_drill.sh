#!/bin/bash
# Prove that a backup can be restored: back up, restore into a new database, compare every table,
# check the audit chain, and check that damaged or misdirected restores are refused.
#
#   ADMIN_URL=postgresql://postgres@host:5432/postgres   (may create databases)
#   SIGNET_DATABASE_URL=postgresql://signet_app@host:5432/signet  OBJECTS_DIR=…  scripts/restore_drill.sh
#
# The source is only read. The new database "signet_drill" is removed at the end.
set -euo pipefail
: "${ADMIN_URL:?}" "${SIGNET_DATABASE_URL:?}" "${OBJECTS_DIR:?}"
here=$(cd "$(dirname "$0")" && pwd)
source_url=${SIGNET_DATABASE_URL/+psycopg/}
drill_url=$(sed -E 's#/[^/?]+(\?|$)#/signet_drill\1#' <<<"$source_url")
owner=$(psql "$source_url" -Atc "SELECT current_user")
work=$(mktemp -d)
created=
cleanup() { rm -rf "$work"; [ -z "$created" ] || psql -q "$ADMIN_URL" -c "DROP DATABASE signet_drill"; }
trap cleanup EXIT
fail() { echo "DRILL FAILED: $1" >&2; exit 1; }

psql -q "$ADMIN_URL" -c "CREATE DATABASE signet_drill OWNER \"$owner\"" # fails if it exists
created=1
openssl req -x509 -newkey rsa:3072 -days 1 -nodes -subj "/CN=drill" -keyout "$work/key.pem" -out "$work/crt.pem" 2>/dev/null
export BACKUP_CERT="$work/crt.pem" BACKUP_KEY="$work/key.pem"
started=$SECONDS
"$here/backup.sh" "$work/backups"
backup=$(echo "$work"/backups/signet-*)
SIGNET_DATABASE_URL="$drill_url" OBJECTS_DIR="$work/objects" "$here/restore.sh" "$backup"
echo "Backup and restore took $((SECONDS - started)) seconds."

counts="SELECT tablename || ' ' || (xpath('/row/c/text()', query_to_xml('SELECT count(*) c FROM ' || quote_ident(tablename), false, true, '')))[1]::text FROM pg_tables WHERE schemaname = 'public' ORDER BY 1"
export PGOPTIONS="-c app.system=on"
psql "$source_url" -Atc "$counts" > "$work/source.txt"
psql "$drill_url" -Atc "$counts" > "$work/drill.txt"
grep -qE '^organizations [1-9]' "$work/drill.txt" || fail "no organization was restored"
diff "$work/source.txt" "$work/drill.txt" || fail "row counts differ (was the source in use?)"
diff -r "$OBJECTS_DIR" "$work/objects" || fail "stored objects differ"
echo "$(wc -l < "$work/drill.txt" | tr -d ' ') tables and all stored objects match."
protected="SELECT count(*) || ' ' || count(*) FILTER (WHERE relforcerowsecurity) || ' ' || (SELECT count(*) FROM pg_policies) || ' ' || (SELECT count(*) FROM pg_trigger WHERE NOT tgisinternal) FROM pg_class WHERE relrowsecurity"
[ "$(psql "$source_url" -Atc "$protected")" = "$(psql "$drill_url" -Atc "$protected")" ] || fail "row-level security or triggers differ"
unset PGOPTIONS
(cd "$here/../backend" && SIGNET_DATABASE_URL="$drill_url" PYTHONPATH=. "${PYTHON:-python}" -m app.cli verify-audit) || fail "the audit chain is broken"

if SIGNET_DATABASE_URL="$drill_url" OBJECTS_DIR="$work/other" "$here/restore.sh" "$backup" 2>/dev/null; then fail "a full database was accepted"; fi
printf 'x' | dd of="$backup/database.dump.cms" bs=1 seek=5000 conv=notrunc 2>/dev/null
if SIGNET_DATABASE_URL="$drill_url" "$here/restore.sh" "$backup" >/dev/null 2>&1; then fail "a damaged backup was accepted"; fi
echo "DRILL PASSED"
