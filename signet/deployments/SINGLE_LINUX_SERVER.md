# Single Linux server

## 1. Architecture

Docker Compose runs PostgreSQL, the migration, the web service, the worker and a Caddy proxy that
obtains TLS certificates. Optional profiles add malware scanning and scheduled backups.

## 2. Topology

    internet ──443──> proxy (Caddy) ──> web ──┐
                                              ├──> db        (network "internal", no way out)
                                     worker ──┤
                                              ├──> volume "objects" (ciphertext)
                         backup (profile) ────┘──> BACKUP_DIR on another disk

## 3. Prerequisites

- 64-bit Linux with Docker Engine and the Compose plugin. 4 CPU cores, 8 GB memory and an encrypted
  disk are a sensible start. Load has not been measured, see [OPEN_ITEMS.md](../OPEN_ITEMS.md).
- A DNS name that points to the server. Ports 80 and 443 reachable.
- An SMTP server. Without it, nobody outside gets a signing link.

## 4. Identity and credentials

A single server has no cloud identity, so secrets are in `.env`. Give it mode `600` and an owner
that only operators can use. The application's database account is not a superuser: `deploy/init-db.sh`
creates it. People should sign in with single sign-on; see the OIDC settings.

If the server runs in AWS or Azure and uses S3, Blob Storage or Key Vault, use an instance role or a
managed identity. Never put cloud keys in `.env`. Policies: [AWS.md](AWS.md), [AZURE.md](AZURE.md).

## 5. Environment variables

| Variable | Example | Purpose |
|---|---|---|
| `SIGNET_BASE_URL` | `https://sign.example.com` | Address in links. Must be https |
| `SIGNET_DOMAIN` | `sign.example.com` | Name the proxy gets a certificate for |
| `SIGNET_MASTER_KEY` | `openssl rand -base64 32` | Encrypts documents and stored secrets |
| `SIGNET_AUDIT_KEY` | `openssl rand -base64 32` | Protects the audit chain |
| `SIGNET_JWT_SECRET` | `openssl rand -base64 32` | Signs access tokens |
| `POSTGRES_PASSWORD`, `SIGNET_DB_PASSWORD` | `openssl rand -hex 24` | Database accounts |
| `SIGNET_SMTP_HOST` … | `smtp.example.com` | Email |
| `BACKUP_DIR` | `/mnt/backup/signet` | Target of the backup profile |
| `SIGNET_CLAMAV_HOST` | `clamav` | Turns on scanning with the scan profile |

## 6. Configuration references

| Variable | Example | Purpose |
|---|---|---|
| `SIGNET_TRUSTED_PROXIES` | `1` | Set by `compose.yaml`. Add one per proxy you put in front |
| `BACKUP_EVERY_HOURS`, `BACKUP_KEEP_DAYS` | `24`, `30` | Backup schedule and retention |

For an organization seal, mount the file into `web` and `worker` with a `compose.override.yaml` and
set `SIGNET_SEAL_P12_PATH` and `SIGNET_SEAL_P12_PASSWORD`. User id 10001 has to be able to read it.

Install:

    cp .env.example .env && chmod 600 .env      # fill it in
    docker compose up -d --build
    docker compose run --rm web python -m app.cli bootstrap --organization "Your company" --email you@example.com --name "Your name"

## 7. Verification

- `curl https://sign.example.com/health/ready` answers `{"status":"ok"}`.
- `docker compose ps` shows `web` and `db` healthy and `worker` running.
- Sign in and change the password. Administration, System health shows email and storage.
- Upload a PDF, send it to yourself, sign it. It reaches Completed.
- `docker compose exec web ls /data` lists objects. They are ciphertext.

## 8. Day-2 operations

- Update: back up, `git pull`, `docker compose up -d --build`. The migration runs first.
- Roll back: start the previous image. If the update contained a migration, restore the backup.
- Backups: create the key pair as described in `scripts/backup.sh`, keep the private key elsewhere,
  then `docker compose --profile backup up -d`. The container turns unhealthy when a backup fails.
- Watch `docker compose logs`, disk space, and Administration, Background jobs for failed jobs.

## 9. Troubleshooting

| Symptom | Check |
|---|---|
| `web` stops at once | The log names the missing or weak setting. It refuses to start on purpose |
| Links use a wrong address | `SIGNET_BASE_URL` |
| No certificate | DNS, port 80, `docker compose logs proxy` |
| No email | Administration, Background jobs shows the SMTP error |
| Upload refused as too large | `SIGNET_MAX_UPLOAD_MB` and `max_size` in `deploy/Caddyfile` |
