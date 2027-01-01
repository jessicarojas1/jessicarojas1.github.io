# Security guide

## Identity and authentication

- **Single sign-on** with OpenID Connect: authorization code with PKCE, state and nonce. The issuer is
  configurable, so sovereign clouds work. `SIGNET_OIDC_REQUIRED_AMR=mfa` refuses sign-ins that the provider
  did not mark with a second factor.
- **Local accounts** use Argon2id, at least 14 characters, and lock for 15 minutes after 5 failures. They
  have no second factor. Keep one for emergencies, with its password in a safe, and review its use in the
  audit log. `SIGNET_LOCAL_LOGIN=false` turns local sign-in off.
- **Sessions**: access tokens last 10 minutes and are checked against the session on every request, so
  signing out and disabling an account take effect at once. Sessions end after 60 idle minutes or 12 hours.
- **Outside signers** have no account. They use an expiring link plus, depending on the classification, a
  one-time code by email or an access code from the sender.
- **Programs** use API credentials with scopes. Only a hash is stored.
- SAML is not implemented.

## Authorization

Deny by default. Permissions = role defaults + group roles + explicit grants - explicit denials, and a
denial always wins. Access to a document is none, status, view or manage, and follows from ownership,
sharing, participation, department and classification. Administrators see status, not contents. Nobody
can change their own access or grant what they do not hold. Every query is filtered, and row-level
security in PostgreSQL is a second barrier between organizations.

## Data protection

- In transit: TLS at the proxy, HTTPS only for outgoing requests. Production refuses an `http://` address.
- At rest: every document is encrypted with its own AES-256-GCM key, which is wrapped with
  `SIGNET_MASTER_KEY`. Integration secrets are encrypted the same way. Names, titles, field values and
  search text are in the database in clear, so encrypt its disk.
- Private keys: a signer's key stays in the browser. The seal's key is a file on the server or stays in
  Azure Key Vault.
- Logs contain no contents, tokens, passwords or database values.
- Signet contacts nobody that is not configured. There is no telemetry and no AI service.
  `SIGNET_OUTBOUND_ALLOWLIST` limits outgoing HTTP to named hosts.

## Auditability

Events are written in the transaction of the change. Triggers forbid changes, and every event carries a
keyed hash of the one before. Check it in Administration, Audit log, or with
`python -m app.cli verify-audit`. For proof that does not depend on Signet, send events to Sentinel or a
SIEM, which should store them where Signet's operators cannot change them.

## Classification and DLP

Each document has a classification. A classification can forbid outsiders, demand more than a link,
restrict a document to its participants, block downloads, keep it out of exports to SharePoint, and limit
who may use it. CUI is off until an administrator confirms that the environment is authorized for it.
Signet does not scan contents for sensitive data and cannot stop somebody from photographing a screen.

## FIPS readiness

Algorithms are SHA-256 or stronger, AES-256-GCM, HMAC-SHA-256, RSA and ECDSA. The Python `cryptography`
package brings its own OpenSSL, **which is not a FIPS-validated module**, and Argon2id is not a FIPS
algorithm. Where FIPS 140 validation is mandatory, build the image against a validated OpenSSL, use single
sign-on only, and have the result assessed. None of this has been done or tested.

## Operator responsibilities

Patch the host and rebuild the image, encrypt disks, protect the secrets and the backup key, run the
restore drill, watch failed jobs and the audit export, review access, and configure the identity
provider. The split by control is in [COMPLIANCE_MATRIX](COMPLIANCE_MATRIX.md).

## Secrets rotation

| Secret | How | Effect |
|---|---|---|
| `SIGNET_MASTER_KEY` | Put the old key into `SIGNET_PREVIOUS_MASTER_KEYS`, set the new one, restart | New objects use the new key. Old objects still need the old key, so keep it |
| `SIGNET_JWT_SECRET` | Replace, restart | Everybody signs in again; password links stop working |
| `SIGNET_AUDIT_KEY` | Do not rotate | Earlier events could not be checked any more. If it leaked, export the log first and record the date |
| Database, SMTP, OIDC | Change at the other side, then here, restart | Short interruption |
| Integration and webhook secrets, API credentials | In Administration | At once |

## Reporting a vulnerability

Do not open a public issue. Write to the operator of your installation. The project's repository has no
private reporting channel switched on yet, see [OPEN_ITEMS](../OPEN_ITEMS.md). Include the version and the `X-Correlation-ID` of an example.
