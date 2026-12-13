# PAL — Security Guide

The security model of PAL as implemented through Phase 2, the controls planned for later phases, and what operators must do to keep a deployment secure.

> **Target.** OWASP ASVS **Level 2** ([Proposal §15](PHASE0_ARCHITECTURE_PROPOSAL.md#15-threat-model)). A requirement-by-requirement ASVS checklist with evidence is a Phase 7 exit artifact; it does not exist in the repository yet. Nothing in this guide is a claim that PAL is ASVS L2 compliant today.

Related: [ARCHITECTURE.md](ARCHITECTURE.md) · [DEPLOYMENT.md](DEPLOYMENT.md) · [DISASTER_RECOVERY.md](DISASTER_RECOVERY.md) · [Threat model (Proposal §15)](PHASE0_ARCHITECTURE_PROPOSAL.md#15-threat-model)

---

## Contents

1. [Security overview](#1-security-overview)
2. [Identity and authentication](#2-identity-and-authentication)
3. [Sessions and request protection](#3-sessions-and-request-protection)
4. [Authorization](#4-authorization)
5. [Data protection](#5-data-protection)
6. [Auditability](#6-auditability)
7. [Classification and DLP](#7-classification-and-dlp)
8. [FIPS readiness](#8-fips-readiness)
9. [Secrets rotation](#9-secrets-rotation)
10. [Operator responsibilities](#10-operator-responsibilities)
11. [Known gaps and residual risks](#11-known-gaps-and-residual-risks)
12. [Reporting a vulnerability](#12-reporting-a-vulnerability)

---

## 1. Security overview

| Area | Implemented (Phases 1–2) | Planned |
|---|---|---|
| Authentication | Entra ID OIDC, authorization code + PKCE, BFF session; local username/password accounts (argon2id, lockout, throttling, forced change of temporary passwords, optional temporary-password expiry, **mandatory authenticator-app MFA**, decision #33) | Re-authentication before approvals (D9) — Phase 4. Passkeys/WebAuthn for local accounts and Okta / Google Workspace / SAML connectors are **not implemented** (the last three appear as "Not connected") |
| Sessions | Server-side in PostgreSQL, idle + absolute limits, `__Host-` cookie | — |
| CSRF | `X-CSRF-Token` header on every state-changing `/api` call + `SameSite=Lax`; login CSRF token on `POST /auth/password`, checked before credentials | — |
| Authorization | 6 global roles (incl. the `OWNER` superuser) from directory groups and explicit grants, 25 granular permissions, voter, self-grant block, `role_escalation_forbidden`, owner-only Owner grants, last-administrator guard; document grants, SQL-level filtering, 404-not-403 for hidden drafts | Category-scoped grants — Phase 3 |
| Audit | Append-only, hash-chained, same-transaction audit; DB role separation; triggers; daily verification; file anchoring; SIEM copy | Audit export, `/admin/audit/verify` UI — Phase 6 |
| Input handling | Strict JSON decoding, field validation, branding sanitizer, upload pipeline (libmagic allow-list, ClamAV fail-closed, write-once storage) | Editor JSON schema validation — Phase 3 |
| Transport / headers | HSTS (when proxied over HTTPS), strict CSPs, frame denial, nosniff | — |
| Rate limiting | `/auth/login`, `/auth/callback`, `/auth/password` 20/min per client IP; password attempts 10 per 15 min per username; uploads 30/hour per user plus a daily byte quota; `/api` 600/min per user or IP (per replica) | Conversion limits — Phase 6 |
| Supply chain | Lockfiles, `composer audit`, `npm audit`, Trivy image scan, gitleaks, SHA-pinned GitHub Actions, weekly Dependabot PRs (Composer, npm, Docker), Dockerfile base images pinned by tag + digest with monthly Renovate digest refreshes (`/renovate.json`, active once the Renovate app is installed) | SBOM (CycloneDX) ([Proposal T12](PHASE0_ARCHITECTURE_PROPOSAL.md#15-threat-model)) |

## 2. Identity and authentication

PAL signs users in with **Microsoft Entra ID** over OpenID Connect, using Entra for nothing else except read-only Graph group sync (owner decision D18), and with **local username/password accounts** ([ADR-0014](adr/ADR-0014-local-accounts.md), §2.7). Okta, Google Workspace and SAML are listed by `/auth/methods` as "Not connected" and are not implemented.

### 2.1 Sign-in flow (`Identity/Oidc`, `Identity/Security`)

1. `GET /auth/login?returnTo=/path` is rate-limited (`auth_login`: sliding window, 20 per minute per client IP; exceeded → redirect `/sign-in?auth_error=too_many_attempts`).
2. PAL creates a pending authorization with a random `state`, `nonce` and PKCE `code_verifier` (32 random bytes each, base64url). It is stored in the server-side session, is **single-use**, expires after **10 minutes**, and at most five are kept (multiple tabs).
3. The browser goes to the Entra authorization endpoint with `response_type=code`, `response_mode=query`, `scope=openid profile email`, `code_challenge_method=S256`.
4. `GET /auth/callback` is rate-limited per client IP by the same `auth_login` limiter. The `state` must match a pending entry (consumed on first use); the code (≤ 4096 chars) is exchanged at the token endpoint with the PKCE verifier and PAL's client credential.
5. The ID token is validated by `IdTokenValidator`:
   - signature with keys from the provider's JWKS, **pinned to RS256** (`JWK::parseKeySet(..., 'RS256')`), so `none`/HS256 algorithm confusion is not possible;
   - on an unknown `kid`, the JWKS is re-fetched **once** (key rotation), otherwise rejected;
   - `exp`/`iat` present, lifetime checked with 120 s leeway;
   - `iss` equals `<OIDC_AUTHORITY>/<tenant>/v2.0`;
   - `aud` equals the client ID (with multiple audiences, `azp` must also equal it);
   - `tid` equals the configured tenant;
   - `nonce` equals the pending nonce (constant-time compare);
   - `oid` is a GUID.
6. The user is upserted by the immutable **`(tid, oid)`** pair, never by email or UPN. A user marked inactive is refused (`account_disabled`). `USER_PROVISIONED` and `USER_SIGNED_IN` are audited in the same transaction.
7. Group memberships are refreshed from Graph (best effort: a Graph outage does not block sign-in; the last synced memberships apply).
8. Symfony migrates the session ID (fixation protection) and records the authentication time. The redirect target is re-validated by `ReturnToValidator`.

Failures redirect to `/sign-in?auth_error=<code>` with a fixed vocabulary (`too_many_attempts`, `sign_in_unavailable`, `sign_in_failed`, `sign_in_cancelled`, `sign_in_expired`, `account_disabled`); details go to the application log only. `USER_SIGN_IN_FAILED` is audited (with the client IP) **only when the callback carried a valid pending sign-in state**, i.e. a sign-in this browser actually started. Callbacks with missing, unknown or expired state go to the application log only, so unauthenticated junk requests cannot flood the audit trail.

### 2.2 Provider metadata hardening

- The discovery document and JWKS are fetched over HTTPS with a 10 s timeout and **no redirects**, cached for 24 h.
- Every discovered endpoint (authorization, token, JWKS, end-session) must be `https` **on the configured authority host**; otherwise sign-in fails with `provider_untrusted`.
- `OIDC_AUTHORITY` must be `https`. Tenant and client IDs must be real GUIDs (the all-zero placeholder is rejected).

### 2.3 Client credential

Exactly one of:

- **Certificate (recommended for production):** a signed client assertion (RFC 7523 `private_key_jwt`, RS256, 5-minute lifetime, unique `jti`, `x5t` and `x5t#S256` thumbprints) built from `OIDC_CLIENT_CERT_PATH` and `OIDC_CLIENT_KEY_PATH`. The files are read when an assertion is built. An **encrypted** private key is supported: set `OIDC_CLIENT_KEY_PASSPHRASE` (or, preferably, `OIDC_CLIENT_KEY_PASSPHRASE_FILE`) to decrypt it; leave it empty for an unencrypted key.
- **Client secret (development):** `OIDC_CLIENT_SECRET`.

### 2.4 Directory sync (Microsoft Graph)

- Application permissions, **read-only**: `GroupMember.Read.All` (memberships) and `User.Read.All` (`accountEnabled`, to detect disabled accounts). Admin consent is decision D16 (open).
- Only groups that PAL tracks (those referenced by a role mapping) are synced, every 15 minutes and at sign-in for the signing-in user.
- The Graph access token is held **in memory only**, never cached to disk.
- Pagination links (`@odata.nextLink`) are followed only when they stay on the configured `GRAPH_BASE_URL` origin; at most 200 pages; requests use a 15 s timeout and no redirects; 429/503/504 are retried up to twice honoring `Retry-After` (capped at 5 s).
- Users disabled in the directory are deactivated (`USER_DEACTIVATED`) and lose access on their next request.
- **Revocation latency:** a removal or disablement in Entra reaches PAL at the next sync, so access can persist for up to **15 minutes** (the sync interval). A disabled user who is in no tracked group is not seen by the sync at all; their existing session ends at the idle (default 1 h) or absolute (default 12 h) limit. For urgent revocation run `pal:directory:sync` or delete the user's sessions.
- Adding a role mapping syncs the group's members **synchronously** in the request. For a very large group this may exceed the request timeout; the mapping is still saved and the scheduled sync completes the membership.

### 2.5 Mandatory Entra control: assignment required

PAL grants **Reader** to every account that completes sign-in; it has no allowlist of its own. The Entra enterprise application for PAL **must** have **Assignment required = Yes**, with only the intended users or groups assigned. Without it, every account in the tenant, **guest accounts included**, can sign in and read the library. This is an operator control in Entra; PAL cannot detect whether it is set.

### 2.6 Sign-out

`POST /api/session/logout` (CSRF header required; other methods → 405) invalidates the PAL session, audits `USER_SIGNED_OUT`, and returns Entra's `end_session_endpoint` (with `post_logout_redirect_uri = <PAL_BASE_URL>/`) so the SPA can end the Entra session too. Local sign-out succeeds even if Entra is unreachable.

### 2.7 Local accounts (`Identity/Local`, `Security/LocalPasswordAuthenticator`)

| Control | Behaviour |
|---|---|
| Hashing | `password_hash()` with **argon2id** where PHP provides it, otherwise bcrypt; rehashed on the next successful sign-in when parameters change |
| Password policy | 12–128 characters, no composition rules, must not contain the username, not on a short deny list, not one repeated character; a change must differ from the current password. **No breached-password corpus check** |
| Lockout | 5 consecutive failures lock the account for 15 minutes (`USER_LOCKED_OUT`). A locked account is refused even with the correct password. A successful sign-in or an administrator reset clears the counter |
| Throttling | `auth_login` 20/min per client IP and `login_username` 10 per 15 min per username; exceeded → 429 `too_many_attempts` |
| Enumeration resistance | Every failure, including unknown users, wrong passwords, inactive or locked accounts and bad login CSRF tokens, returns the same 401 `invalid_credentials`. Unknown usernames verify against a dummy hash of the same algorithm and cost (a unit test guards this) to equalise timing; measured 2026-12-12 at 152 ms vs 157 ms for a wrong password, below run-to-run noise |
| Login CSRF | Token ID `pal_login` from `GET /auth/methods`, sent as `X-CSRF-Token`, validated **before** the password, so a refused request can never record a successful sign-in |
| Sessions | Same PostgreSQL sessions as Entra; session ID rotated on sign-in |
| Temporary passwords | Bootstrap, account creation and resets set `must_change`. Until changed, `PasswordChangeRequiredSubscriber` answers 403 `password_change_required` on every `/api` path except `/api/me`, `/api/me/password`, `/api/session/logout` and `/api/branding`. Generated temporary passwords (20 random characters) are returned once to the administrator, never stored or logged |
| Breached passwords (decision #36) | New passwords (self-service change and the bootstrap admin) are refused when they appear in the Pwned Passwords corpus: offline from `PAL_BREACHED_PASSWORDS_FILE` (binary search on disk, air-gapped) and/or online via the HIBP range API when `PAL_BREACHED_PASSWORDS_ONLINE=true` (k-anonymity: only the first 5 hex characters of the SHA-1 are sent, `Add-Padding`). Both are off by default. A configured file that is unreadable or not a sorted SHA-1 list **fails closed** (readiness checks that it is non-empty and its first and last lines are ascending SHA-1 entries; a malformed line met during a search answers 503 `breached_check_unavailable`, so a wrong file can never silently pass every password); an API outage **fails open** with a logged warning, so a third-party outage never blocks password changes. Temporary passwords are random and not checked |
| Temporary-password expiry | A temporary password expires `PAL_TEMP_PASSWORD_MAX_AGE_HOURS` after it is issued (measured from `password_changed_at`). **Default 0 = disabled**, so an upgrade never starts locking anyone out; operators opt in per policy. A correct but expired temporary password is refused at sign-in with **403 `password_expired`** (a distinct answer, reachable only after the password verifies, so it leaks nothing to an attacker who lacks the credential). The attempt is audited `USER_SIGN_IN_FAILED` with reason `temporary_password_expired` and is **never** recorded as `USER_SIGNED_IN`. Only `must_change` credentials expire — a permanent password never does. Recovery: an administrator reset or a re-run of `pal:users:bootstrap-admin` stamps a fresh `password_changed_at` and restarts the clock |
| Multi-factor (decision #33) | **Required for every local account**: an authenticator app (TOTP, RFC 6238: HMAC-SHA1, 6 digits, 30 s, ±1 step accepted). Until an account has confirmed one, `MfaEnrolmentRequiredSubscriber` answers 403 `mfa_enrolment_required` on every `/api` path except `/api/me`, `/api/me/password`, `/api/me/mfa`, `/api/me/mfa/enrolment[/confirm]`, `/api/session/logout` and `/api/branding` (a temporary password is changed first: while one is in force, `PasswordChangeRequiredSubscriber` allows only `GET /api/me/mfa` of these, so whoever enrols has proved they hold the user's own password, not the administrator-issued one). Entra accounts use the organisation's own MFA and Conditional Access |
| Two-step sign-in | For an enrolled account a right password does **not** sign in: `POST /auth/password` answers `{"ok":false,"mfaRequired":true}`, records `USER_MFA_CHALLENGED`, does **not** reset the failure counter, and remembers the pending account in the (pre-authentication) session for 5 minutes and 5 tries, bound to the password version (an administrator reset in between voids it, audited reason `password_changed`). A secret that cannot be decrypted is audited (`mfa_unavailable`) and answers 503. `POST /auth/mfa` (login CSRF, same per-IP and per-username throttles) takes a current code or a recovery code; wrong codes count towards the same 5-failure lockout; success records `USER_SIGNED_IN` with `mfa: totp|recovery_code` and migrates the session ID. A code's time step is stored (`last_used_step`), so an observed code cannot be replayed |
| MFA secrets | 160-bit secrets, shown once during set-up (QR code + Base32 key; never logged). Stored only as **AES-256-GCM** ciphertext under a key derived by HKDF-SHA256 from `PAL_MFA_ENCRYPTION_KEY`, with the account's user ID as associated data (a ciphertext copied to another account does not decrypt) and a key ID for rotation. The key lives outside the database, so a database backup alone reveals no secret. The key must be random (`openssl rand -base64 32`), never a memorable passphrase: HKDF is not a password hash. Missing/short key: local sign-in answers 503 `mfa_unavailable` (fail closed) and `/health/ready` fails `mfa_key` while local accounts exist |
| Recovery codes | 10 per enrolment, about 59 random bits each (12 characters from a 31-character alphabet), shown once (copy/download), stored as SHA-256, single use; regenerating needs a current code and invalidates the old set (`USER_MFA_RECOVERY_CODES_REGENERATED`) |
| Replacing / resetting MFA | Self: Preferences › Sign-in security › Replace, which needs a current code or recovery code (`USER_MFA_REMOVED`). Wrong codes in a signed-in session (new recovery codes, replace) are audited `USER_MFA_CHECK_FAILED`, throttled and **count towards the same 5-failure lockout**; while locked these actions answer 423 `account_locked`. Administrator: Users › Reset two-step sign-in (`POST /api/admin/users/{id}/reset-mfa`, `USER_MFA_RESET`) with the same authority rules as a password reset (not your own account; only an Owner for an Owner; `role_escalation_forbidden`). **Two different people:** an administrator who issued the temporary password still in force may not also reset MFA, and one who reset MFA (not yet set up again) may not also issue the password (409 `same_admin_reset`, checked against the audit trail), so a takeover needs two administrators. Server: `pal:users:reset-mfa <username>`. Any change of MFA state (reset, replacement, **and enrolment**) ends every other session of the account (`PalUser::isEqualTo`): a session opened with the password alone is never upgraded when the real user enrols; the enrolling session is kept and gets a new session ID |
| First enrolment (trust on first use) | An account without MFA enrols with its password alone, after replacing any temporary password. A **new** account's temporary password is known to the administrator who created it, who could therefore sign in, choose a password and enrol first (as before MFA; audited `LOCAL_USER_CREATED`, `USER_PASSWORD_CHANGED`, `USER_MFA_ENROLLED` in sequence); for **accounts that existed before MFA**, whoever signs in first with the password sets up the authenticator. Mitigation: after upgrading, ask each local-account holder to sign in promptly, and reset any account they did not enrol themselves |
| Recovery | `pal:users:unlock <username>` clears a lockout from the server (audited `USER_UNLOCKED`, actor `system`). Lockout can be triggered by anyone who knows a username, so this is the path back when the only administrator is locked out |
| Owner designation | `pal:users:grant-owner <username>` grants (or `--revoke` removes) the Owner superuser role on a local account from the server (audited `USER_ROLES_CHANGED`, actor `system`). In-app, only an Owner can grant Owner, so this is the out-of-band path to the **first** Owner on an instance bootstrapped before the role existed. A revoke that would leave no active System Administrator or Owner is refused. Shell access is already full trust |

**Bootstrap secrets.** `pal:users:bootstrap-admin` (run by the `migrate` role) reads `PAL_BOOTSTRAP_LOCAL_ADMIN_USERNAME` and `PAL_BOOTSTRAP_LOCAL_ADMIN_PASSWORD`, and creates a local **Owner** (superuser — the account's root of trust) **only if no local account exists**. The password must meet the policy (otherwise `migrate` fails) and is marked temporary. Treat the two variables as secrets: inject them only into the migrate step, use a one-off value, and **delete them after first sign-in**. They are harmless but needless once a local account exists.

**Differences from SSO to weigh:** local accounts have authenticator-app MFA (not phishing-resistant: a real-time phishing proxy can relay a code) but no Conditional Access, and disabling a person in Entra does not disable a local account of the same person. Deactivate it in Administration › Users. Where Entra is available, keep local accounts to break-glass administrators.

## 3. Sessions and request protection

### 3.1 Sessions

| Property | Value | Source |
|---|---|---|
| Storage | PostgreSQL table `sessions` via Symfony `PdoSessionHandler`, on its own PDO connection, **advisory-lock mode** (`lock_mode: 1`) | `config/services.yaml` |
| Cookie | `HttpOnly`, `SameSite=Lax`, session-only (`cookie_lifetime: 0`) | `config/packages/framework.yaml` |
| Name / Secure | `__Host-pal_session` + `Secure` in the image (`PAL_SESSION_COOKIE_NAME`, `PAL_SESSION_COOKIE_SECURE=1`); `pal_session` / not Secure in local dev | `Dockerfile`, `.env.example` |
| Idle limit | `PAL_SESSION_IDLE_SECONDS` (default 3600): session `gc_maxlifetime`; expired sessions are not read back | `framework.yaml` |
| Absolute limit | `PAL_SESSION_ABSOLUTE_SECONDS` (default 43200): checked on every `/api` request from the recorded auth time; exceeded → session invalidated, 401 `session_expired` | `SessionLifetimeSubscriber` |
| Expiry warning (WCAG 2.2.1) | Two minutes before either limit the SPA shows a dialog with a countdown. Idle: "Stay signed in" sends one `GET /api/me`, which resets the idle timer (a failure is reported, not swallowed). Activity = any successful API response, shared between tabs through a `localStorage` timestamp (a hint only: the server's own timers decide). When the countdown runs out the client waits 5 s, then **ends the session itself** (`POST /api/session/logout`) and goes to sign-in. It never sends a "check" request at that point: one landing just before the server's whole-second expiry would silently renew a session nobody is using. The **absolute limit cannot be extended**: it bounds the life of a stolen session cookie, so it is relied on as the WCAG 2.2.1 *essential* exception (12 h by default, under the 20-hour exception only when configured to 20 h or more); the user is warned to save, editor drafts autosave, and sign-in returns to the same page | `SessionTimeoutWarning.vue` |
| Revocation | Immediate: delete the row (or `TRUNCATE sessions` for everyone) | Server-side storage |
| Fixation | Session ID migrated on successful sign-in | Symfony security default |

Roles are re-resolved on **every request** (`PalUserProvider::refreshUser`), so removing a group mapping or a membership, or deactivating a user, takes effect on the next request after the change reaches the database.

### 3.2 CSRF

Every `/api` request with a method other than GET/HEAD/OPTIONS must include `X-CSRF-Token` with the session's token (ID `pal_api`, returned by `GET /api/me`). The check runs **before the firewall** (`CsrfHeaderSubscriber`, priority 16), so it covers logout too. Failure → 403 `csrf_invalid`. This is defence in depth on top of `SameSite=Lax`; no state changes are exposed on GET. `POST /auth/password` uses its own login token (§2.7).

### 3.3 Rate limiting

| Limiter | Policy | Applied in | Key |
|---|---|---|---|
| `auth_login` | sliding window, 20 / minute | `AuthController::login`, the `/auth/callback` handling and `LocalPasswordAuthenticator` | client IP |
| `login_username` | sliding window, 10 / 15 minutes | `LocalPasswordAuthenticator` | normalised username |
| `upload` | sliding window, 30 / hour | `UploadController` (429 `too_many_uploads`) | user ID |
| `api` | sliding window, 600 / minute | `ApiRateLimitSubscriber` (all `/api` paths, after the firewall) | `user:<id>` when signed in, else `ip:<client IP>` |

All limiters are active. Separately, `PAL_UPLOAD_DAILY_BYTES` caps clean uploaded bytes per user in any 24 hours (429 `upload_quota_exceeded`; counted from the `upload` table, so it holds across replicas, with slight overshoot possible under concurrency). Exceeding the API budget returns 429 `too_many_requests` with `Retry-After`. Limiter state uses the Symfony app cache (`cache.app`, the container's tmpfs filesystem), so **limits are per replica and reset on restart**: with N web replicas the effective budget is up to N times the configured limit. Correct client IPs depend on `TRUSTED_PROXIES` (§3.4).

### 3.4 Host and proxy trust

- `TRUSTED_HOSTS` (regex) rejects requests with any other `Host` header, preventing host-header injection into generated URLs.
- `TRUSTED_PROXIES` lists who may set `X-Forwarded-For`, `-Proto`, `-Port` (`X-Forwarded-Host` is deliberately not trusted). In production set the **exact** reverse-proxy IP(s), and configure the proxy to **overwrite** `X-Forwarded-For` rather than append to it. The image has **no default**: since 2026-12-06 the `web` role refuses to start (exit 64) until `TRUSTED_PROXIES` is set, so a deployment can no longer inherit a broad trust setting by accident (decision #34). `private_ranges` remains available for platforms whose proxy addresses are not fixed (Render sets it explicitly in `render.yaml`), but it allows client-IP spoofing from internal networks: any internal host that can reach the container can choose the IP that rate limiting, logs and audit events see ([DEPLOYMENT.md §11.2](DEPLOYMENT.md#112-transport--exposure)).
- Symfony **≥ 7.4.24** is required (advisories of 2026-11-25; see OPEN_ITEMS). `private_ranges` specifically requires **≥ 7.4.23** (`symfony/http-foundation`, `symfony/framework-bundle`). Earlier 7.4 releases also trusted a client whose address is an IPv4-mapped, 6to4, Teredo or NAT64 IPv6 address embedding a private IPv4 address ([GHSA-xg2q-4rrq-657q](https://github.com/symfony/symfony/security/advisories/GHSA-xg2q-4rrq-657q)), so an IPv6 client on the internet could act as a "proxy" and choose its own client IP. PAL locks 7.4.23 since 2026-11-10; do not downgrade below it.
- A well-formed `X-Request-Id` sent by the client is accepted as the correlation ID (by nginx and Symfony). Correlation IDs are therefore caller-influenced: use them for tracing, not as unique or trusted identifiers. Strip the header at the proxy if that matters.
- The OIDC redirect URI is built from `PAL_BASE_URL`, never from request headers.

### 3.5 Security headers

| Response | Headers |
|---|---|
| Symfony (all `/api`, `/auth`, `/health` responses) | `Content-Security-Policy: default-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'`, `X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`, `Referrer-Policy: same-origin`, `Cross-Origin-Opener-Policy: same-origin`, `Cross-Origin-Resource-Policy: same-origin`; `Cache-Control: no-store, private` on `/api` and `/auth` |
| SPA (nginx, `location /`) | `Content-Security-Policy: default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data: https:; font-src 'self'; connect-src 'self'; object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'`, `X-Frame-Options: DENY`, `nosniff`, `Referrer-Policy: same-origin`, `Cache-Control: no-cache` |
| All (nginx) | `Strict-Transport-Security: max-age=31536000; includeSubDomains` **only** when the proxy sends `X-Forwarded-Proto: https`; `Permissions-Policy: camera=(), microphone=(), geolocation=(), payment=()`; `server_tokens off`; dotfiles return 404 |

The SPA CSP allows no inline script at all (no nonces needed). `img-src https:` exists so an administrator can set an external logo URL. ESLint enforces `vue/no-v-html: error`.

## 4. Authorization

### 4.1 Model

- **Global roles** (`GlobalRole`): `OWNER`, `SYSTEM_ADMINISTRATOR`, `PAL_ADMINISTRATOR`, `PUBLISHER`, `AUTHOR`, `READER`. Every active user implicitly holds `READER`. Other roles come from **directory group → role mappings** (`global_role_mapping`) for groups the user currently belongs to (open membership, tracked group), from **explicit per-user grants** (`user_role`, Administration › Users), plus `SYSTEM_ADMINISTRATOR` for object IDs in `PAL_BOOTSTRAP_ADMIN_OIDS` and `OWNER` for object IDs in `PAL_BOOTSTRAP_OWNER_OIDS`.
- **`OWNER` is the superuser (god mode):** it holds **every** permission (`RolePermissionMap` maps it to `Permission::ALL`, so any permission added later is covered without a code change). It is deliberately handled apart from the other roles: it is an **explicit `user_role` grant only** — never present in `ck_global_role_mapping_role`, so a directory group can never confer it — and it is **granted or revoked only by another `OWNER`** (**403 `owner_grant_forbidden`**). The first Owner is bootstrapped out of band: the local bootstrap account (`pal:users:bootstrap-admin`) is an Owner, and `PAL_BOOTSTRAP_OWNER_OIDS` designates Entra Owners. God mode changes **nothing** about auditing — every Owner action is authorised server-side and written to the append-only, hash-chained trail like any other. (Distinct from the per-document "owner" grant in `DocumentAccess` below, which is document-scoped, not a global role.)
- **Document access** (`DocumentAccess`): `OWNER` plus open grants (`AUTHOR`, `APPROVER`, `READER`) to users or directory groups. Published documents are visible to all employees unless marked restricted. A document or revision the user may not see answers **404, never 403**, and the same policy is applied in SQL for lists and search.
- **Permissions** are granular strings checked with `#[IsGranted(Permission::X)]` and `PermissionVoter`, which grants a permission if any of the user's roles carries it in `RolePermissionMap`. Effective permissions are the union over roles.
- `security.yaml` `access_control` is a coarse gate only: `/auth/login`, `/auth/callback`, `/auth/password`, `/auth/methods` and `GET /api/branding` are public, every other `/api/` path requires authentication. `/health/*` has no firewall.
- The SPA's route guards and hidden menu items are UX only; the API enforces every check.

### 4.2 Role × permission matrix

Copied from `pal/backend/src/Identity/Authorization/RolePermissionMap.php`. ✓ = the role grants the permission. **`OWNER` is omitted from the grid: it grants every permission below (all ✓), including any added later.**

| Permission | READER | AUTHOR | PUBLISHER | PAL_ADMINISTRATOR | SYSTEM_ADMINISTRATOR |
|---|:-:|:-:|:-:|:-:|:-:|
| `library.read` | ✓ | | | | |
| `document.create` | | ✓ | | ✓ | |
| `document.read_all` | | | | ✓ | |
| `document.manage_access` | | | | ✓ | |
| `document.change_owner` | | | | ✓ | |
| `document.obsolete` | | | | ✓ | |
| `document.archive` | | | | ✓ | |
| `document.legal_hold` | | | | ✓ | |
| `workflow.reassign` | | | | ✓ | |
| `workflow.cancel` | | | | ✓ | |
| `publication.schedule` | | | ✓ | | |
| `publication.release` | | | ✓ | | |
| `publication.emergency` | | | | ✓ | |
| `admin.types` | | | | ✓ | |
| `admin.departments` | | | | ✓ | |
| `admin.numbering` | | | | ✓ | |
| `admin.retention` | | | | ✓ | |
| `admin.workflows` | | | | | ✓ |
| `admin.roles` | | | | | ✓ |
| `admin.users` | | | | | ✓ |
| `admin.directory` | | | | | ✓ |
| `audit.read` | | | | ✓ | ✓ |
| `audit.export` | | | | ✓ | |
| `report.export` | | | | ✓ | |
| `system.config` | | | | | ✓ |

Because `READER` is implicit, every signed-in user also has `library.read`.

**Enforced today:** `system.config` (`PUT /api/admin/branding`), `admin.roles` (`/api/admin/role-mappings`), `admin.users` (`/api/admin/users`), `admin.types` and `admin.departments` (reference admin), `document.create`, `document.read_all`, `document.manage_access`, `publication.release`. The other permissions are defined for later phases and are not yet attached to any endpoint (*Planned — Phases 3–6*). Editing, submitting and deciding are governed by document relations and task assignment (§4.1), not by global permissions. Category-level grants ([ADR-0010](adr/ADR-0010-group-based-access.md)) are *Planned — Phase 3*.

### 4.3 Separation of duties

- **`OWNER` (superuser) is the explicit exception to separation of duties** — the account's root of trust, by design. It holds every permission, so it is **never conferred implicitly**: it cannot be mapped to a directory group, and only another Owner can grant or revoke it (**403 `owner_grant_forbidden`**). An Owner — and, per **decision #30**, a `SYSTEM_ADMINISTRATOR` — is exempt from the user-API self-grant and role-escalation checks below: a System Administrator is the instance's role manager and may assign any role, including Owner and document authority, to anyone including themselves (the "an administrator must remain" guard still holds, and every grant is audited). Reserve Owner for a minimal, audited set of accounts; a PAL Administrator still keeps the separation that follows.
- **Two-person rule (decision #31, amends #30):** an Owner or System Administrator still manages every role, but three changes are **held as a request** until a *different* Owner or System Administrator — neither the requester nor the person changed — approves it (`PUT /api/admin/users/{id}/roles` answers **202** with a `requestId`; nothing changes yet):
  1. granting the Owner role to anyone (including a new account),
  2. removing the Owner role from someone else,
  3. giving **yourself** `SYSTEM_ADMINISTRATOR` or any role with document authority.

  Approval (`POST /api/admin/role-requests/{id}/approve`) re-checks that the person's roles are unchanged since the request (409 `request_stale`), refuses to make an Owner of an account whose temporary password the requester saw (409 `password_not_set` until the person sets their own), and is refused for the requester or the target (403 `second_person_required`). Requests expire after 7 days; one open request per person (409 `request_pending`). Events: `ROLE_CHANGE_REQUESTED`, `_APPROVED`, `_REJECTED`, `_CANCELLED`. **Independent second person:** an account the requester **created** or whose password they **reset** could be operated by them, so it can neither approve their requests (403 `approver_not_independent`) nor count as an available approver; and only another **Owner** may reset an Owner's password (403 `owner_reset_forbidden`), so nobody takes over god mode alone. **Sole-administrator exception:** when no independent active Owner or System Administrator exists (bootstrapping an instance, or exactly two administrators where the other is the target), the change applies at once but is audited `ROLE_CHANGE_SOLE_ADMINISTRATOR` and listed on the Users screen for 90 days — never silent. The exception is refused (409 `second_person_required`) for 30 days after the requester deactivated or demoted another Owner or System Administrator, so clearing the field first does not work. Granting document authority to *other* people remains a single-person action (decision #30). **Residual risk:** two colluding administrators, an Entra account the requester controls (directory side, D20), or shell access (`pal:users:grant-owner`) are outside what an in-app control can stop; all are audited.
- `SYSTEM_ADMINISTRATOR` configures the system and **holds no document authority**: it cannot create, release, publish, obsolete or archive documents by virtue of that role.
- `PAL_ADMINISTRATOR` cannot schedule or release normal publications (`PUBLISHER` does that); it holds only the emergency-publication permission.
- **Self-grant block:** a user cannot map a directory group they currently belong to onto `PAL_ADMINISTRATOR`, `PUBLISHER` or `AUTHOR`; the request is refused with **403 `self_grant_forbidden`**. This stops a System Administrator from giving themselves document authority alone.
- **Self-grant block (users API):** the same refusal applies when an administrator adds a document-authority role to their own account.
- **Role escalation:** creating an account or resetting a password hands the administrator a working password. Conferring `PAL_ADMINISTRATOR`, `PUBLISHER` or `AUTHOR`, or resetting the password of an account that holds one, requires the caller to hold `PAL_ADMINISTRATOR`, `SYSTEM_ADMINISTRATOR` or `OWNER`: otherwise **403 `role_escalation_forbidden`**. Per decision #30 a System Administrator is a role manager and is exempt, so on the users API this check now only guards a caller who somehow reaches it with neither role (the `admin.users` permission belongs to `SYSTEM_ADMINISTRATOR`). The self-grant and owner-grant relaxations are the same, **subject to the two-person rule above**: a System Administrator may request the Owner role or document authority for themselves, and grant Owner to others, but a second administrator must approve it.
- **Last administrator:** a role change or deactivation that would leave no active System Administrator **or Owner** is refused and rolled back (**409 `last_administrator`**). Nobody can deactivate themselves (409 `cannot_deactivate_self`).
- **Owner by design:** the bootstrap account is an Owner (superuser), so one account holds full authority at the root — this is the deliberate root of trust, not a gap. For separation among **delegated** administrators, grant `SYSTEM_ADMINISTRATOR` / `PAL_ADMINISTRATOR` to separate people and keep Owner to a minimal, audited set. The second control **D20** still governs delegated document-role mappings (below).
- **Residual risk:** `role_escalation_forbidden` covers the users API only. A System Administrator can still map a group they are **not** in, and group membership is managed in Entra outside PAL, so two people acting together (or an administrator who can also edit Entra groups) can still obtain document authority. This is detected, not prevented: every change is audited (`ROLE_MAPPING_ADDED` / `ROLE_MAPPING_REMOVED`) and forwarded to Sentinel. A stronger control — a separate permission for document-role mappings, or a second approver — is an open owner decision (**D20**).
- `admin.workflows` sits with `SYSTEM_ADMINISTRATOR`. Once workflow definitions exist (Phase 4), configuring them influences who approves; revisit this assignment with the owner before Phase 4.
- **Decision-time SoD (implemented for the single-approver workflow):** the document owner and anyone who created, edited, attached a file to or submitted the revision cannot approve it (403 `separation_of_duties`; contributions are read from the audit trail), they cannot be chosen as approver at submission, and eligibility is **re-checked at decision time** (403 `approver_revoked` if the grant or membership has gone). Each decision is bound to the manifest hash. Release needs `publication.release`, which authors do not hold by virtue of `AUTHOR`.

## 5. Data protection

| Data | Protection |
|---|---|
| Data in transit (browser) | TLS at the operator's reverse proxy; HSTS; `Secure` + `__Host-` session cookie |
| Data in transit (to Entra / Graph) | HTTPS, no redirects, host-pinned endpoints |
| Data in transit (to PostgreSQL) | **Not enforced by PAL.** Enable `sslmode=verify-full` (with `sslrootcert`) on the DSNs — or via `PGSSL*` — when the database is on another host; both the app and session connections share `DATABASE_URL`. Full how-to and a `pg_stat_ssl` verification query: [DEPLOYMENT.md §4.4](DEPLOYMENT.md#44-database-tls). |
| Data at rest | PAL does not encrypt columns. Use encrypted volumes / storage for PostgreSQL, backups and anchors. |
| Local credentials | argon2id hashes in `local_credential`; plaintext is never stored or logged. Database backups contain the hashes, so protect them accordingly |
| Document files | Filesystem/NAS under `PAL_BLOB_DIR`, unencrypted by PAL. Use an encrypted volume. Never served directly: only through `GET /api/revisions/{id}/file` after an access check |
| Tokens | No OIDC tokens are given to the browser (BFF). The ID token is used only to validate sign-in. Graph tokens stay in worker/web memory. |
| Personal data held | Entra object/tenant IDs, local usernames, display name, email, UPN, timezone preference, group memberships with validity ranges, client IP in sign-in-failure audit events, actor snapshots in audit events |
| Logs | Structured JSON; tokens, secrets and request bodies are not logged; token-endpoint errors log only error codes and trace IDs; nginx logs the path without the query string. Audit SIEM records contain actor snapshot and subject, not document content. |
| Branding logo | `https://` URL (≤ 2048 chars) or base64 raster data URL (PNG, JPEG, GIF, WebP; ≤ 400 000 chars). `http://` is rejected (the SPA CSP `img-src 'self' data: https:` would block it anyway); SVG is refused (scriptable). An external logo URL makes browsers contact that host; prefer an uploaded data URL or an internal host. |
| Error responses | Generic messages; internals never returned; 500s carry only a correlation ID |

### 5.1 Upload scanning and file handling

Bytes enter PAL only through `UploadService` (`POST /api/uploads`). Order: per-user rate limit → daily quota → size → SHA-256 → type → malware scan → store.

| Control | Behaviour |
|---|---|
| Type allow-list | Decided from the bytes by libmagic (`finfo`), never from the name: PDF, DOCX, XLSX, PPTX, plain text. Macro-enabled and legacy binary Office formats are refused. The extension must agree with the detected type (422 `file_type_not_allowed`) |
| Malware scan | clamd INSTREAM over TCP (`PAL_CLAMD_ADDRESS`; clamd needs no filesystem access), 30 s timeout. Infected → 422 `malware_detected`, audited `UPLOAD_MALWARE_DETECTED` |
| **Fail closed** | Scanner unset, unreachable, or any unexpected reply (including a file over clamd's `StreamMaxLength`) → 503 `scanner_unavailable`, nothing stored |
| Unscanned mode | `PAL_ALLOW_UNSCANNED_UPLOADS=1` is an explicit, off-by-default opt-out of malware scanning, honoured when `PAL_CLAMD_ADDRESS` is empty. Outside `prod` files are recorded as `none (development)`; in `prod` it is still honoured (e.g. a scanner-less demo) but every unscanned upload is logged at error level and recorded as `none (unscanned)`. Do not enable it where real documents are stored — run ClamAV instead |
| Storage | Content-addressed path `sha256/ab/cd/<hash>`; identifiers validated against `^[0-9a-f]{64}$` (no path traversal); written to a temp name, re-hashed, set to `0440`, renamed atomically; existing objects never overwritten. Client filenames are sanitised and stored only as metadata |
| Evidence | Every attempt is a row in `upload` (`CLEAN`, `INFECTED`, `REJECTED`, `ERROR`) and an audit event. Only `CLEAN` uploads can be attached, and only by their uploader |
| Download | `Content-Disposition: attachment`, `X-Content-Type-Options: nosniff`, `Content-Security-Policy: default-src 'none'; sandbox`, type from the stored detection result |
| Integrity | Release re-hashes the stored bytes and the metadata against the approved manifest (409 `approval_integrity_failed`) |
| Limits | nginx allows large bodies on `/api/uploads` only (52 MB); PHP 50M/52M; application `PAL_MAX_UPLOAD_BYTES` |

**Limits, stated openly:** a clean scan means no *known* signature matched; signature freshness depends on the operator's `freshclam` or offline mirror. The real clamd has not yet been exercised in tests (a protocol-level stand-in is used; see [OPEN_ITEMS.md](../OPEN_ITEMS.md)). The code never deletes or overwrites blobs, but the application user owns them, so true immutability needs the storage to deny it deletion (§10). Blobs are not re-scanned when signatures update. Stored files are not encrypted by PAL. A clean upload that is never attached to a revision keeps its blob (quota bounds growth but does not free it). `pal:storage:unattached` reports how much space these occupy (read-only, with `--fail-over-bytes` for alerting) and, with `--delete`, reclaims them after a retention window (default 30 days, decision #24): it deletes the `upload` and `stored_file` rows in one transaction per blob — re-checking under a row lock that the blob is still unattached — and audits `UPLOAD_RECLAIMED`; the `audit_event` trail is kept. The blob file itself is left unreferenced for `pal:storage:gc --delete`, which frees disk race-safely against a concurrent re-upload of the same content.

### 5.2 Editor content (native editor v1, threat T16: stored XSS)

Content typed in PAL's editor arrives from the browser as ProseMirror JSON and is treated as untrusted (decision #26, [ADR-0009](adr/ADR-0009-authoring-native-editor-and-files.md)).

| Control | Behaviour |
|---|---|
| Server allow-list | `RichTextDocument` rebuilds the JSON from an allow-list: nodes `doc, paragraph, heading (1–4), bulletList, orderedList, listItem, blockquote, horizontalRule, hardBreak, table, tableRow, tableHeader, tableCell, text`; marks `bold, italic, underline, strike, link`; attributes `level`, `start`, `colspan`, `rowspan`, `href` only. Unknown node or mark types are refused (422), unknown attributes are dropped (the editor does not offer cell widths or alignment, which would need inline styles), list start and cell spans are clamped into range, control characters are removed from text and text left empty is dropped |
| Links | `http://`, `https://` (with a host and no `user@`/`user:pass@` part, which could disguise the destination) and `mailto:` only; no whitespace, quotes, angle brackets or backslashes; ≤ 2048 characters. `javascript:`, `data:`, relative and protocol-relative URLs are refused. Rendered with `rel="noopener noreferrer nofollow"` and `target="_blank"` |
| Limits | ≤ 1 MiB canonical JSON (DB check constraint too), ≤ 20 000 nodes, nesting ≤ 40, ≤ 100 000 characters per text node; request bodies ≤ 2 MiB (the editor's JSON carries attributes the canonical form drops; nginx allows 2 MiB on `/api`), JSON depth ≤ 128. The body is parsed only after the caller is confirmed as an editor of a `DRAFT` |
| No HTML anywhere | The server stores and returns JSON only. The browser renders it with `RichTextView` (fixed element mapping, no `v-html`/`innerHTML`, links re-checked client-side) or with the TipTap editor, whose schema has the same nodes. Images are not supported in v1, so editor content cannot make the browser fetch anything |
| CSP | TipTap's `<style>` injection is disabled (`injectCSS: false`); editor styles are in the app stylesheet, so the SPA CSP (`style-src 'self'`) is unchanged. Checked against the exact nginx CSP on a local build: no violations while editing (a control inline style was blocked). Table cells carry no width or alignment attributes, because those would need inline styles |
| Integrity | The body freezes with the revision (`trg_revision_immutable`) and is in the manifest hash; release recomputes `SHA-256(body_json)` from the stored bytes |
| Authorization | Body edits: owner or author of a `DRAFT` (404 otherwise). Templates: `admin.templates` (PAL Administrator, Owner); listing a type's templates: `document.create`. A template can only seed a document of its own type and only while active |
| Images | Uploaded with `purpose=image`: libmagic type must be PNG, JPEG, WebP or GIF with a matching extension (SVG never: it can carry script); `PAL_MAX_IMAGE_BYTES`; width/height read from the header and refused above 12,000 px or 40 MP **before** any decoding (decompression bombs); scanned by ClamAV as uploaded; then **re-encoded with GD** (EXIF orientation applied) so the stored file holds pixels only: no EXIF/GPS/XMP, and a polyglot cannot survive. The pixel limit also adapts to the PHP memory still available (about 5 bytes per pixel, doubled when the image must be rotated), so an oversized image is refused with 422 instead of crashing the worker; the **re-encoded bytes are scanned again** before storing, and the daily quota counts the larger of the original and stored size. Content stores only `{sha256, alt}`, never a URL, and the editor only recognises `img[data-sha256]` on paste, so content cannot make browsers fetch outside images. Using an image in content requires having uploaded it or it already being part of what is edited (no embedding someone else's image by hash). `GET /api/images/{sha}` returns 404 unless the caller may read the revision or template showing it (or uploaded it); responses carry `nosniff` and a sandbox CSP. Usage rows keep images out of storage clean-up (and FKs block deleting their `stored_file`); release re-hashes their bytes |
| Revision comparison | `GET /api/revisions/{id}/compare` discloses two revisions, so it needs read access to **both**, by the same rule as downloads: work-in-progress access to the newer revision, and for the older one either published-read access (while it is current) or work-in-progress access (once superseded). Otherwise 404. Each view is logged on the `pal_audit` channel as `revision_compared` (like `document_downloaded`). The diff is computed on request from canonical JSON; the browser renders it with interpolation, `<ins>`/`<del>` (plus visually hidden "added/removed" cues) and `RichTextView` only. Link addresses are compared separately, so a swapped link with identical words is always listed, and formatting-only edits show before and after. Work is bounded per request: ≤ 2,000 blocks, ≤ 1,500 words per block, and a 6 M-cell total budget, beyond which output falls back to whole old/new text |
| History and as-of | `GET /api/revisions/{id}` shows a released revision by the download rule: published-read access while it is current, work-in-progress access once superseded, else 404 (never 403, so existence is not disclosed). Non-current views are logged `revision_viewed` on `pal_audit`, and the print / save-as-PDF page is logged twice: `revision_print_opened` by the server when the page loads (deterministic), and `revision_printed` when the browser's print dialog opens (advisory telemetry, not a control: the page sends it, it is also sent when the dialog is cancelled, and printing an ordinary page with Cmd/Ctrl+P is not recorded). Both are bounded by the general API rate limit. The printout itself says "uncontrolled when printed". The library's `asOf` search exposes superseded text across all documents, so it requires `document.read_all` (403 otherwise), refuses future and impossible instants (no silent roll-over such as month 13), and is logged `library_as_of_searched` (instant and result count; the search words are not logged) |
| Periodic review | Confirmation is limited to the document's owner and authors (404 for others), on an active document with a current publication. `document_review` is write-once: `trg_document_review_immutable` refuses UPDATE and DELETE and `trg_document_review_no_truncate` refuses TRUNCATE (for every role, owner included), and `roles.sql` and the `migrate` step revoke `UPDATE, DELETE, TRUNCATE` from the app role. Audited `DOCUMENT_REVIEWED` (outcome `NO_CHANGE`, the note as reason) in the same transaction. The due list applies the same owner/author rule, or `document.read_all` |
 `revision_editing` (who is typing in a draft) is advisory only: authorization and `row_version` still govern every save. Only an owner/author of a `DRAFT` can claim; a claim is never taken from someone holding a fresh one; `DELETE` removes only the caller's own claim. The editor's name is shown only inside `openRevision`, which already requires work-in-progress access. New claims are audited `REVISION_EDITING_STARTED` at most once per user and draft per 15 minutes (so a claim/release loop cannot flood the append-only trail), which is not a contribution event, so it does not bar approval |
| Audit | Body edits are `REVISION_EDITED` with from/to SHA-256 (not the text, so earlier draft wording is not recoverable from the trail; the approved and every released body is kept on its revision), which also bars the editor from approving the revision. Templates: `TEMPLATE_CREATED` / `TEMPLATE_UPDATED` with field diffs, body hashes and version numbers. Every content version is also kept in full in `document_template_version`, which a trigger makes write-once (UPDATE and DELETE refused), and each revision records the template version it started from (decision #27). Only the first revision of a document carries the link (later revisions start from the previous revision); revisions created before the migration have none, and templates that existed then were backfilled as version 1 with their content at migration time. Template names and versions are shown to anyone who can read the draft |

Tests: `RichTextDocumentTest` (XSS and malformed-content corpus), `NativeEditorTest`, `frontend/src/richText.spec.ts`.

## 6. Auditability

### 6.1 What is recorded

Event types emitted: `USER_PROVISIONED`, `USER_SIGNED_IN`, `USER_SIGN_IN_FAILED`, `USER_SIGNED_OUT`, `USER_MEMBERSHIPS_REFRESHED`, `USER_PREFERENCES_CHANGED`, `USER_ACTIVATED`, `USER_DEACTIVATED`, `USER_LOCKED_OUT`, `USER_UNLOCKED`, `USER_PASSWORD_CHANGED`, `USER_PASSWORD_CHANGE_FAILED`, `USER_PASSWORD_RESET`, `USER_MFA_CHALLENGED`, `USER_MFA_ENROLLED`, `USER_MFA_CHECK_FAILED`, `USER_MFA_RECOVERY_CODES_REGENERATED`, `USER_MFA_REMOVED`, `USER_MFA_RESET`, `MFA_SECRETS_REENCRYPTED`, `USER_ROLES_CHANGED`, `LOCAL_USER_CREATED`, `DIRECTORY_GROUP_TRACKED`, `DIRECTORY_GROUP_SYNCED`, `ROLE_MAPPING_ADDED`, `ROLE_MAPPING_REMOVED`, `ROLE_MAPPING_SELF_GRANT_REFUSED`, `BRANDING_UPDATED`, `AUDIT_CHAIN_VERIFIED`, `UPLOAD_ACCEPTED`, `UPLOAD_REJECTED`, `UPLOAD_MALWARE_DETECTED`, `UPLOAD_RECLAIMED`, `DOCUMENT_CREATED`, `DOCUMENT_ACCESS_GRANTED`, `DOCUMENT_ACCESS_REVOKED`, `DOCUMENT_TYPE_CREATED`, `DOCUMENT_TYPE_UPDATED`, `DEPARTMENT_CREATED`, `DEPARTMENT_UPDATED`, `REVISION_CREATED`, `REVISION_EDITED`, `REVISION_FILE_ATTACHED`, `REVISION_SUBMITTED`, `REVISION_APPROVED`, `REVISION_REJECTED`, `REVISION_CHANGES_REQUESTED`, `REVISION_REOPENED`, `REVISION_WITHDRAWN`, `DOCUMENT_OBSOLETED`, `REVISION_RELEASED`, `REVISION_SUPERSEDED`. Downloads are logged on the `pal_audit` channel as `document_downloaded`, not stored in `audit_event`. Each row stores event ID, UTC timestamp, type, actor user ID and snapshot, correlation (request) ID, subject, from/to state, field-level changes and reason.

### 6.2 Protections (layered)

1. **Same transaction.** `AuditLogger::record()` joins the caller's transaction, so a change and its audit row commit or roll back together.
2. **Hash chain.** Each row's `hash` = SHA-256 of the previous hash and a canonical serialization of the row (sorted keys, floats rejected). A transaction-scoped advisory lock serializes writers so the chain is linear. `hash` and `event_id` are unique.
3. **Triggers.** `trg_audit_event_no_update_delete` and `trg_audit_event_no_truncate` raise on any UPDATE, DELETE or TRUNCATE, for every role including the owner (a backstop against mistakes).
4. **Role separation.** The runtime app role has no `UPDATE`, `DELETE` or `TRUNCATE` on `audit_event` (`roles.sql`, re-applied by `migrate` when `PAL_APP_DB_ROLE` is set) and cannot alter tables, so it cannot disable the triggers.
5. **Verification.** `pal:audit:verify` (and the daily 02:15 UTC job) recomputes every hash and detects edits, deletions, insertions and reordering. A failure is logged `critical` and deliberately not appended to the chain.
6. **External anchoring.** With `PAL_AUDIT_ANCHOR_DIR` set, the verified head (`last_event_id`, `head_hash`) is appended to `audit-anchors.jsonl`. A database owner who rewrites rows **and** recomputes all later hashes passes `pal:audit:verify`, but no longer matches the anchors. The anchor's value depends entirely on that directory being write-once storage the DBAs cannot alter.
7. **SIEM copy.** Every audit row is also emitted on the `pal_audit` log channel for Microsoft Sentinel ([ADR-0011](adr/ADR-0011-logging-to-microsoft-sentinel.md)). The forward is **buffered during the transaction and emitted after it commits** (after the HTTP response, the console command, or each handled worker message), and only for events that are actually present in `audit_event` — so a rolled-back transaction never produces a phantom Sentinel record. The database remains authoritative.

**Limits, stated openly:** the trail is tamper-*evident*, not tamper-*proof*. A PostgreSQL superuser or the owner role can disable triggers and rewrite rows; detection then relies on the anchors and the SIEM copy. Anchoring is off by default and the default Compose file does not mount an anchor directory. On **Render or any single-role deployment** (the connecting role owns the tables) the trail is tamper-evident but **not tamper-resistant**: the application's own credentials can disable the triggers. Comparing the database with the anchors is a manual step ([DISASTER_RECOVERY.md §4](DISASTER_RECOVERY.md#4-restore-runbook) step 8); `pal:audit:verify` does not read the anchor file.

## 7. Classification and DLP

- **CUI is out of scope.** Per the PAL specification as stated by the project owner, PAL is not intended to store Controlled Unclassified Information. (This exclusion is not yet recorded in the repository's Phase 0 documents; it should be added to the requirements and decision log.) PAL holds organisational process assets — policies, procedures, standards, templates — that support ISO 27001, CMMI and CMMC Level 2 programmes.
- **What that means in practice:**
  - PAL has **no** CUI marking, banner, dissemination-control or export-control features, and none are planned.
  - Documents that are or contain CUI (or classified, export-controlled, or other regulated data) **must not** be uploaded. The organisation must enforce this through policy, author training and review; PAL cannot detect it.
  - Keeping CUI out keeps the PAL hosts outside the CUI assessment boundary. If that changes, PAL would need re-assessment against NIST SP 800-171 controls, including FIPS-validated cryptography (§8), and its hosting, backups and SIEM forwarding would enter scope.
- **DLP:** PAL implements no content inspection, classification labels or DLP. Uploads are scanned for malware (ClamAV), not for sensitive content. If DLP is required, it must be provided by the organisation's existing tooling or added as a new requirement.
- **Public repository:** the code repository contains placeholders only; real tenant IDs, hostnames, organisation structure and document content must never be committed (decision D12).

## 8. FIPS readiness

**PAL does not enable or claim FIPS 140 mode.** Honest status:

| Function | Implementation | FIPS consideration |
|---|---|---|
| ID-token signature verification, client assertion signing | `firebase/php-jwt` → PHP `openssl` extension (RS256 = RSA PKCS#1 v1.5 with SHA-256) | Approved algorithm. Uses whatever OpenSSL the PHP build links. The image uses Alpine's OpenSSL 3 with no FIPS provider configured. |
| Local password hashing | argon2id (bcrypt fallback) via PHP `password_hash()` | **Argon2id and bcrypt are not FIPS-approved** password-hashing mechanisms. In a FIPS-bound deployment disable local accounts (operationally: create none) or replace the hash with PBKDF2 (code change, not built). |
| MFA secret encryption | AES-256-GCM via PHP `openssl` (OpenSSL), key from HKDF-SHA256 (`hash_hkdf`, PHP's own implementation) | AES-GCM is approved; runs in the validated module when OpenSSL is in FIPS mode. HKDF is computed by PHP's `hash` extension (see the audit chain row) |
| TOTP codes | HMAC-SHA1 (`hash_hmac`) per RFC 6238 | HMAC-SHA-1 remains approved for HMAC; same PHP `hash` caveat. Authenticator apps support SHA-1 universally, which is why it is used |
| File hashes (blob names, manifest) | PHP `hash_file('sha256', ...)`, `hash('sha256', ...)` | Same consideration as the audit chain below. |
| Audit hash chain | PHP `hash('sha256', ...)` | Approved algorithm, but PHP's `hash` extension uses its **own** implementation, not OpenSSL, so it would not run inside a validated module even on a FIPS host. |
| Random values (state, nonce, PKCE, UUIDs) | `random_bytes()` → OS CSPRNG | Depends on the kernel/OS configuration. |
| Certificate thumbprint `x5t` | SHA-1 | Used as an identifier header required by Entra, not as a security function; `x5t#S256` is also sent. |
| TLS to users | Operator's reverse proxy | FIPS depends on the proxy's TLS library and configuration. |
| TLS to Entra/Graph | Symfony HttpClient (curl or PHP streams) → OpenSSL | Depends on the OpenSSL build. |
| TLS to PostgreSQL | libpq → OpenSSL | Not enabled by default (§5). |

To pursue FIPS: run on a base image and host whose OpenSSL is a FIPS-validated module operating in FIPS mode (for example a RHEL/UBI-based PHP image on a host in FIPS mode), terminate TLS on a FIPS-validated proxy, enable database TLS, and decide whether the PHP-native SHA-256 used for the audit chain must move to `openssl_digest()`. None of this has been built or tested.

## 9. Secrets rotation

Secrets can be supplied either as environment variables or, for `APP_SECRET`, `DATABASE_URL`, `DATABASE_URL_MIGRATIONS`, `OIDC_CLIENT_SECRET`, `PAL_BOOTSTRAP_LOCAL_ADMIN_PASSWORD` and `PAL_MFA_ENCRYPTION_KEY[_PREVIOUS]`, as files via the matching `<NAME>_FILE` variable (Docker/Kubernetes secrets, Vault/CSI mounts). The entrypoint reads the file at start and strips a trailing newline; set a variable or its `_FILE`, never both. With file-mounted secrets, rotation is: update the file in the secret store, then recreate the containers so the new value is read.

| Secret | Procedure | Effect |
|---|---|---|
| `APP_SECRET` | Generate a new value (`openssl rand -hex 32`), update it in the secret store, restart **all** web and worker containers together. | Based on code inspection (not tested): PAL does not derive sessions or CSRF tokens from `APP_SECRET`. Sessions are server-side rows and CSRF tokens are random values stored in the session, so rotating `APP_SECRET` alone does **not** sign users out. To force everyone to sign in again after a suspected compromise, also run `TRUNCATE sessions` (see below). Re-check this when features that sign data with the kernel secret (signed URLs, remember-me, login links) are added. |
| Local account password | User: **Change password**. Administrator: Administration › Users › reset, which issues a one-time temporary password (subject to `role_escalation_forbidden`). Lockout only: `pal:users:unlock <username>`. | A password change or admin reset moves the credential version (`password_changed_at`), which revokes every **other** session on its next request (`PalUser::isEqualTo`); the session performing a self-change stays signed in. A wrong current password on `/api/me/password` is rate-limited (shared username limiter) and audited (`USER_PASSWORD_CHANGE_FAILED`). For a full flush (e.g. suspected session theft on another device), `TRUNCATE sessions` still signs everyone out immediately. |
| `PAL_MFA_ENCRYPTION_KEY` | 1) Set the current value as `PAL_MFA_ENCRYPTION_KEY_PREVIOUS` and a new one (`openssl rand -base64 32`) as `PAL_MFA_ENCRYPTION_KEY` on the web role; restart. 2) Run `pal:mfa:reencrypt` (idempotent; it also happens lazily on each sign-in). 3) When it reports 0 undecryptable rows, remove `PAL_MFA_ENCRYPTION_KEY_PREVIOUS`. Back up the new key with the old one until every database backup encrypted under the old key has expired. | No sign-in interruption. If a key is **lost**, its secrets cannot be recovered: reset the accounts (`pal:users:reset-mfa`) and they re-enrol. |
| `PAL_BOOTSTRAP_LOCAL_ADMIN_*` | Delete after first sign-in. Changing them later has no effect once a local account exists. | — |
| Sessions (emergency revocation) | `psql "$ADMIN_URL" -c "TRUNCATE sessions"` | All users must sign in again; CSRF tokens are discarded with the sessions. |
| Entra client certificate | 1) Create the new certificate and upload its public part to the app registration (Entra allows several at once). 2) Replace the files at `OIDC_CLIENT_CERT_PATH` / `OIDC_CLIENT_KEY_PATH` (recreate the containers if they come from Docker secrets). 3) Verify sign-in and `pal:directory:sync`. 4) Remove the old certificate from Entra. | No downtime if done in this order. Files are read each time an assertion is built. |
| Entra client secret (dev) | Add a new secret in Entra, update `OIDC_CLIENT_SECRET`, restart web and worker, delete the old secret. | Brief restart. |
| DB app role password | `ALTER ROLE pal_app PASSWORD '...'` (use `\password pal_app` to keep it out of history), update `DATABASE_URL`, restart web and worker. | Brief interruption: PostgreSQL holds one password per role. Do it in a maintenance window, or create a second login role with the same grants and switch to it. |
| DB owner role password | `\password pal_owner`, update `DATABASE_URL_MIGRATIONS`. | No runtime impact; only `migrate` uses it. |
| Bundled-db secret files | `deploy/secrets/db_*_password.txt` are applied **only on first initialisation**. Changing a file later does not change the password; run `ALTER ROLE` as above. | — |
| Graph access token | Not stored; obtained per process and renewed before expiry. | — |
| Handover | Before moving PAL to the private repository, rotate every credential ever used in development ([Proposal §18.3](PHASE0_ARCHITECTURE_PROPOSAL.md#183-handover-to-the-private-company-repo-d12)). | — |

## 10. Operator responsibilities

PAL's controls assume the operator:

1. Terminates TLS correctly, forwards `X-Forwarded-Proto`, and keeps port 8080 reachable only by the proxy.
2. Sets `TRUSTED_HOSTS` and a narrow `TRUSTED_PROXIES`.
3. Runs web/worker with the **app** DB role, keeps the owner role credentials only in the migrate job, sets `PAL_APP_DB_ROLE`, and re-runs `roles.sql` after every migration.
4. Sets **Assignment required = Yes** on the Entra enterprise application, uses a certificate credential, consents only the read-only Graph permissions, and removes `PAL_BOOTSTRAP_ADMIN_OIDS` after setup.
5. Mounts `PAL_AUDIT_ANCHOR_DIR` on write-once storage owned by a different team, and periodically compares anchors with the database.
6. Forwards logs to Microsoft Sentinel and alerts on `Audit chain verification FAILED`, bursts of `USER_SIGN_IN_FAILED`, 429 spikes, and `ROLE_MAPPING_ADDED` for privileged roles.
7. Reviews `SYSTEM_ADMINISTRATOR` and `PAL_ADMINISTRATOR` mappings regularly (at least quarterly).
8. Patches the host, Docker, PostgreSQL and rebuilds the image for base-image fixes; pins base images by digest.
9. Encrypts database storage, backups, the blob volume and the anchor store; enables database TLS when the database is remote.
10. Keeps CUI and other regulated content out of PAL (§7).
11. Runs ClamAV with current signatures, reachable only from `web` (TCP 3310 has no authentication), and alerts on `ClamAV is unreachable` and `UPLOAD_MALWARE_DETECTED`.
12. Mounts `PAL_BLOB_DIR` writable for uid 10001 only, on storage that denies deletion by the application user where the platform supports it, and backs it up with the database ([DISASTER_RECOVERY.md](DISASTER_RECOVERY.md)).
13. Keeps `PAL_MFA_ENCRYPTION_KEY` in the secret store and backs it up **separately** from database backups (both are needed to restore local-account MFA, and neither alone reveals a secret).
14. Removes `PAL_BOOTSTRAP_LOCAL_ADMIN_*` after first sign-in, splits `SYSTEM_ADMINISTRATOR` and `PAL_ADMINISTRATOR` across two people, and transmits temporary passwords out of band.

## 11. Known gaps and residual risks

| Item | Impact | Suggested action |
|---|---|---|
| Administrators can map groups they are not in to document roles (§4.3) | SoD against collusion is detective (audit), not preventive | Owner decision D20: separate permission or second approver |
| SIEM audit line | Emitted after the transaction commits, and only for events present in `audit_event`, so a rollback leaves no phantom Sentinel record | ✅ Resolved (post-commit forward) |
| Client-supplied `X-Request-Id` accepted | Correlation IDs can be forged or reused | Strip/overwrite at the proxy if needed |
| Large-group role mapping syncs synchronously | Request may time out (mapping still saved) | Move the initial sync to the worker queue |
| Single-role deployments (Render) | Audit trail tamper-evident, not tamper-resistant | Use the owner/app role split in production |
| Rate-limit and OIDC metadata caches are per container (tmpfs) | Limits multiply with replicas and reset on restart | Accept for one web instance; use a shared cache pool before scaling out |
| `TRUSTED_PROXIES=private_ranges` where proxy IPs are not fixed (Render) | Client-IP spoofing from internal networks. The image no longer defaults to it (decision #34), so only deployments that choose it are exposed | Exact proxy IPs; proxy overwrites `X-Forwarded-For` |
| Symfony advisories published 2026-11-04 (15 across 10 packages) | Resolved by upgrading to 7.4.23; per-advisory exposure assessment in [OPEN_ITEMS.md](../OPEN_ITEMS.md#dependency-advisories) | ✅ Resolved 2026-11-10. Keep `composer audit` blocking in CI |
| Entra **Assignment required** not enforced by PAL | Every tenant account, guests included, becomes a Reader if unset | Mandatory operator setting (§2.5) |
| Database TLS not configured by default | Credentials and data in clear on the network if the DB is remote | Set `sslmode=verify-full` + `sslrootcert` ([DEPLOYMENT.md §4.4](DEPLOYMENT.md#44-database-tls)) |
| Anchoring off by default; Compose mounts no anchor directory | Whole-chain rewrite by a DBA would go undetected | Mount write-once storage, set `PAL_AUDIT_ANCHOR_DIR` |
| Revocation latency | Up to 15 min (sync interval) for tracked groups; up to the idle (1 h) / absolute (12 h) session limit for users in no tracked group | Accept, run a manual sync for urgent cases, or shorten limits |
| `PdoSessionHandler` is replaced by a mock session store in the test environment | PostgreSQL session handling (locking, idle expiry) has no automated test | Add an integration test against PostgreSQL |
| Local accounts: authenticator-app MFA only (no passkeys / WebAuthn); no breached-password check | TOTP is not phishing-resistant; first enrolment of pre-existing accounts is trust-on-first-use | Limit local accounts to break-glass where Entra exists (ADR-0014); add WebAuthn if phishing resistance is required |
| Bootstrap admin holds both System and PAL Administrator | One person can confer document authority | D20; split the roles after bootstrap |
| `role_escalation_forbidden` does not cover group role mappings | A System Administrator can map a group they are not in onto a document role | D20 |
| Okta, Google Workspace, SAML shown as "Not connected" | Labels only; no sign-in path exists | Implement on an owner decision |
| Real ClamAV not exercised in tests | Integration proven only against a protocol stand-in | Run the Compose stack and an EICAR upload |
| Blobs not re-scanned; app user can delete at filesystem level | A file clean at upload may later match a new signature; immutability is partly an operator control | Periodic re-scan; storage-level delete denial |
| ASVS L2 checklist not started | No evidence-backed compliance claim | Start the checklist (planned from Phase 1) |
| SBOM absent (Dependabot now opens update PRs for PAL's Composer, npm and Docker dependencies) | Slower response to new CVEs | Add CycloneDX SBOM generation to CI |

## 12. Reporting a vulnerability

- **Do not open a public GitHub issue** for a suspected vulnerability; this repository is public.
- Report it privately to the repository owner, using GitHub's private vulnerability reporting for this repository if it is enabled, with a description, affected component and version (commit), reproduction steps and impact.
- Do not include real tenant IDs, hostnames, credentials or document content in the report.
- After handover to the private company repository (decision D12), that organisation's security reporting process replaces this section.
