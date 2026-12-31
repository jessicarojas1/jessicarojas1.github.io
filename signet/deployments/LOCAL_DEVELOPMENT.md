# Local development

## 1. Architecture

One web process (FastAPI, which also serves the built interface), one worker process, PostgreSQL
and a folder for encrypted documents. Emails are written to a folder instead of being sent.

## 2. Topology

    browser ──http──> uvicorn :8000 ──> PostgreSQL 16
                         │               ▲
                         ├──> backend/var/objects (ciphertext)
    worker ──────────────┴───────────────┘   emails: backend/var/mail

## 3. Prerequisites

Python 3.12, Node 24, PostgreSQL 16. The database account must not be a superuser and must not have
`BYPASSRLS`, because both skip row-level security. The files must be on UTF-8.

    createuser signet_app
    createdb --owner signet_app signet
    createdb --owner signet_app signet_test

## 4. Identity and credentials

`scripts/dev.sh` generates the keys and the first password once into `backend/var/dev.env`. Git
ignores that file. Do not reuse these keys anywhere. No cloud identity is needed.

## 5. Environment variables

| Variable | Example | Purpose |
|---|---|---|
| `SIGNET_DATABASE_URL` | `postgresql://signet_app@127.0.0.1/signet` | Database for the application |
| `PORT` | `8000` | Web port. Set it before the first run: it becomes part of `SIGNET_BASE_URL` |
| `PYTHON` | `.venv/bin/python` | Interpreter that `dev.sh` uses |
| `SIGNET_TEST_DATABASE_URL` | `postgresql://signet_app@127.0.0.1/signet_test` | Database that the tests **erase** |

## 6. Configuration references

| Variable | Example | Purpose |
|---|---|---|
| `SIGNET_ENVIRONMENT` | `development` | Allows http and the mail folder |
| `SIGNET_MAIL_DIR` | `var/mail` | Emails, including signing links and codes, as files |
| `SIGNET_STATIC_DIR` | `../frontend/dist` | Built interface |
| `SIGNET_SEAL_P12_PATH` | `/path/seal.p12` | Optional test seal |

All variables: [docs/DEPLOYMENT.md](../docs/DEPLOYMENT.md#configuration-and-secrets).

Start it:

    cd signet/backend && python3.12 -m venv ../.venv && ../.venv/bin/pip install --require-hashes -r requirements-dev.lock
    cd ../frontend && npm ci && npm run build && cd ..
    export PYTHON=$PWD/.venv/bin/python SIGNET_DATABASE_URL=postgresql://signet_app@127.0.0.1/signet
    scripts/dev.sh setup
    scripts/dev.sh run

## 7. Verification

- `curl localhost:8000/health/ready` answers `{"status":"ok"}`.
- Sign in as `admin@example.com` with `SIGNET_BOOTSTRAP_PASSWORD` from `backend/var/dev.env`.
- Upload a PDF. It appears under My documents, and `backend/var/objects` gets a new file.
- Send it to an outside address. The signing link appears in `backend/var/mail`.

## 8. Day-2 operations

- Tests: see [TESTING.md](../TESTING.md).
- After a model change: add an Alembic migration, then
  `python scripts/gen_schema.py > ../database/schema.sql` and `python scripts/gen_docs.py`.
- After a dependency change: `uv pip compile --universal --generate-hashes`, for both lock files.
- `npm run dev` serves the interface with live reload on its own port.

## 9. Troubleshooting

| Symptom | Cause |
|---|---|
| `row-level security` errors, or tests that see other tenants | The account is a superuser |
| Blank page after a rebuild | An old tab asks for files that no longer exist. Reload it |
| Unusual characters fail in tests | Set `LC_ALL=en_US.UTF-8` (macOS) or `C.UTF-8` (Linux) |
| A hostile PDF uses much memory on macOS | The sandbox memory limit works on Linux only |
