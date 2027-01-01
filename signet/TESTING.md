# Testing

## Last results

| What | Where | When (UTC) | Result |
|---|---|---|---|
| Backend tests | GitHub Actions, Linux, PostgreSQL 16 | 2027-01-01 | 185 passed, none skipped |
| Backend tests | macOS | 2027-01-01 | 184 passed, 1 skipped (needs Linux) |
| Linter; migrations, models and `schema.sql` agree | GitHub Actions | 2027-01-01 | Passed |
| Frontend types, 63 tests, build | GitHub Actions and macOS | 2027-01-01 | Passed |
| Known vulnerabilities, Python and npm | GitHub Actions | 2027-01-01 | None, except one documented exception |
| Image build, start in production mode, restore drill, backup container writes a backup | GitHub Actions | 2027-01-01 | Passed |
| Scan of the finished image (Trivy), SBOM of the image | GitHub Actions | 2027-01-01 | Passed: no high or critical vulnerability that has a fix. Those without a fix are not reported by this check |
| Restore drill | macOS | 2027-01-01 | Passed, 51 tables |
| API examples in `examples/` | Against a running Signet | 2027-01-01 | Passed |

## Scenarios of the brief

| Scenario | Test |
|---|---|
| Several recipients, sequential and parallel | `test_full_journey_*`, `test_parallel_*`, `test_any_and_quorum` |
| Rejection, return for changes | `test_rejected_path_*`, `test_return_to_previous_*` |
| Expired links, interrupted sessions | `test_external_link_protection`, `test_recall_ends_*` |
| Unauthorized access and transitions, tenants | `test_other_organization_*`, `test_row_level_security_*`, `test_only_the_assigned_*` |
| Signing at the same time | `test_simultaneous_submissions_sign_once` |
| Invalid or unsuitable certificates | `test_unsuitable_certificates_*`, `test_an_unknown_issuer_*` |
| Revoked certificates | Only against a simulated service |
| PDFs that arrive signed; changed documents | `test_already_signed_*`, `test_every_signature_*` |
| Turned pages, page sizes | `test_values_appear_where_*` |
| Failed notifications and jobs, restarts | `test_jobs_retry_*`, `test_a_job_whose_worker_died_*`, `test_finalize_survives_a_crash` |
| Independent check of signatures | `test_openssl_verifies_*` |

## Checked by hand in a browser

Sign-in and password link, upload, editor, sending, workflows, recall, signing on a phone-sized screen as an
outsider, templates including editing and approval, recurring documents, webhooks, API credentials, branding, dark
mode, the view of a workflow administrator, phone width of the main pages.

## Not tested

- **Adobe Acrobat and Reader** ([matrix](docs/ACROBAT_COMPATIBILITY.md), pending)
- Real Entra ID, SharePoint, Outlook, Teams, Sentinel, SMTP, S3, Azure, Key Vault, ClamAV, timestamp, OCSP and CRL
  services
- Smart cards and HSM (not available)
- Load, large files, failover
- Screen readers, accessibility tools, Firefox and Safari
- Kubernetes, Render, AWS and Azure deployments
- Choosing a certificate file in the browser dialog

## Run the tests

PostgreSQL 16 with empty databases, owned by a role that is neither a superuser nor `BYPASSRLS`. The tests delete
everything in them.

    createuser signet_app; createdb -O signet_app signet_test
    for i in 0 1 2 3; do createdb -O signet_app signet_test_gw$i; done
    cd backend
    . tests/env.sh
    export PYTHONPATH=. SIGNET_TEST_DATABASE_URL=postgresql+psycopg://signet_app@127.0.0.1:5432/signet_test
    python -m pytest -n 4 --dist worksteal
    cd ../frontend && npx tsc --noEmit && npx vitest run && npm run build
