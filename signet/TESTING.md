# Testing

Last run 2026-12-31 on macOS (arm64), Python 3.12.16, PostgreSQL 16.15: **90 passed**.

| Area | State |
|---|---|
| Tenant isolation, roles, sessions, audit chain, storage, jobs | Tested, passing |
| Uploads, hostile and encrypted PDFs, page operations, fields | Tested, passing |
| Several certificate signers, tampering, rotated pages, page sizes | Tested, passing |
| Signatures verified by OpenSSL without our code | Tested, passing |
| Migration matches models; `schema.sql` can be run twice | Checked by hand, passing |
| **Adobe Acrobat and Reader** | **Pending. Not available here** |
| Smart cards, HSM, Key Vault, trusted timestamps, OCSP/CRL | Not implemented or not tested |
| S3, Azure Blob, ClamAV, OIDC, SMTP against real services | Code exists for all but SMTP; not tested |
| Large files, load, accessibility, backup and restore | Not tested |

## Manual Acrobat check (pending)

1. Open a PDF signed by two people and sealed. The signature panel should list three signatures.
2. Without trust set up, Acrobat should say the identity is unknown, not that the file changed.
3. Import the test root under Trusted Certificates and reopen. All three should be valid.
4. Compare the page appearance with the original, including rotated pages.
