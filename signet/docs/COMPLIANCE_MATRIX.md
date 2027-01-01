# Control responsibilities

Signet can support these frameworks. **It is not certified or authorized for any of them, and this table is not a
legal opinion or an assessment.** Let your own specialists check it.

**S** Signet implements it. **H** hosting environment. **O** your organization. Several letters: shared.

## By topic

| Topic | NIST SP 800-171 r2 | ISO 27001:2022 Annex A | SOC 2 | Who | What Signet does | What is left |
|---|---|---|---|---|---|---|
| Limit access, least privilege | 3.1.1, 3.1.2, 3.1.5 | 5.15, 5.18, 8.3 | CC6.1, CC6.3 | S O | Roles, rights, classifications, checks on each request | Assign and review them |
| Separation of duties | 3.1.4 | 5.3 | CC6.3 | S O | Separate administrator roles, no contents, second person for templates | Appoint different people |
| Failed sign-ins, session end | 3.1.8, 3.1.10, 3.1.11 | 8.5 | CC6.1 | S O | Lockout, idle and absolute limits | Screen lock on devices |
| Identification, MFA | 3.5.1, 3.5.2, 3.5.3 | 5.16, 5.17, 8.5 | CC6.1 | S O | Single sign-on, can demand MFA; two-step sign-in for local accounts, can be required | MFA in the identity provider, switch on the requirement |
| Audit records | 3.3.1, 3.3.2 | 8.15 | CC7.2 | S O | Events with person, time, object, state | Retention, review |
| Protect audit records | 3.3.8 | 8.15, 5.33 | CC7.2 | S O | Triggers, hash chain, export | Independent storage |
| Time source | 3.3.7 | 8.17 | | H | Uses the server's clock | NTP |
| Configuration, changes | 3.4.1, 3.4.3 | 8.9, 8.32 | CC8.1 | S H O | Pinned packages and images, migrations, CI | Approval and baseline of the installation |
| Incident investigation | 3.6.1, 3.6.2 | 5.24, 5.28 | CC7.3 | S O | Correlation ids, search, export | Process, reporting |
| Media disposal | 3.8.3 | 8.10 | CC6.5 | S H O | Destroys the key of disposed documents | Disks, old backups |
| Protect backups | 3.8.9 | 8.13 | A1.2 | S H O | Encrypted backup, restore drill | Second place, key, drills |
| Vulnerabilities | 3.11.2, 3.14.1 | 8.8 | CC7.1 | S H O | Scans in CI, SBOM | Update, scan the running image |
| Boundary protection | 3.13.1, 3.13.6 | 8.20, 8.22 | CC6.6 | S H | Outgoing allowlist, no private targets | Firewall, network policies |
| Encryption in transit | 3.13.8 | 8.24 | CC6.7 | S H | HTTPS required, secure cookies | TLS at the proxy, database TLS |
| Encryption at rest | 3.13.16 | 8.24 | CC6.1 | S H | Encrypts document contents and secrets | Encrypt the database disk |
| FIPS-validated cryptography | 3.13.11 | | | H O | **Not met as delivered**, see [SECURITY](SECURITY.md#fips-readiness) | Validated modules and assessment |
| Malicious code | 3.14.2 | 8.7 | CC6.8 | S H | ClamAV connection, active content check, confined parsing | Run and update the scanner |
| Classification, labels | 3.1.22, 3.8.4 | 5.12, 5.13 | C1.1 | S O | Classifications with rules | Labels inside documents, training |
| Secure development | | 8.25, 8.28 | CC8.1 | S | Tests, reviews, decisions, threat model | |

CMMC Level 2 uses the requirements of NIST SP 800-171.

## By regulation

| Regulation | Signet | You |
|---|---|---|
| **ESIGN, UETA** | Consent before signing with the exact wording kept, withdrawal, requests for paper, warnings or blocks for excluded kinds of documents, recorded intent, link between signature and document, copies for everyone, records that can be reproduced | Approve the wording, send the paper copies, decide which documents are excluded |
| **GDPR** | Access limits, retention, disposal, privacy notice, full, shortened or no addresses, export about a person, no transfers of its own | Legal basis, processor contracts, place of hosting, answering requests by individuals. Evidence and history keep names and cannot be erased for one person |
| **DFARS 252.204-7012** | Logs for investigations. CUI is off by default | FedRAMP Moderate or equivalent hosting, 72-hour reporting, preserved images |
| **Records retention** | Periods, legal holds, disposal by authorized people, evidence | The schedule |

## Settings that an assessment will ask about

MFA demanded; local sign-in off; `SIGNET_RECORD_IP`; revocation mode `hard`; export to a SIEM; outside signing per
classification; last access review; last restore drill; date of the last Acrobat check.
