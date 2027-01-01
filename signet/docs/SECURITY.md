# Security guide

## Identity and authentication

- **Single sign-on** with OpenID Connect: authorization code with PKCE, state and nonce. The issuer is
  configurable, so sovereign clouds work. `SIGNET_OIDC_REQUIRED_AMR=mfa` refuses sign-ins that the provider
  did not mark with a second factor.
- **Local accounts** use Argon2id, at least 14 characters, and lock for 15 minutes after 5 failures.
  Keep one for emergencies, with its password in a safe, and review its use in the audit log.
  `SIGNET_LOCAL_LOGIN=false` turns local sign-in off.
- **Two-step sign-in** for local accounts uses an authenticator app (RFC 6238). Each code works once. Wrong
  codes count towards the lockout. Ten recovery codes of 80 bits are stored as hashes, and using one
  notifies the person. Setting it up or turning it off needs the password and ends the other sessions.
  New installations require it, which *Signing rules* can change; until somebody has set it up, nothing else opens. Single sign-on is not
  affected, because there the provider asks for the second factor. Codes can be phished.
- **Passkeys** (WebAuthn) replace password and code for people who have two-step sign-in. The browser only answers the real
  address, and the device asks for a fingerprint, face or PIN every time. Adding one needs the password. Each challenge works
  once. Turning two-step sign-in off, or a reset by an administrator, removes them. Password and code stay possible, so passkeys
  lower the risk of phishing but do not end it. Signet does not check the make of the device (no attestation).
- **Provisioning** with SCIM 2.0 creates, changes and disables accounts from the directory. Its credential
  cannot give roles, touch super administrators, or change the address of people with administrative
  permissions. It **can** decide who is in the groups it manages, so a role on such a group is given by the
  directory. Treat the credential like a directory administrator's password.
- **Sessions**: access tokens last 10 minutes and are checked against the session on every request, so
  signing out and disabling an account take effect at once. Sessions end after 60 idle minutes or 12 hours.
- **Outside signers** have no account. They use an expiring link plus, depending on the classification, a
  one-time code by email or an access code from the sender.
- **Programs** use API credentials with scopes. Only a hash is stored. Revoking one also stops the batches and
  schedules that it started. Without any scope a credential can only read its own profile.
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

Personal data: administrators decide whether addresses and browsers are stored, before they enter evidence or the audit log.
`SIGNET_RECORD_IP=false` turns addresses off for the whole installation. Shortened or missing addresses make attacks harder to
investigate. Exports about a person need their own permission, are limited to 30 an hour and are recorded.

## Auditability

Events are written in the transaction of the change. Triggers forbid changes, and every event carries a
keyed hash of the one before. Check it in Administration, Audit log, or with
`python -m app.cli verify-audit`. For proof that does not depend on Signet, send events to Sentinel or a
SIEM, which should store them where Signet's operators cannot change them.

## Metrics

`/metrics` answers only with the token from `SIGNET_METRICS_TOKEN` and does not exist without one. It has counts per
route and state, no names, titles or identifiers.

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
| `SIGNET_METRICS_TOKEN` | Replace here and in Prometheus, restart | Short gap in the metrics |
| Integration and webhook secrets, API credentials | In Administration | At once. A new provisioning credential has to be entered at the provider |

## Reporting a vulnerability

Do not open a public issue. Use *Report a vulnerability* on the Security page of the
[project's repository](https://github.com/jessicarojas1/jessicarojas1.github.io/security), which only the
maintainers can read. Tell the operator of your installation as well. Include the version and the `X-Correlation-ID` of an example.
