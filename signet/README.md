# Signet

Self-hosted PDF signing, approval and workflow platform.

**Status: in development, not deployable yet.** The backend foundation and the document and
signing cores exist and are tested. Sending, workflows, the signing pages, the web interface and
the deployment files do not exist yet. [IMPLEMENTATION_PLAN.md](IMPLEMENTATION_PLAN.md) lists what
is done and what is not.

| Path | Content |
|---|---|
| `backend/app/core` | Configuration, crypto, database, permissions, outbound HTTP guard |
| `backend/app/pdf` | Sandboxed PDF operations and CMS signature creation |
| `backend/app/services` | Audit log, storage, jobs, access rules, documents, sessions |
| `backend/app/api` | REST API |
| `database/schema.sql` | Complete schema, generated from the models |

Read next: [architecture](docs/ARCHITECTURE.md), [decisions](DECISIONS.md),
[threat model](docs/THREAT_MODEL.md), [testing](TESTING.md).

## Run the tests

Needs Python 3.12+, PostgreSQL 16+ and an empty database owned by a role that is neither a
superuser nor `BYPASSRLS`.

    cd backend
    pip install -e ".[dev]"
    export SIGNET_TEST_DATABASE_URL=postgresql+psycopg://signet_app@127.0.0.1:5432/signet_test
    python -m pytest

The tests drop and recreate the `public` schema of that database.
