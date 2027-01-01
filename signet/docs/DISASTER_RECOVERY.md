# Backup and disaster recovery

## What holds state

| State | Where | If lost |
|---|---|---|
| Data, audit log, jobs | PostgreSQL | Everything |
| Document contents | Object storage (folder, S3, Azure) | Documents; evidence stays |
| `SIGNET_MASTER_KEY` and older ones | Your secret store | **No document can ever be read again** |
| `SIGNET_AUDIT_KEY` | Your secret store | The audit log can no longer be checked |
| Backup private key | Offline, outside the server | Backups cannot be read |
| Seal certificate | File or Key Vault | New documents cannot be sealed the same way |

Web, worker and proxy hold nothing that matters. Keys are **not** in the backups, on purpose.

## Objectives

Choose your own. These are what the supplied tools allow:

| | Target | Depends on |
|---|---|---|
| Recovery point | 24 hours (default) | `BACKUP_EVERY_HOURS`; minutes with managed PostgreSQL and point-in-time recovery |
| Recovery time | 4 hours (proposal) | Size of the documents. A drill with a small installation took seconds; large ones are not measured |

## Backups

`scripts/backup.sh` dumps the database first and the documents second, encrypts both for a certificate
(AES-256-GCM), and writes checksums. The server cannot read its own backups.

1. On another computer, create the key pair and store `backup.key` offline:

       openssl req -x509 -newkey rsa:4096 -days 3650 -subj "/CN=signet-backup" -keyout backup.key -out backup.crt

2. Copy only `backup.crt` next to `compose.yaml`. Set `BACKUP_DIR` in `.env` to a folder on another disk that
   user id 10001 can write to.
3. `docker compose --profile backup up -d --build`
4. Copy the folder to another place, for example with your normal backup software. A backup on the same
   server does not survive the loss of that server.

With S3 or Azure: turn on versioning, soft delete and replication for the documents, and back up the
database alone, or use the managed service's point-in-time recovery.

`pg_dump` and `pg_restore` must have the same major version as the server. The scripts check it.

## Restore runbook

1. Stop Signet, so that nobody writes: `docker compose stop web worker`
2. Keep the damaged state. Do not delete volumes; rename them or start on a new server.
3. Create an empty database, owned by `signet_app`, and an empty folder for the documents.
4. Bring `backup.crt`, `backup.key` and the backup folder to the computer that restores. It needs `psql`,
   `pg_restore` of the server's version, and OpenSSL 3.
5. Restore:

       export SIGNET_DATABASE_URL=postgresql://signet_app:PASSWORD@HOST:5432/signet
       export OBJECTS_DIR=/srv/signet/objects BACKUP_CERT=backup.crt BACKUP_KEY=backup.key
       scripts/restore.sh /backups/signet-YYYYMMDDTHHMMSSZ

   The script refuses a damaged backup, a database with tables and a folder with files.
6. `chown -R 10001:10001 /srv/signet/objects` and make it the `objects` volume.
7. Start with the **original** `SIGNET_MASTER_KEY` and `SIGNET_AUDIT_KEY`: `docker compose up -d`
8. Check the audit log: `docker compose run --rm web python -m app.cli verify-audit`
9. Sign in, open an old completed document, complete a new one.
10. Delete `backup.key` from this computer. Tell senders which hours are missing: documents signed after
    the backup have to be sent again.

**After restoring only the database** to an earlier point, do not start the worker at once. Its daily sweep
removes objects that no row refers to, so documents from after that point would be lost for good. Copy the
bucket first, or recover newer rows.

## Verification cadence

- Every backup: checksums, and the container turns unhealthy when it fails.
- Monthly, and after every update: a drill. It restores into a new database, compares all tables,
  objects, row-level security and triggers, checks the audit log, and proves that damaged backups are
  refused. It only reads the source, which should be idle:

      ADMIN_URL=postgresql://postgres@HOST:5432/postgres OBJECTS_DIR=… SIGNET_DATABASE_URL=… scripts/restore_drill.sh

- Yearly: the full runbook on another server, with the offline key, and with a stopwatch.

## High availability

Web and worker can run several times with shared object storage. Use a PostgreSQL with a standby and
automatic failover; Signet reconnects. During a failover requests fail for a moment, and jobs continue
afterwards. A single server has no failover: its recovery is this runbook. Failover has not been tested.
