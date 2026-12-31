# Threat model

| Threat | Control | Evidence |
|---|---|---|
| Malicious PDF exploits a parser | Child process with empty environment, CPU, time and (Linux) memory limits; no keys | Design. No container or syscall isolation yet |
| Script, launch action or embedded file in a PDF | Detected and refused, or removed on request and re-checked | `test_active_content_*` |
| Reading another tenant's or colleague's document | `access.document`, `access.visible`, row-level security | `test_other_organization_*`, `test_row_level_security_*` |
| Administrator reads documents | Metadata only unless granted | `test_administrators_see_status_*` |
| Administrator raises own access | Own access is locked; grants limited to what the granter holds | `test_nobody_can_raise_*` |
| Stolen refresh token | Rotation with replay detection | `test_replaying_*` |
| Password guessing | Argon2id, lockout, per-address limit | `test_accounts_lock_*` |
| Audit log edited | Triggers, plus a keyed hash chain that exposes edits made around them | `test_audit_chain_*` |
| Signed PDF changed | PAdES signatures and a final lock | `test_every_signature_*` |
| Server-side request forgery | HTTPS only, public addresses only, address pinned, no redirects | `test_outbound_*` |
| Storage provider reads or swaps files | AES-256-GCM per object, hash checked on load | `test_altered_or_swapped_*` |

## Residual risks

- Someone holding both the database and `SIGNET_AUDIT_KEY` can rebuild the audit chain. Exporting to
  separate immutable storage is planned.
- Row-level security guards against coding mistakes, not against SQL injection, because the
  application sets its own context.
- Local accounts have no second factor. Use single sign-on with MFA; keep local sign-in for
  emergencies.
- The OIDC code has not been run against a real identity provider.
