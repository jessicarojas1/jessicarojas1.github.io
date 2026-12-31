# Architecture

Describes the code that exists. Planned parts are marked *planned*.

    browser (planned) ──HTTPS──> API (FastAPI) ──> PostgreSQL (data, audit, jobs)
                                   │  │
                                   │  └──> object storage (ciphertext only)
                                   └──> PDF sandbox (child process: no env, no keys, limits)
    worker (job engine exists; its handlers are planned)

## Signing pipeline

1. `inspect` checks an upload: structure, encryption, active content, existing signatures.
2. `prepare` adds one read-only form field per Signet field, while the file is unsigned.
3. `fill` appends values as an incremental update. Earlier bytes never change.
4. `prepare_signature` writes a placeholder and returns the SHA-256 digest of the byte range.
5. `cms.py` signs that digest, or has the signer's own key sign it, and `embed` writes the CMS
   object into the placeholder. A returned signature is verified against the certificate first.
6. The final seal locks the document.

Coordinates are fractions of the page as displayed, after CropBox and `/Rotate`, so they do not
depend on zoom or screen size (`geometry.py`).

## Requests

Access tokens live 10 minutes and are checked against the session row on every request, so
revocation is immediate. Refresh tokens are in a `SameSite=Strict`, `HttpOnly` cookie, rotate on
use, and a replay ends the session. Errors always look like
`{"error": {"code", "message", "details", "correlation_id"}}`.

## Access

Effective permissions = role defaults + group roles + explicit grants - explicit denials. Access to
a document is `none`, `metadata`, `view` or `manage`, decided by ownership, sharing, participation,
department and classification (`services/access.py`).

## Data

Tenant tables carry `org_id` and a row-level security policy. Triggers make audit events, signature
evidence and document versions immutable, and freeze completed documents. Audit events form an
HMAC chain per organization; `python -m app.cli verify-audit` checks it.

## Known limits

- Full-text search scans one organization's rows, because row-level security prevents index use.
- Uploads are held in memory while they are processed (default limit 100 MB).
- The embedded font has no Chinese, Japanese or Korean glyphs. Such text is refused, not garbled.
- On macOS the sandbox has no memory limit. On Linux it does.
