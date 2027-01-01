# Deployment guide

1. [Deployment models](#deployment-models)
2. [Prerequisites](#prerequisites)
3. [Configuration and secrets](#configuration-and-secrets)
4. [Database migrations](#database-migrations)
5. [The worker](#the-worker)
6. [Metrics](#metrics)
7. [Ollama configuration](#ollama-configuration)
8. [GPU acceleration](#gpu-acceleration)
9. [Production checklist](#production-checklist)

## Deployment models

| Model | Processes | Objects | Guide |
|---|---|---|---|
| Developer computer | `scripts/dev.sh` | Folder | [LOCAL_DEVELOPMENT](../deployments/LOCAL_DEVELOPMENT.md) |
| One server | `web`, `worker`, proxy, database in Compose | Volume | [SINGLE_LINUX_SERVER](../deployments/SINGLE_LINUX_SERVER.md) |
| Kubernetes, EKS, AKS | Two Deployments and a migration Job | S3 or Azure | [KUBERNETES](../deployments/KUBERNETES.md), [AWS](../deployments/AWS.md), [AZURE](../deployments/AZURE.md) |
| No internet | As one server or Kubernetes | Volume or S3-compatible | [AIRGAPPED](../deployments/AIRGAPPED.md) |
| Render | `all` in one container | Disk | [RENDER](RENDER.md) |

**First administrator without a command line:** when `SIGNET_BOOTSTRAP_EMAIL` is set, `all` creates the organization and the
administrator at the first start. Later starts change nothing. Remove the password afterwards.

## Prerequisites

- PostgreSQL 16 and a database owned by an account that is **neither a superuser nor `BYPASSRLS`**.
  Otherwise row-level security has no effect.
- A DNS name and a TLS certificate. Production refuses an address without `https://`.
- SMTP, or the Outlook integration. Without email, outside signers get no link and no code.
- For single sign-on: an OpenID Connect provider. Redirect address:
  `https://<name>/api/v1/auth/sso/callback`.
- Optional: a seal certificate, a timestamp service, ClamAV.
- Linux 5.13 or later for the file confinement of the PDF process.

Size: on one developer computer (10 cores) four web processes and one worker answered about 330 requests per second with
100,000 documents, and completed a document in 3 to 8 seconds, [details](../TESTING.md#load). Uploading, sending, signing
and sealing start PDF processes and need the most CPU. Start with 4 cores and 8 GB for a few hundred people, and measure; that
recommendation is an estimate. Plan `SIGNET_PDF_MEMORY_MB` times `SIGNET_PDF_PARALLEL` per process as the worst case for memory: 6 GB for two web processes and 3 GB for a worker, as delivered.

## Configuration and secrets

Set variables in the environment, or as files in `/run/secrets` named in lower case (`signet_master_key`).
An environment variable wins over a file.

**Required**

| Variable | Example | Purpose |
|---|---|---|
| `SIGNET_DATABASE_URL` | `postgresql://signet_app:…@db/signet` | Database |
| `SIGNET_BASE_URL` | `https://sign.example.com` | Address in links. On Render it may stay empty: `RENDER_EXTERNAL_URL` is used |
| `SIGNET_MASTER_KEY` | `openssl rand -base64 32` | Encrypts documents and secrets |
| `SIGNET_AUDIT_KEY` | `openssl rand -base64 32` | Protects the audit log |
| `SIGNET_JWT_SECRET` | `openssl rand -base64 32` | Signs access tokens |

**General**

| Variable | Default | Purpose |
|---|---|---|
| `SIGNET_ENVIRONMENT` | `production` | `development` and `test` relax the checks |
| `SIGNET_PREVIOUS_MASTER_KEYS` | | Older keys, comma separated |
| `SIGNET_TRUSTED_PROXIES` | `0` | Number of proxies that add to `X-Forwarded-For` |
| `SIGNET_CLIENT_IP_HEADER` | | Header in which the outermost proxy names the visitor, for example `CF-Connecting-IP`. Wins over the number of proxies. Only when that proxy **overwrites** the header and nobody can go around it |
| `SIGNET_BOOTSTRAP_ORGANIZATION`, `_NAME`, `_EMAIL`, `_PASSWORD` | | First administrator, see above |
| `SIGNET_IMAGE_USER` | `10001` | While building. `0` only for hosts whose disks belong to root: the start script then hands the disk over and gives up root |
| `SIGNET_RECORD_IP` | `true` | Store addresses in evidence and audit log. `false` overrides the setting of every organization |
| `SIGNET_DB_POOL_SIZE` | `10` | Connections per process |
| `WEB_WORKERS`, `PORT` | `2`, `8000` | Web processes and port of the container |
| `SIGNET_WORKER_THREADS` | `4` | Background jobs at a time, per worker. Each needs a database connection, and a PDF process while it seals |
| `SIGNET_METRICS_TOKEN` | | At least 24 characters. Turns on `/metrics` |
| `SIGNET_LOG_LEVEL` | `INFO` | |
| `SIGNET_STATIC_DIR` | set in the image | Built frontend |

**Sessions and limits**

| Variable | Default | Purpose |
|---|---|---|
| `SIGNET_ACCESS_MINUTES`, `SIGNET_SESSION_IDLE_MINUTES`, `SIGNET_SESSION_HOURS` | `10`, `60`, `12` | Lifetimes |
| `SIGNET_LOGIN_MAX_FAILURES`, `SIGNET_LOGIN_LOCK_MINUTES` | `5`, `15` | Lockout |
| `SIGNET_LOGIN_RATE_PER_MINUTE`, `SIGNET_RATE_LIMIT_PER_MINUTE` | `60`, `600` | Requests per minute |
| `SIGNET_MAX_UPLOAD_MB` | `100` | Also raise `max_size` in `deploy/Caddyfile` |

**Documents**

| Variable | Default | Purpose |
|---|---|---|
| `SIGNET_STORAGE_BACKEND` | `local` | `local`, `s3` or `azure` |
| `SIGNET_STORAGE_PATH` | `/data` in the image | Folder for `local` |
| `SIGNET_S3_BUCKET`, `_REGION`, `_ENDPOINT`, `_KMS_KEY` | | S3 or compatible |
| `SIGNET_AZURE_ACCOUNT_URL`, `_CONTAINER`, `_AUTHORITY_HOST` | `signet`, `login.microsoftonline.com` | Azure Blob Storage |
| `SIGNET_SCRATCH_DIR` | system | Where files are decrypted while in use. Use memory or an encrypted disk |
| `SIGNET_PDF_TIMEOUT_SECONDS`, `_MEMORY_MB`, `_PARALLEL` | `90`, `1536`, `2` | Limits of PDF processes |
| `SIGNET_CLAMAV_HOST`, `_PORT` | off, `3310` | Malware scan. Uploads fail while it is set and unreachable |

**Email**

| Variable | Default | Purpose |
|---|---|---|
| `SIGNET_SMTP_HOST`, `_PORT`, `_SECURITY`, `_USERNAME`, `_PASSWORD` | `587`, `starttls` | Mail server |
| `SIGNET_MAIL_FROM` | `signet@localhost` | Sender |
| `SIGNET_MAIL_DIR` | | Development only: write emails to a folder |

**Signatures and outgoing connections**

| Variable | Default | Purpose |
|---|---|---|
| `SIGNET_SEAL_P12_PATH`, `_PASSWORD` | | Organization seal from a file |
| `SIGNET_SEAL_KEYVAULT_URL`, `_KEY`, `SIGNET_SEAL_CERT_PATH` | | Seal with an RSA key in Azure Key Vault |
| `SIGNET_TSA_URL` | | RFC 3161 timestamp service |
| `SIGNET_REVOCATION_MODE` | `soft` | `off`, `soft` (sign if no answer), `hard` (refuse) |
| `SIGNET_INTERNAL_PKI_HOSTS` | | OCSP and CRL hosts that may have private addresses |
| `SIGNET_OUTBOUND_ALLOWLIST` | | When set, every other host is refused |
| `SIGNET_ALLOW_PRIVATE_WEBHOOKS` | `false` | Allow integrations and webhooks inside the network |
| `SIGNET_CA_FILE` | | Additional authorities for TLS |

**Single sign-on**

| Variable | Default | Purpose |
|---|---|---|
| `SIGNET_OIDC_ISSUER`, `_CLIENT_ID`, `_CLIENT_SECRET` | | Provider |
| `SIGNET_OIDC_SCOPES`, `_GROUPS_CLAIM` | `openid profile email`, `groups` | |
| `SIGNET_OIDC_REQUIRED_AMR` | | For example `mfa` |
| `SIGNET_OIDC_AUTO_PROVISION` | `true` | Create accounts at the first sign-in |
| `SIGNET_LOCAL_LOGIN` | `true` | Allow passwords |

## Database migrations

The migration has to finish before the new version starts. Compose and the Kubernetes Job do that.

    docker compose run --rm migrate                     # Compose
    docker run --rm --env-file .env signet:latest migrate   # any container host
    cd backend && python -m alembic upgrade head        # without a container
    python -m alembic current                           # show the state

Then create the first administrator once: `python -m app.cli bootstrap --organization "…" --email … --name "…"`.
If the last administrator loses phone and recovery codes: `python -m app.cli reset-mfa --email …`. It is recorded in the audit log.

`database/schema.sql` creates the same schema by hand. Migrations are written to go forwards. To go back,
restore the backup that you made before the update.

## The worker

`worker` sends emails, seals documents, checks deadlines, delivers webhooks, and runs exports, schedules
and clean-up. Without it documents are signed but never completed. Several workers can run; they lock jobs
in the database. It has no port: watch "Queue delay" in Administration, Health and jobs.

## Metrics

Set `SIGNET_METRICS_TOKEN` (`openssl rand -hex 24`) and let Prometheus read `/metrics`:

    scrape_configs:
      - job_name: signet
        scheme: https
        authorization: { credentials_file: /etc/prometheus/signet-token }
        static_configs: [{ targets: ["sign.example.com"] }]

| Metric | Meaning | Suggested alert |
|---|---|---|
| `signet_http_requests_total` | Requests by route, method and status | Share of `5..` above 1 % |
| `signet_http_request_seconds` | Time to answer, as a histogram | 95 % above 2 s |
| `signet_job_delay_seconds` | Age of the oldest job that is due | Above 300: the worker is down or too slow |
| `signet_jobs{status="dead"}` | Jobs that failed for good | Above 0 |
| `signet_open_tasks`, `signet_overdue_tasks`, `signet_active_sessions` | Use | |

Counters belong to one container; scrape each replica and add them up. The `signet_job…`, `…_tasks` and `…_sessions` values come
from the database and are the same everywhere, so use `max`. The container adds up its web processes by itself.

## Ollama configuration

Not applicable. Signet has no AI function and calls no language model, hosted or local. Nothing has to be
installed for it, also not in a closed network.

## GPU acceleration

Not applicable, for the same reason. PDF processing uses the CPU only.

## Production checklist

### Secrets & identity

- [ ] Three different keys, created for this installation, stored outside the server as well
- [ ] Single sign-on with MFA works, or two-step sign-in is required; one emergency account has a sealed password
- [ ] Cloud access through roles or managed identities, no static keys
- [ ] The database account is no superuser and has no `BYPASSRLS`

### Transport & exposure

- [ ] Only the proxy is reachable; HTTP redirects to HTTPS
- [ ] *Check now* under Health and jobs finds no problem, and shows your real address (`SIGNET_TRUSTED_PROXIES` or `SIGNET_CLIENT_IP_HEADER`)
- [ ] Connections to PostgreSQL leave the host only with TLS (`?sslmode=verify-full`)
- [ ] `SIGNET_OUTBOUND_ALLOWLIST` is set where the network demands it

### Hardening

- [ ] The log has no warning about Landlock
- [ ] Containers run without root, with a read-only file system, as the files provide
- [ ] Malware scanning is on, or its absence is accepted
- [ ] Image scanned; packages without known critical vulnerabilities
- [ ] Classifications, outside signing and retention match your policy
- [ ] A lawyer checked consent text, privacy notice and document rules, and the review is recorded

### Resilience & operations

- [ ] Backups run, leave the server, and a restore drill passed
- [ ] Alerts on `/health/ready`, failed backups, failed jobs, job delay and disk space
- [ ] Audit events flow to a SIEM
- [ ] A test document was completed, sealed and checked in Adobe Acrobat
- [ ] Every item in [OPEN_ITEMS](../OPEN_ITEMS.md) was read and accepted
