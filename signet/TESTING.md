# Testing

## Last results

| What | Where | When (UTC) | Result |
|---|---|---|---|
| Backend tests | GitHub Actions, Linux, PostgreSQL 16 | 2027-01-01 | CINUM passed, none skipped |
| Backend tests | macOS | 2027-01-01 | LOCNUM passed, 1 skipped (needs Linux) |
| Linter; migrations, models and `schema.sql` agree | GitHub Actions | 2027-01-01 | Passed |
| Frontend types, 63 tests, build | GitHub Actions and macOS | 2027-01-01 | Passed |
| Known vulnerabilities, Python and npm | GitHub Actions | 2027-01-01 | None, except one documented exception |
| Image build, start in production mode, metrics with two web processes, restore drill, backup container writes a backup | GitHub Actions | 2027-01-01 | Passed |
| Scan of the finished image (Trivy), SBOM of the image | GitHub Actions | 2027-01-01 | Passed: no high or critical vulnerability that has a fix. Those without a fix are not reported by this check |
| Start as on Render, with the values of `render.yaml` (`scripts/test_render.sh`) | GitHub Actions | 2027-01-01 | Passed |
| Browser tests, 9 stories in Chromium, 8 in Firefox and WebKit | GitHub Actions; Chromium and WebKit also on macOS | 2027-01-01 | Passed |
| Real services, 6 tests; signatures checked by Poppler, 5 tests | GitHub Actions | 2027-01-01 | Passed |
| Kubernetes manifest on a kind cluster | GitHub Actions | 2027-01-01 | Passed |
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

## Real services and a real cluster

`scripts/test_services.sh start <folder>` starts SeaweedFS (S3), the Azure storage emulator, Mailpit, ClamAV and Keycloak in
containers. `backend/tests/real_services.py` then completes and reads back documents in both stores, sends mail with STARTTLS and
a password, has the scanner's test file refused, signs in with OpenID Connect including groups, and gets a timestamp from
DigiCert. The Azure emulator has no Entra ID, so the identity part is not tested.

`backend/tests/acrobat_kit.py` makes the files for the [Acrobat test](docs/ACROBAT_COMPATIBILITY.md). In CI, Poppler's `pdfsig` has to
accept all their signatures and to refuse the changed file.

`scripts/test_kubernetes.sh` applies the shipped manifest to a fresh cluster with PostgreSQL and S3 storage, checks that an
unlisted outgoing port is blocked, and runs `backend/tests/smoke.py`: first password, two-step sign-in, upload, signature,
sealing by a worker, download. You can run that script against any new, empty installation.

## Browser tests

`frontend/e2e` starts the real server, two web processes, a worker and an empty database, and plays: first password,
setting up and using two-step sign-in, preparing and sending a document, signing it as an outsider on a phone-sized
screen with an emailed code, downloading and verifying it, the warning about unusual documents, asking for paper, withdrawing
consent, the installation check, and a passkey (Chromium only). Every page of the main menu and the administration, and each step above,
is checked in light and dark, most of them also at phone width, against the automated WCAG 2.2 A and AA rules and good practices of axe-core.
Errors in scripts and blocked content fail the test. These rules find only a part of all accessibility problems.

## Load

`backend/tests/load.py`, 2027-01-01, Apple M1 Pro with 10 cores. Server, database and the simulated people share that
computer. 4 web processes, 1 worker with 4 threads, 100,000 documents, 500 people, 3-page PDFs, seal without a
timestamp service. The simulated people never pause, so each one stands for many real ones.

| Case | Before the fixes, median | After, median | After, 95 % within |
|---|---|---|---|
| Document list, 8 people at a time | 154 ms | 21 ms | 31 ms |
| Search, 8 | 359 ms | 21 ms | 31 ms |
| Home page, 8 | 117 ms | 29 ms | 41 ms |
| Document list, 32 | 645 ms | 79 ms | 158 ms |
| Search, 32 | 1173 ms | 80 ms | 166 ms |
| All reading, 32 | 69 requests/s | 334 requests/s | |
| Upload to sealed document, 1 | 3.3 s | 3.4 s | 3.9 s |
| Upload to sealed document, 8 | 11.4 s | 5.5 s | 7.6 s |
| Document list for somebody who sees all documents, 4 | not measured | 88 ms | 116 ms |
| Search for the same person, 4 | not measured | 252 ms | 290 ms |

No request failed in either measurement. The people in the first measurement had a role that sees all documents, and
those in the last one the normal role. So part of the gain in reading comes from that; with the new rules but before the
planning change, normal people had 18 ms for the list and 293 ms for a search. Signing samples are small (3 to 16
documents). Repeated with two instead of four PDF processes per process: 321 requests/s for 32 people, 5.1 s for 8 uploads.

## Checked by hand in a browser

Sign-in and password link, upload, editor, sending, workflows, recall, signing on a phone-sized screen as an
outsider, templates including editing and approval, recurring documents, webhooks, API credentials, branding, dark
mode, the view of a workflow administrator, phone width of the main pages.

## Not tested

- Adobe Acrobat beyond one check by hand of the sample files ([matrix](docs/ACROBAT_COMPATIBILITY.md))
- Real Entra ID, SharePoint, Outlook, Teams, Sentinel, AWS, Azure, Key Vault, OCSP and CRL services
- Passkeys with a real device; only a simulated one in Chromium, and a software one in the backend tests
- Smart cards and HSM (not available)
- Large files under load, load on servers, failover
- Screen readers, and the Safari program itself
- Provisioning from a real Entra ID or Okta; a real Prometheus
- Render, AWS and Azure deployments; Kubernetes with an ingress controller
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

Browser tests need an empty database and a browser that Playwright downloads once:

    createdb -O signet_app signet_e2e
    npx playwright install chromium     # or firefox, webkit
    export SIGNET_E2E_DATABASE_URL=postgresql+psycopg://signet_app@127.0.0.1:5432/signet_e2e
    npx playwright test        # SIGNET_E2E_BROWSER=firefox or webkit; PYTHON=… if the backend's Python is not "python"

The load test writes 100,000 documents into a database. Its first lines explain how to run it. Never point it at an
installation that people use.
