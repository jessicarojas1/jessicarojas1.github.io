# Signet

Self-hosted PDF signing, approval and workflow platform. It does the work an organization would
otherwise buy from Adobe Acrobat Sign or DocuSign, on its own servers, without sending documents to
anybody else.

**Status: release candidate.** The functions below exist, are connected from end to end and have
automated tests. Sample files looked right in Adobe Acrobat in one check by hand. Some things can
only be proven in your own environment, such as Microsoft 365 and cloud accounts. [OPEN_ITEMS.md](OPEN_ITEMS.md) lists them. Read it before production use.

## What it does

- Upload, check, merge, split, rotate and reorder PDFs, and place 31 kinds of fields on them.
- Collect typed, drawn or uploaded signatures, with consent and evidence, from colleagues and from
  outsiders who have no account.
- Collect certificate signatures (PAdES) whose key never leaves the signer's browser.
- Route documents one after the other, in parallel, or through a workflow drawn in the browser, with
  conditions, quorums, deadlines, reminders and escalation.
- Templates with approval, 14 samples, bulk sending from CSV, recurring documents.
- A seal, a Certificate of Completion, a tamper-evident audit log and a verification page.
- Retention, legal holds, disposal, classifications, access reviews, reports, branding.
- Two-step sign-in, single sign-on, and accounts managed by your directory (SCIM).
- Prometheus metrics, REST API, signed webhooks, and Microsoft 365, Sentinel and SIEM connections, including GCC High.

## What it does not claim

It is not certified, FedRAMP authorized or approved for CUI, and using it does not make anyone
compliant. A self-made certificate will not appear as trusted in Adobe Acrobat. Acrobat was
checked once by hand with sample files, not in every version, see
[ACROBAT_COMPATIBILITY](docs/ACROBAT_COMPATIBILITY.md).

## Deployment models

| Model | Guide |
|---|---|
| Developer computer | [LOCAL_DEVELOPMENT](deployments/LOCAL_DEVELOPMENT.md) |
| One Linux server, Docker Compose | [SINGLE_LINUX_SERVER](deployments/SINGLE_LINUX_SERVER.md) |
| Kubernetes | [KUBERNETES](deployments/KUBERNETES.md) |
| AWS Commercial and GovCloud | [AWS](deployments/AWS.md) |
| Azure Commercial and Government | [AZURE](deployments/AZURE.md) |
| No internet access | [AIRGAPPED](deployments/AIRGAPPED.md) |
| Render | [`render.yaml`](render.yaml), [DEPLOYMENT](docs/DEPLOYMENT.md#deployment-models) |

## Repository layout

| Path | Content |
|---|---|
| `backend/app/core` | Settings, cryptography, database, permissions, outbound requests |
| `backend/app/pdf` | PDF operations in a confined process, and signature creation |
| `backend/app/workflow` | Workflow format, rules, engine, calendar, document states |
| `backend/app/services` | Documents, signing, storage, jobs, audit, reports, integrations |
| `backend/app/api` | REST API |
| `backend/alembic` | Database migrations |
| `frontend/src` | React application |
| `database/schema.sql` | Complete schema, generated |
| `deploy`, `compose.yaml`, `Dockerfile`, `render.yaml` | Deployment files |
| `scripts` | Development, backup, restore, restore drill |
| `sbom` | Software bill of materials (CycloneDX) |

## Technology

Python 3.12, FastAPI, SQLAlchemy, PostgreSQL 16, pyHanko, pikepdf, PDFium, React 19, TypeScript,
Vite, PDF.js, React Flow. There is no Redis and no message broker: jobs are rows in PostgreSQL. All
packages, versions and licences: [DEPENDENCIES](docs/DEPENDENCIES.md). No database extension and no
system package beyond the Python image is needed.

## Quick start (local development)

Needs Python 3.12, Node 24 and PostgreSQL 16 with an empty database whose owner is neither a
superuser nor `BYPASSRLS`.

    cd signet/backend && pip install --require-hashes -r requirements-dev.lock
    cd ../frontend && npm ci --ignore-scripts && npm run build && cd ..
    export SIGNET_DATABASE_URL=postgresql://signet_app@127.0.0.1:5432/signet
    scripts/dev.sh setup
    scripts/dev.sh run

Open http://localhost:8000. The first password is in `backend/var/dev.env`, and emails are written to
`backend/var/mail`.

## Common commands

| Command | Purpose |
|---|---|
| `python -m pytest -n 4` in `backend` | Backend tests, see [TESTING](TESTING.md) |
| `npx vitest run`, `npx tsc --noEmit` in `frontend` | Frontend tests and types |
| `npx playwright test` in `frontend` | Browser tests, see [TESTING](TESTING.md#browser-tests) |
| `python -m app.cli reset-mfa --email …` | Help somebody who lost their second factor |
| `python -m app.cli gen-key` | Make a key for the settings |
| `python -m app.cli bootstrap …` | Create the organization and its first administrator |
| `python -m app.cli verify-audit` | Check the audit log |
| `python -m alembic upgrade head` | Apply migrations |
| `scripts/backup.sh`, `scripts/restore.sh`, `scripts/restore_drill.sh` | [Disaster recovery](docs/DISASTER_RECOVERY.md) |

## Build status

`.github/workflows/signet-ci.yml` runs the linter, migrations, all tests, also in a real browser, the image build, a start in
production mode, a restore drill and vulnerability scans on every change. The last result that was
looked at is in [TESTING.md](TESTING.md).

## Documentation

For users: [user guide](docs/USER_GUIDE.md), [workflow guide](docs/WORKFLOW_GUIDE.md).
For administrators: [administrator guide](docs/ADMIN_GUIDE.md), [troubleshooting](docs/TROUBLESHOOTING.md),
[GCC High](docs/GCC_HIGH.md).
For operators: [deployment](docs/DEPLOYMENT.md), [disaster recovery](docs/DISASTER_RECOVERY.md).
For developers: [architecture](docs/ARCHITECTURE.md), [data model](docs/DATA_MODEL.md), [API](docs/API.md),
[decisions](DECISIONS.md), [testing](TESTING.md), [project guide](CLAUDE.md).
For reviewers: [security](docs/SECURITY.md), [threat model](docs/THREAT_MODEL.md),
[control responsibilities](docs/COMPLIANCE_MATRIX.md), [digital signatures](docs/DIGITAL_SIGNATURES.md),
[Acrobat compatibility](docs/ACROBAT_COMPATIBILITY.md), [dependencies](docs/DEPENDENCIES.md).
Project state: [requirements](REQUIREMENTS.md), [plan and progress](IMPLEMENTATION_PLAN.md),
[open items and roadmap](OPEN_ITEMS.md), [changelog](CHANGELOG.md).
