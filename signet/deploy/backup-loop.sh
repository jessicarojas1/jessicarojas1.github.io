#!/bin/bash
# One backup now, then one every BACKUP_EVERY_HOURS. The container is unhealthy while the last one failed.
set -uo pipefail
trap "exit 0" TERM INT
while true; do
  if backup.sh /backups; then date -u > /tmp/last-ok; rm -f /tmp/failed; else touch /tmp/failed; echo "BACKUP FAILED" >&2; fi
  sleep "$((${BACKUP_EVERY_HOURS:-24} * 3600))" &
  wait $!
done
