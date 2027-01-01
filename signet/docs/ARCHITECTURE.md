# Architecture

## The platform

Signet is one Python application (FastAPI) and one React application, built into one container image.
The image runs as `web`, `worker`, `migrate` or `all`. PostgreSQL holds all data and the job queue.
Document contents are encrypted objects on a disk, in S3 or in Azure Blob Storage.

    browser ──HTTPS──> proxy ──> web (FastAPI, serves the React files)
                                  │ ├──> PostgreSQL: data, audit log, jobs
                                  │ ├──> object storage: ciphertext only
                                  │ └──> PDF process: no keys, no environment, limits
                                  │
                       worker ────┴──> the same three, and SMTP, webhooks, Microsoft 365, TSA

## Design principles

1. Whatever a user can do, the server checks. The interface only hides what would be refused.
2. A change, its audit event and its follow-up jobs commit together or not at all.
3. Once a document is signed, bytes are only added, never changed.
4. Uploaded PDFs are hostile. They are parsed in a separate process that gets no secret.
5. Functions that are not configured are off and say so. Nothing is simulated.

## Components

| Component | Responsibility |
|---|---|
| `api/` | Requests, validation, permissions, answers |
| `services/access.py` | Who may see a document: `visible` for lists, `document` for one |
| `services/documents.py`, `signing.py` | Versions, fields, sending, signing, completion |
| `workflow/` | `graph.py` format and checks, `expressions.py` rules, `engine.py` execution, `calendar.py` business days, `lifecycle.py` document states |
| `services/jobs.py`, `scheduler.py` | Durable jobs, deadlines, recurring work, clean-up |
| `pdf/sandbox.py`, `worker.py`, `ops.py` | Confined PDF process and everything that parses a PDF |
| `pdf/cms.py` | Creates signatures from a digest. Never opens a document |
| `services/trust.py` | Organization seal, timestamps, certificate and revocation checks |
| `services/storage.py` | Encrypted objects in the local, S3 or Azure store |
| `services/audit.py` | Hash-chained audit log |
| `core/outbound.py` | The only way out for HTTP |

## Structure of the repository

Signet is in `signet/` of a repository with several independent projects. It shares no code with them.
Its CI file is `.github/workflows/signet-ci.yml`. The internal layout is in the
[README](../README.md#repository-layout).

## Configuration

Settings that belong to an installation are environment variables with the prefix `SIGNET_`, or files in
`/run/secrets`. They are checked at the start, and production refuses weak or missing secrets. Settings
that belong to an organization (branding, signing rules, reminders, integrations) are in the database
and are changed in Administration. All variables: [DEPLOYMENT](DEPLOYMENT.md#configuration-and-secrets).

## Requests and errors

Every answer has an `X-Correlation-ID`, which is also in the logs and the audit log. Errors always look
like this, and never contain internal details:

    {"error": {"code": "document_changed", "message": "…", "details": null, "correlation_id": "…"}}

## Signing

1. `inspect` checks an upload: structure, encryption, active content, existing signatures.
2. `prepare` adds one read-only form field per Signet field, while the file is unsigned.
3. `fill` appends values as an incremental update. Earlier bytes never change.
4. `prepare_signature` writes a placeholder and returns the SHA-256 digest of the byte range.
5. `cms.py` signs that digest, or has the signer's own key sign it, and `embed` writes the CMS object
   into the placeholder. A returned signature is first verified against the certificate.
6. At the end the organization's seal, if one is set up, locks the document.

Coordinates are fractions of the page as displayed, after CropBox and `/Rotate`, so they do not depend on
zoom or screen size (`geometry.py`).

## Workflow execution

Sending creates a workflow instance that is tied to one published version, so later changes do not touch
it. The engine advances under a row lock on the document. A person's answer, the next tasks and the
messages about them commit together. Waiting, deadlines and reminders are jobs with a start time; each
has a key that prevents a second copy. After an interruption the worker continues: a job whose worker
died is run again after ten minutes. Failed jobs are retried with growing pauses and then shown in
Administration, Health and jobs.

## Document states

`workflow/lifecycle.py` is the only code that changes a document's state.

| From | Possible next states |
|---|---|
| draft, preparing, ready to send, changes requested, returned, recalled | draft, preparing, ready to send, sent, cancelled |
| sent, viewed, pending review, pending approval, pending signature, partially approved, partially signed | each other (never back to sent), completed, changes requested, returned, rejected, expired, declined, recalled, cancelled, voided |
| completed | archived, voided, disposed |
| archived | completed (restore), disposed |
| rejected, expired, declined, cancelled, voided | archived, disposed |

*Overdue* is not a state. It is calculated from the due date, so a document can be overdue and pending.

## Security model

[SECURITY](SECURITY.md) and [THREAT_MODEL](THREAT_MODEL.md).

## Observability

- Logs are JSON lines on standard output, with a correlation id, without contents or tokens.
- `/health` answers while the process lives. `/health/ready` also needs the database and its schema.
- Administration, Health and jobs shows the queue, its delay, failed jobs and what is configured.
- `/metrics` for Prometheus, with a token, [DEPLOYMENT](DEPLOYMENT.md#metrics).

## Deployment topology

Web and worker hold no state and can run several times, if the objects are in S3 or Azure, or on a disk
that all of them share. Guides: [deployments/](../deployments).

## Known limits

- For people who see all documents, lists and searches read all rows of their organization. Others use indexes.
- All changes in one organization pass through its audit chain one after the other, for a moment each.
- Uploads are held in memory while they are processed (default limit 100 MB).
- The embedded font has no Chinese, Japanese or Korean glyphs. Such text is refused, not garbled.
- The memory limit and file confinement of the PDF process work on Linux only.
