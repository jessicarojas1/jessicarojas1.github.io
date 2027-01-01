# Threat model

Assets: document contents, signatures and their evidence, the audit log, accounts, keys.
Boundaries: internet to proxy, browser to API, API to PDF process, organization to organization,
Signet to outside services, operator to storage provider.

| Threat | Control | Evidence |
|---|---|---|
| A PDF exploits a parser | Separate process without environment or keys; limits for CPU, time, file size and (Linux) memory; on Linux, Landlock hides other files; the parent's memory cannot be read | `test_the_pdf_process_cannot_reach_other_files` (Linux only) |
| Script, launch action or embedded file in a PDF | Found and refused, or removed on request and checked again | `test_active_content_*`, `test_files_attached_anywhere_*` |
| A document that exhausts memory or CPU | Limits above, `SIGNET_PDF_PARALLEL`, body size limits before parsing | `test_large_bodies_need_a_caller`, `test_bodies_need_a_length` |
| Rules, formulas or patterns that never end | Limits for numbers, RE2 for patterns | `test_formulas_cannot_overflow`, `test_patterns_need_linear_time` |
| Reading another tenant's or colleague's document | `access.document`, `access.visible`, row-level security | `test_other_organization_*`, `test_row_level_security_*` |
| An administrator reads documents | Status only, unless granted | `test_administrators_see_status_*`, `test_administrators_cannot_open_*` |
| An administrator raises their own access or takes over an account | Own access is locked; grants, passwords and addresses are limited to what the administrator holds | `test_nobody_can_raise_*`, `test_user_managers_cannot_*` |
| A sender avoids the demanded approver | The workflow appoints, every round | `test_a_sender_cannot_*`, `test_a_workflow_cannot_leave_*` |
| Somebody signs for somebody else | Own task only, own saved signature only, certificate address check, delegation under one's own name | `test_only_the_assigned_*`, `test_a_certificate_has_to_*`, `test_delegation_*` |
| A forwarded signing link | One-time code or access code according to classification; links expire and end on recall | `test_external_link_protection`, `test_recall_ends_*` |
| Stolen refresh token | Rotation; a replay ends the session and is recorded | `test_replaying_*`, `test_a_stolen_*` |
| Password guessing | Argon2id, lockout, limit per address | `test_accounts_lock_*` |
| Stolen password of a local account | Two-step sign-in; single-use codes that count towards the lockout | `test_password_alone_*`, `test_a_code_works_*`, `test_wrong_codes_*` |
| Copied sign-in page, replayed or copied passkey | Bound to the address, single-use challenge, counter, the device checks the person | `test_wrong_answers_are_refused_*`, `test_an_answer_works_once` |
| Stolen session turns the second factor off | The password is needed again | `test_changing_the_second_*` |
| Stolen provisioning credential | No roles, no super administrators, no change of administrators' addresses, own organization only | `test_provisioning_cannot_*` |
| Revoked API credential whose schedules go on | Revoking stops them | `test_revoking_a_credential_*` |
| Metrics used to spy or to exhaust memory | Token; route patterns and known methods only | `test_metrics_need_*` |
| Cross-site scripting | React escaping, strict content security policy without inline code, access token in memory | `test_security_headers_*` |
| Cross-site request forgery | Bearer token for everything except refresh, whose cookie is `SameSite=Strict` | Design |
| Audit log edited or cut off | Triggers, a keyed hash chain and a keyed head; export to a SIEM | `test_audit_chain_*`, `test_cutting_the_end_*` |
| Signed PDF changed | PAdES signatures and a final lock | `test_every_signature_*`, `test_openssl_verifies_*` |
| Requests to internal services | HTTPS only, public addresses only, address pinned, no redirects | `test_outbound_*`, `test_revocation_servers_*` |
| Integration secret sent elsewhere | Secret has to be entered again when the destination changes | `test_integration_secrets_*` |
| Storage provider reads or swaps files | AES-256-GCM per object, hash checked on load | `test_altered_or_swapped_*` |
| Formula injection through exports | Cells that start like a formula are escaped | `test_every_report_*` |

## Residual risks

- An attacker who exploits a parser **and** the kernel reaches the web process and its keys. For high
  demands, run the pods with gVisor or Kata Containers.
- Confinement with Landlock needs Linux 5.13 or later. Without it Signet logs a warning and goes on.
- Somebody holding both the database and `SIGNET_AUDIT_KEY` can rebuild the audit chain. Only the copy in
  a SIEM reveals that.
- Row-level security guards against coding mistakes, not against SQL injection, because the application
  sets its own context. Queries are parameterized throughout.
- Codes from an authenticator app can be phished, also from people who have a passkey, because the code remains as the way back in. Use single sign-on with a phishing-resistant method, and turn off
  `SIGNET_LOCAL_LOGIN`.
- A provisioning credential can put people into groups it manages, and so give them the roles of those groups. It can
  also disable people.
- Whoever may view a document can copy what is on the screen. Blocking downloads is a hint, not a wall.
- The electronic signature of an outsider proves control of an email address or a code, not identity.
