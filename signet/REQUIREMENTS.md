# Requirements

From the development brief. **Done**: works from end to end and has automated tests or was checked in the browser.
**Untested outside**: written, tested only against a simulation. **Partly**, **Missing**: see the note.

| § | Requirement | State | Note |
|---|---|---|---|
| 3 | PDF handling: upload, view, search, merge, split, reorder, rotate, versions, hashes | Done | Passwords of protected files are used once and not stored |
| 3 | Existing form fields, flattening | Partly | Fields are detected and imported. Flattening is not offered, because it would break signatures |
| 3 | Large files | Partly | Loaded in ranges by the browser, but the server holds a file in memory. Up to 100 MB by default, large files not load-tested |
| 4 | Field editor | Done | 31 kinds |
| 5 | Electronic signatures and evidence | Done | Typed, drawn, uploaded, saved |
| 6 | Certificate signatures, incremental, several signers | Done | From a certificate file in the browser |
| 6 | Timestamps | Done | Tested with a public service (DigiCert) |
| 6 | OCSP, CRL, long-term data | Untested outside | No B-LTA |
| 6 | Azure Key Vault seal | Untested outside | RSA keys |
| 6 | Smart cards, CAC/PIV, Windows store, HSM (PKCS#11), remote signing | Missing | The interface for a local program exists |
| 7 | Adobe Acrobat | Partly | Sample files looked right in a check by hand. Versions and some cases open, [matrix](docs/ACROBAT_COMPATIBILITY.md) |
| 8 | Workflow engine, participant roles, actions | Done | |
| 9 | Visual builder, conditions, simulation, versions | Done | No steps for upload, preparation and document generation; they happen before |
| 10, 11 | Dates, business days, reminders, escalation | Done | |
| 12 | Templates, 14 samples, versions, approval | Done | Example texts, no legal advice |
| 13 | Bulk sending, CSV, recurring | Done | |
| 14 | Internal and external signing | Done | No connection to identity verification services |
| 15 | OpenID Connect, roles, groups, attributes, sessions, service accounts | Done | Tested with Keycloak. Not with Entra ID |
| 15 | Second factor for local accounts | Done | Authenticator app and recovery codes. Required on new installations. Passkeys as an addition |
| 15 | Account life cycle from the directory (SCIM 2.0) | Untested outside | People and groups. Tested against the protocol, not a real provider |
| 15 | SAML 2.0 | Missing | [Decision 26](DECISIONS.md) |
| 16 | Life cycle, retention, holds, disposal, transfer | Done | |
| 17 | Dashboard, search, saved views, favourites | Done | |
| 18 | Administration | Done | Storage, email and seal are set by the operator, not in the browser. No feature flags beyond the signing rules and integrations |
| 19 | Audit log, certificate of completion | Done | |
| 20 | Verification | Done | |
| 21 | Security architecture | Done | [Threat model](docs/THREAT_MODEL.md) with residual risks |
| 22 | Classification, governance, consent and disclosure texts | Done | [Responsibilities](docs/COMPLIANCE_MATRIX.md) |
| 23 | S3, Azure Blob Storage, SMTP | Done | Tested with SeaweedFS, the Azure emulator and Mailpit. Cloud identities not tested |
| 23 | SharePoint, Outlook, Teams, Sentinel, SIEM | Untested outside | |
| 24 | Reports, CSV, Excel, PDF, schedules | Done | Fixed set of 14 reports with filters, no free report designer |
| 25 | Notifications, email texts | Done | |
| 26 | Interface, light and dark, phone | Done | Automated WCAG 2.2 A and AA rules pass on the tested pages, light and dark, desktop and phone. No test with screen readers |
| 27, 28 | Architecture, database | Done | Deviations in [DECISIONS](DECISIONS.md) |
| 29 | API, webhooks, idempotency | Done | |
| 30 | Backup, restore, monitoring | Partly | Drill passes. Health pages and Prometheus metrics. Failover not tested |
| 31 | Tests | Partly | Backend, frontend, browser, accessibility rules and load. Also against real storage, mail, sign-in and scanner programs and on a Kubernetes cluster. Acrobat once by hand. Not with Microsoft 365, [TESTING](TESTING.md) |
| 32 | Documentation | Done | |
