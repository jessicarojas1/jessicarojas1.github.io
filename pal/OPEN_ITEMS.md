# PAL — Open Items

An honest production-readiness register. **Phase 1 (foundation) and Phase 2 (repository + walking skeleton) are implemented and tested, together with local username/password accounts (ADR-0014). Phases 3–8 are not started.** PAL is not production-ready until Phase 8 exits.

Status key: ✅ done · 🟡 partial · ⛔ not started / blocked

## Done in Phase 1
| Area | What is in place |
|---|---|
| Sign-in | ✅ Entra ID OIDC via BFF (PKCE, state, nonce, RS256 validation), server-side PostgreSQL sessions, idle and absolute limits |
| Request security | ✅ CSRF header on all API writes; rate limits on sign-in, the callback and the API; Host allowlist; security headers; strict CSP on the SPA |
| Authorization | ✅ Granular permissions and a voter, roles mapped from directory groups, reloaded on every request. A sysadmin has no document authority, and self-granting document roles is refused |
| Directory | ✅ Read-only Graph sync of tracked groups with membership history and disabled-account detection |
| Audit | ✅ Append-only hash chain: triggers, DB role separation (verified against PostgreSQL), verifier, anchor writer, revokes re-applied on migrate |
| Platform | ✅ Health/readiness, request IDs, JSON errors, typed row access, Messenger + Scheduler with an advisory lock |
| UI | ✅ Sign-in, dashboard, preferences, branding, role mappings. 0 axe violations (WCAG 2.0–2.2 A/AA) in both themes |
| Delivery | ✅ One non-root image, Compose for on-prem, DB roles script, CI (tests, PHPStan, Deptrac, audits, Trivy, gitleaks). **CI green 2026-10-26**: image builds, starts as uid 10001, refuses missing config, serves health and the SPA, and has no HIGH/CRITICAL fixable CVEs |
| Docs | ✅ README, CLAUDE.md, `docs/` ×4, `deployments/` ×6, ADR-0001…0013, decision log, traceability matrix |

## Done in Phase 2 (2026-10-26)
| Area | What is in place |
|---|---|
| Documents | ✅ Types (seeded) and departments with admin UI; fixed numbering `{TYPE}-{DEPT}-{SEQ:4}`; documents with versioned revisions; one open draft per document; immutability and draft-only-file triggers |
| Uploads | ✅ Size limit → SHA-256 → libmagic allow-list (PDF/DOCX/XLSX/PPTX/TXT) with extension match → ClamAV INSTREAM, fail-closed → write-once content-addressed blob store (`PAL_BLOB_DIR`). Every attempt recorded and audited. `PAL_ALLOW_UNSCANNED_UPLOADS` honoured only outside `prod` |
| Approval / publication | ✅ Single-approver workflow with SoD; decisions bound to the manifest hash, re-verified at release; immediate, idempotent release; `EXCLUDE` constraints on effective/visible periods; supersession keeps history |
| Access | ✅ Document grants to users and groups, restricted documents, 404 for anything not visible, authorization applied in SQL for library/search |
| Library | ✅ PostgreSQL FTS + number match, type/department filters, pagination, authorized download (`Content-Disposition: attachment`, sandbox CSP) |
| Local accounts | ✅ argon2id, 5-failure/15-min lockout, per-IP + per-username throttling, identical failure responses, login CSRF, forced change of temporary passwords (server gate 403 `password_change_required`), users admin (create, roles, activate, reset), `pal:users:bootstrap-admin` run by `migrate` |
| UI | ✅ Library, document page, workspace, new document, types/departments admin, sign-in page (password + Entra when connected), change password, users admin, sign-in methods page |
| Operations | ✅ `/health/ready` gains module probes; `storage` fails when `PAL_BLOB_DIR` is missing or unwritable. Image creates `/srv/pal/data/blobs` (uid 10001); PHP `upload_max_filesize` 50M / `post_max_size` 52M; nginx 52m bodies on `/api/uploads` only; Compose adds `clamd` (`clamav/clamav:1.5.4`) and the `pal-blobs` volume; entrypoint tolerates its own path as the first argument; `render.yaml` rewritten for full Phase 2 |
| Tests | ✅ Backend `phpunit` OK (156 tests) and frontend `npm test` (54 tests) after the audit fixes, locally on PHP 8.5.10. Scenarios 1, 3, 7, 8 automated |
| Accessibility | ✅ axe: 0 violations on all pages, both themes (run before the latest UI fixes). A manual screen-reader pass is still due (below) |
| Docs | ✅ Doc set updated for Phase 2; ADR-0014; decision log #21–22; traceability Phase 2 status |

## Done: native editor v1 and templates (2026-11-10, decision #26)
| Area | What is in place |
|---|---|
| Authoring | ✅ Write documents in PAL: headings 1–4, bold/italic/underline/strike, lists, quotes, divider, links, tables. Autosave with optimistic concurrency; a revision can have editor content, a file, or both |
| Integrity | ✅ Canonical, schema-validated body; immutable once submitted (DB trigger); approvals bind to its SHA-256; release re-verifies it |
| Templates | ✅ Administrators (`admin.templates`) create, edit, deactivate per-type templates (new ones start from a 7-section outline); authors pick one on New document; the content is copied into the draft |
| Reading | ✅ Readers, approvers and publishers see the formatted content read-only; the editor bundle is loaded only for people editing a draft; body text is searchable |
| Tests | ✅ Backend 270 tests OK, frontend 74 passed (after the follow-up: soft checkout, toolbar keyboard pattern, non-destructive reload errors; delta security + UI audits run, findings fixed); security and UI audits run and their findings fixed (remaining Lows listed below); browser check on local dev (template create, create-from-template, autosave, metadata save after autosave, approver view in dark and light themes) |

## Done: High-priority fixes (2026-11-27)
| Item | What changed |
|---|---|
| Separation of duties (decision #31, amends #30) | ✅ Two-person rule: Owner grants/removals and self-grants of System Administrator or document authority wait for a different, **independent** Owner/System Administrator (not an account the requester created or password-reset); only an Owner resets an Owner's password; sole-administrator changes are applied but audited and flagged, and refused for 30 days after removing another administrator (`TwoPersonRuleTest`, 10 tests incl. sock-puppet, reset-takeover and field-clearing attempts). Residual: collusion, Entra-side puppets (D20), shell access |
| Stored files under the web root | ✅ A relative `PAL_BLOB_DIR` now resolves against the backend project, not the working directory (which `php -S` sets to `public/`, making blobs downloadable without an access check). Two test-stub PDFs committed under `public/var/blobs/` in Phase 2 were removed from the repo (no real content) and `/public/var/` is git-ignored |
| Image security review | ✅ Completed; fixed: memory-aware pixel limit (rotation needs two copies), re-encoded bytes rescanned, quota by stored size, release checks image references against the body, hash re-validation, `BlobDirectory` `../` handling, test helpers resolve the blob path like the app |
| Periodic review (decision #32) | ✅ Next-review date per published document from its type's interval; owners/authors confirm "still correct" (write-once `document_review`, audited); dashboard "Reviews due" (30 days or overdue). Reminders by email wait for notifications (R21) |
| What was in force on a date (decision #32) | ✅ Library `asOf` for `document.read_all`; read-only revision page for any released version (current/superseded, effective dates), linked from history |
| MFA for local accounts (decision #33) | ✅ Authenticator app (TOTP) + 10 recovery codes, required for every local account; security audit fixed (High: a password-only session was upgraded when the real user enrolled; plus two-administrator rule for password + MFA resets, signed-in code guesses count towards lockout, second step bound to the password version, enrolment only after the temporary password is replaced, audited 503 for undecryptable secrets); UI audit fixed (focus management, same-phone set-up with copy key and `otpauth://` link, Continue explains itself); two-step sign-in sharing the lockout; encrypted secrets (`PAL_MFA_ENCRYPTION_KEY`, rotation command); self-service new codes / replace; admin and console reset. Verified end to end in the browser against the production build (enrol, wrong code, recovery-code sign-in). **Operators must set and back up `PAL_MFA_ENCRYPTION_KEY` before deploying** (Render generates it). Not tested with a physical phone scanning the QR code (the code was computed from the shown key instead) |
| Idle-session warning (WCAG 2.2.1) | ✅ Countdown dialog two minutes before the idle or absolute limit, "Stay signed in", activity shared across tabs. Closes the Product/UX gap below |
 automates the read-only and signed-in checks for any environment (see DEPLOYMENT §5.2a). **Not yet run against Render or the Compose stack** |

## Not verified (must be confirmed before go-live)
| Item | Impact | Action |
|---|---|---|
| Sign-in and Graph sync never tested against a real Entra tenant | Claim validation, the certificate assertion (`x5t`/`x5t#S256`) and Graph permissions are unproven | Register a dev app; run sign-in, `pal:roles:map` and `pal:directory:sync` end to end |
| Production session handler (`PdoSessionHandler`) | ✅ **Done (2026-11-08):** `SessionHandlerTest` builds the handler exactly as `services.yaml` does (real `DATABASE_URL`, `sessions` table, advisory lock) and exercises it against PostgreSQL: write→read round-trip, destroy, and idle garbage collection (an expired `sess_lifetime` row is collected on `close()`, a fresh one survives). This also proves the handler parses the Doctrine-style `DATABASE_URL`. The HTTP tests still use the mock file store for speed; the advisory per-session **lock** is not deterministically unit-tested (it would block a single-threaded test, same constraint as the audit chain lock) | — |
| One unexplained PHPUnit failure on the first run in a fresh checkout (seen once in Phase 1, 1 of 101 tests; later runs clean, including the 156-test run at commit 30bd8f48) | Possible flaky test | Watch CI; if it recurs, capture the failing test name and fix the root cause |
| Render deployment | 🟡 **Deployed 2026-11-07** as the scanner-less single Web Service + shared PostgreSQL (DEPLOYMENT §12.3), live and `/health/ready` green (database/migrations/storage ok). Confirmed in the process: Docker build context must be `pal`; `DATABASE_URL` needs `?serverVersion=<N>` (DBAL 4 requires it); `PAL_BOOTSTRAP_LOCAL_ADMIN_USERNAME` must be a username, not an email. **Not yet exercised on Render:** the full Blueprint path (`fromService … hostport`, `preDeployCommand`, disk mount) and real ClamAV | Run the full `render.yaml` Blueprint once to prove the Blueprint-specific pieces |
| Bootstrap-admin error messages | ✅ `pal:users:bootstrap-admin` now reports a clear reason when `PAL_BOOTSTRAP_LOCAL_ADMIN_USERNAME`/`PASSWORD` is invalid, instead of a generic "fields are invalid". Username rule shared via `LocalAccountService::usernameRejectionReason()` (test: `UsernameRuleTest`) | — |
| **Render disk ownership unverified** | If the disk at `/srv/pal/data` is not writable by uid 10001, readiness reports `"storage":"fail"` and the deploy never goes live | Check on the first deploy; if it fails, decide on a fix (e.g. an init step) rather than running as root |
| **Compose stack with ClamAV not run locally** (no Docker on the development machine): `clamdcheck.sh` healthcheck, `pal-blobs` volume ownership on first use, `web` waiting on `clamd` healthy, real EICAR scan | The ClamAV integration is tested only against an in-process protocol stand-in (`tests/Support/fake-clamd.php`) | Run `docker compose -f deploy/compose.yaml --profile bundled-db up -d`, then the upload checks in [SINGLE_LINUX_SERVER.md §7](deployments/SINGLE_LINUX_SERVER.md#7-verification) |
| Scheme-less `PAL_CLAMD_ADDRESS` (`clamd:3310`, Render `hostport`) | ✅ Covered by a unit test (`StoragePrimitivesTest::testSchemelessHostPortAddressConnectsOverTcp`, 2026-11-07): a scheme-less `host:port` connects over TCP and scans clean | — |
| Audit chain under concurrent writers | ✅ **Done (2026-11-08):** `AuditConcurrencyTest` proves against real PostgreSQL the guarantee the single chain rests on — the `pg_advisory_xact_lock` chain lock is exclusive and held until commit (a second session's `pg_try_advisory_xact_lock` fails while a writer's transaction is open and succeeds after it commits), so no concurrent writer can read a stale latest-hash and fork — and that a run of writes yields one linear chain (distinct `prev_hash` = row count, i.e. no fork) that the verifier accepts. It proves the serialization mechanism deterministically rather than spawning OS-parallel writers (avoids a flaky process-racing harness) | — |
| Editor under the production CSP | ✅ **Done (2026-11-10):** the built SPA served locally with the exact nginx CSP; a control inline style was blocked (`style-src-attr`), and editing (typing, formatting, adding table rows/columns) raised **no** violations. Not yet repeated on the Compose stack or Render | Repeat once on the Compose stack |
| Editor accessibility | ✅ **Automated check done (2026-11-10):** axe (WCAG 2.0–2.2 A/AA + best practice) **0 violations** on the document page with the editor open (incl. table toolbar), Document templates with a template open, and New document, in dark and light themes; no horizontal scroll at 375 px; keyboard: one Tab stop per toolbar, arrows/Home/End move within it. A screen-reader pass is still due (row below) | — |
| Manual screen-reader pass (NVDA, VoiceOver) not done | Automated checks miss some issues | Do it at the Phase 6/7 accessibility audit |
| `init-roles.sh` password setting not fully tested (local PostgreSQL trusts local logins) | Bundled-DB passwords unproven | Test on a host with `scram-sha-256` auth |
| Restore drill | 🟡 **Logical restore demonstrated locally (2026-11-27):** dump → restore into a new database → migrations current, audit chain valid with an identical head, stored files verified, row counts identical ([DISASTER_RECOVERY §5](docs/DISASTER_RECOVERY.md#5-verification-cadence)). **Still due:** physical/PITR restore, blobs from their own backup, anchor comparison, timed at production size | Run the full runbook on staging and record RPO/RTO |

## Security (Phase 2 and local accounts)
| Item | Severity | Status / action |
|---|---|---|
| ~~Local accounts have no MFA~~ | — | ✅ **Done (2026-11-29, decision #33):** authenticator-app MFA required for every local account. Remaining: no passkeys/WebAuthn (TOTP is not phishing-resistant), and accounts created before the upgrade enrol trust-on-first-use (ask holders to sign in promptly; reset any they did not enrol) |
| No breached-password check (only a small deny list) | Low | ⛔ Add a k-anonymity or offline corpus check (offline needed for air-gapped) |
| Disabling a person in Entra does not disable their local account | Low | Documented (SECURITY.md §2.7). Deactivate local accounts in Administration › Users |
| The bootstrap account is an **Owner** (superuser / god mode), so one person holds full authority at the root | By design | 🟡 **Changed 2026-11-09 (decision #25):** the bootstrap account is now the explicit root Owner, not a `SYSTEM_ADMINISTRATOR + PAL_ADMINISTRATOR` pair. This is the deliberate account root of trust (every system has one); Owner is granted/revoked only by another Owner and is never directory-mappable. For separation of duties among **delegated** administrators, grant `SYSTEM_ADMINISTRATOR` / `PAL_ADMINISTRATOR` to separate people and reserve Owner for a minimal, audited set. D20 (second control on delegated document-role mappings) still applies to lesser admins |
| Bootstrap password sits in env/platform config until removed | Low | Documented: remove `PAL_BOOTSTRAP_LOCAL_ADMIN_*` after first sign-in. The password is temporary (forced change) |
| SSO placeholders: Okta, Google Workspace, SAML are listed as "Not connected" and **not implemented** | Info | ⛔ Implement only on an owner decision; until then they are labels only |
| Single DB role on Render (runtime role owns `audit_event`) | Low | 🟡 Accepted for demo (decision #22). Never use a single role in production |
| **Audit fixes applied (2026-11-01):** no document authority through user admin without PAL Administrator; last-administrator guard; owner and editors cannot approve, approver grant re-checked at decision; group grants authorized before directory lookup; strict post-sign-in redirect; login CSRF before credentials; per-user upload rate limit and daily quota; unlock CLI; full edit diff in audit | — | ✅ Done, with regression tests |
| Role mappings: a System Administrator alone can map a group they are not in onto a document role (only self-grant is refused); `role_escalation_forbidden` covers the users API only | Medium | 🟡 Part of D20 |
| Account lockout can be triggered by anyone who knows a username (5 failures, 15 minutes), including the only admin | Medium | 🟡 Recovery: `pal:users:unlock`. Avoid guessable admin usernames. Owner decision: hard lock vs progressive delay |
| Blobs of never-attached uploads are not reclaimed; quota bounds growth but does not free space | Medium | ✅ **Done (2026-11-08, owner decision #24: 30-day window, deletion of upload rows authorised).** `pal:storage:unattached` reports never-attached uploads (read-only; `--older-than`, `--fail-over-bytes` for alerting) and, with `--delete`, reclaims them: it deletes the `upload` + `stored_file` rows (the `upload.stored_sha256` FK + `ck_upload_clean_stored` check leave no alternative; the `audit_event` trail is retained) in one transaction per blob, re-checking under a row lock that the blob is still unattached and older than the window, and auditing `UPLOAD_RECLAIMED`. `--delete` requires a positive retention window (default 30d) so an upload a user has not yet attached is protected. It leaves the now-unreferenced blob on disk for `pal:storage:gc --delete`, which frees disk race-safely against a concurrent re-upload. `UnattachedUploadScanner` + `UnattachedUploadReclaimer` + `UnattachedUploadScannerTest`. Any signed-in user can upload (the Storage module cannot see document grants) |
| Sessions and password changes | ✅ Done (2026-11-07): a credential version (`password_changed_at`) is compared in `PalUser::isEqualTo`, so a password change or admin reset revokes every **other** session on its next request; the session that performs a self-change is kept valid (MeController refreshes its token). `/api/me/password` now rate-limits (shared username limiter) and audits (`USER_PASSWORD_CHANGE_FAILED`) a wrong current password. Covered by `PalUserEqualityTest` + a `LocalSignInTest` case | — |
| Username timing difference (existing account does extra DB and audit writes), not measured | Low | ⛔ Measure; pad to a minimum duration if significant |
| `GET /auth/methods` creates a DB session for each cookieless request | Low | ✅ Done (2026-11-07): `AuthReadRateLimitSubscriber` applies a dedicated per-IP `auth_read` limiter (60/min) to `GET /auth/methods` and `/auth/login`, returning 429 before a session is created. Unit-tested (`AuthReadRateLimitSubscriberTest`). Correct client IPs still depend on `TRUSTED_PROXIES`; nginx `limit_req` remains a complementary front-line option |
| Bootstrap password handling | ✅ Done (2026-11-08): the bootstrap password is set in one audited transaction (`LocalAccountService::setBootstrapPassword` records `USER_PASSWORD_CHANGED`; `BootstrapPasswordTest`), and temporary (must-change) passwords now **expire** after `PAL_TEMP_PASSWORD_MAX_AGE_HOURS` (default **0 = disabled**, so an upgrade introduces no lockout risk; operators opt in). A correct but expired temporary password is refused at sign-in with `403 password_expired` (audited `USER_SIGN_IN_FAILED` / reason `temporary_password_expired`, never recorded as a success). Recovery: an administrator reset or a re-run of `pal:users:bootstrap-admin` stamps a fresh `password_changed_at` and restarts the clock. Covered by `TemporaryPasswordExpiryTest` (pure predicate) and three `LocalSignInTest` cases | — |
| Dev-only npm advisories: 12 moderate through `@vue/test-utils` and ESLint (`glob`, `minimatch`); none high or critical (a critical `cross-spawn` advisory, Windows-only and dev-only, was fixed by `npm audit fix` on 2026-12-06); production dependencies clean | Low | Upgrade when non-breaking fixes ship; CI fails on high and above |
| IAM UI differs from the repository standard: role-based only, with read-only effective permissions. No per-user module × action grants, Grant All / Clear All, or rotated CSRF token (CSRF is session-scoped) | Medium | 🟡 Owner decision. Recommended: keep role-only RBAC, which preserves separation of duties and the server-side model |
| Free single Web Service on a shared database (DEPLOYMENT 12.3): files wiped on spin-down, no worker, shared DB role | Medium | 🟡 Owner's choice for the demo. Missing files are reported and block release. Never use for real documents |
| Unreferenced blobs can remain after a failed DB write (store-then-insert) | Info | ✅ `pal:storage:gc` (2026-11-07) reclaims on-disk orphans (no `stored_file` row) and abandoned `.incoming-*` temporaries; dry-run by default, `--delete` to act, `--older-than` age guard. Never touches a recorded blob (`StorageGarbageCollector` + test) |
| App user can delete blobs at the filesystem level (code never does except `pal:storage:gc`) | Low | Operator control: deny delete on the blob directory where the storage supports it (SECURITY.md §5). Where delete is denied, `pal:storage:gc --delete` reports the blobs it could not remove; run it as an operator with delete rights |

## Security (from the Phase 1 audit)
| Item | Severity | Status / action |
|---|---|---|
| Sysadmin could self-grant document authority (M2) | Medium | 🟡 Self-grant now refused (403 `self_grant_forbidden`, audited). Collusion between two admins is still possible. **Decision D20:** separate permission or second approver for document-role mappings |
| Junk callbacks could flood the audit trail (M1) | Medium | ✅ Callback rate-limited; only failures with a real pending sign-in are audited |
| Client IP spoofable with `TRUSTED_PROXIES=private_ranges` (L1) | Low | ✅ Done (2026-12-06, decision #34): the image no longer defaults to `private_ranges`; the `web` role exits 64 until `TRUSTED_PROXIES` is set, and CI asserts that. Guidance and env examples use exact proxy IPs plus an overwriting `X-Forwarded-For`. **Residual:** Render keeps `private_ranges` (set explicitly in `render.yaml`) because its proxy IPs are not fixed. The separate Symfony defect that let IPv4-mapped/6to4/Teredo/NAT64 client addresses count as `private_ranges` proxies is fixed by the 7.4.23 upgrade (see Dependency advisories) |
| Every account that can sign in becomes a Reader (L3) | Low | 🟡 Documented as mandatory: Entra "Assignment required = Yes". Optional: require a PAL-users group in code (Phase 2) |
| Single-role deployments (Render, local) are tamper-evident only (L4) | Low | 🟡 Documented. Use separate owner/app roles in production |
| Base images pinned by tag, not digest (L5) | Low | ⛔ Pin digests in the registry mirror; add Renovate |
| SIEM copy of an audit event is logged before commit (I1) | Info | ✅ Done (2026-11-07): the SIEM forward is buffered during the transaction and emitted after commit (`AuditForwardFlushSubscriber` on kernel/console/worker terminate), forwarding only events actually present in `audit_event` — so a rolled-back event is never forwarded. `AuditForwardTest` covers both cases. |
| Client-supplied `X-Request-Id` lands in audit `correlation_id` (I2) | Info | ✅ Done (2026-11-07): `RequestIdSubscriber` honours an upstream `X-Request-Id` only from a trusted proxy (`isFromTrustedProxy()`); direct clients get a fresh ID. `RequestIdSubscriberTest` covers both. |
| Revocation latency up to the sync interval or session limits (I7) | Info | Documented; inherent to the BFF design |
| Large-group role mapping syncs synchronously and may time out (I8) | Info | ✅ Done (2026-11-08): adding a mapping dispatches `SyncDirectoryGroup` to the `async` transport (consumed by the existing `messenger:consume async` worker), so a large group's initial membership pull runs off-request. The handler is idempotent and, on a Graph failure, records `sync_error` and defers to the 15-min scheduled sync (mirrors `syncAll`). **Exception:** mapping a group to a *document-authority* role still syncs membership synchronously first — the separation-of-duties self-grant check requires fresh membership before the grant, so that one path cannot be deferred. Covered by two `ApiAuthorizationTest` cases |
| GitHub Pages serves the `pal/` source publicly (I9) | Info | No secrets committed. Moves to a private repo at handover |

## Dependency advisories

**2026-11-28:** CI failed at the audit step on 13 Symfony advisories published 2026-11-25 (7 packages). Resolved by upgrading Symfony to **7.4.24–7.4.25** (plus doctrine/dbal 4.6.0, monolog 3.13.0); `composer audit` clean, backend 305 tests, PHPStan, Deptrac clean. Exposure, checked against PAL's configuration:

| Advisory | Was PAL exposed? |
|---|---|
| Trailing-slash and scheme redirects send `//…` paths to another host (CVE-2026-133745) | **Possibly**: Symfony's automatic trailing-slash redirects apply to PAL's GET routes. Fixed by the upgrade |
| Unanimous access-decision strategy (CVE-2026-133753) | No: default (affirmative) strategy |
| Login redirect to another host with a session cookie domain (CVE-2026-134790) | No: no `cookie_domain` set; post-sign-in redirects are also validated by PAL's own `ReturnToValidator` |
| Remember-me tokens after logout (CVE-2026-133759) | No: remember-me is not used |
| Scoped/caching HTTP clients leak credentials; `CachingHttpClient` sharing; `NoPrivateNetworkHttpClient` credential and option issues (CVE-2026-133747, -133750, -133757, -133758) | No: no scoped or caching clients and no `NoPrivateNetworkHttpClient` |
| Exception dumps / proxy header in HTTP workers under the CLI SAPI (CVE-2026-133762, -134792) | No: PAL serves HTTP through PHP-FPM, not CLI workers |
| Inline fragments and forwarded headers (CVE-2026-133743) | No: fragments/ESI are not enabled |
| UrlGenerator host issues (CVE-2026-133746, -133754) | No: no route has a `host` requirement; `TRUSTED_HOSTS` required |

**2026-11-10:** `composer audit` reported 15 Symfony advisories (published 2026-11-04) across 10 packages. Every PAL CI run from then on failed at the audit step, which also skipped PHPStan, Deptrac and PHPUnit in CI. Fixed by `composer update 'symfony/*' --with-dependencies` within the existing `7.4.*` constraints (7.4.21 → **7.4.23**; contracts 3.7 → 3.8; `symfony/flex` 2.11 → 2.12 with its constraint bumped to `^2.12` by `bump-after-update`). `composer audit` is now clean. Exposure before the upgrade, assessed against PAL's code and config:

| Advisory | Package | Was PAL exposed? |
|---|---|---|
| `private_ranges` trusts IPv4-mapped / 6to4 / Teredo / NAT64 clients as proxies (GHSA-xg2q-4rrq-657q) | framework-bundle, http-foundation | **Yes, where `private_ranges` is used** (then the image default — removed 2026-12-06, decision #34 — and Render) and the container is reachable over IPv6: a client could spoof the IP used for rate limits, logs and audit `client_ip`. Not reachable with an exact `TRUSTED_PROXIES` IP. No host or scheme impact (`X-Forwarded-Host` is not trusted; `TRUSTED_HOSTS` is set) |
| Generated URLs can point to a client-chosen host (GHSA-5mx8-mwrp-5693) | http-foundation | Mitigated: `TRUSTED_HOSTS` is required by the `web` role and `X-Forwarded-Host` is not trusted; OIDC redirect URI comes from `PAL_BASE_URL` |
| HEAD bypasses `methods` in access_control (CVE-2026-118514) | http-foundation | Negligible: the only `methods` rule makes `GET /api/branding` public (public data). Every other rule is method-independent |
| Path rules in front of PHP bypassed via script name + path (GHSA-3h27-hjv7-fqjx) | http-foundation | No: nginx does no path-based access control before PHP and pins `SCRIPT_NAME` to `/index.php`; `/index.php/...` falls to the SPA location, not PHP |
| Inline fragments trust forwarded headers (CVE-2026-123339) | http-kernel | No: fragments/ESI/SSI are not enabled |
| Host placeholders match the start of the path (CVE-2026-118516) | routing | No: no route uses a `host` requirement |
| ScopingHttpClient credential leak (CVE-2026-121971) | http-client | No: no scoped clients; OIDC and Graph clients use the default client with `max_redirects: 0` |
| NoPrivateNetworkHttpClient DNS-rebinding (CVE-2026-123119) | http-client | No: not used (outbound targets are fixed Entra/Graph endpoints) |
| X509 authenticator DN parsing (CVE-2026-118513) | security-http | No: no X.509 authenticator |
| Programmatic logins skip `checkPostAuth()` (CVE-2026-123746) | security-http | No: no `Security::login()` calls and no custom user checker |
| Ip constraint public/private accepts mapped IPv6 (CVE-2026-123125) | validator | No: the `Ip` constraint is not used |
| XmlUtils XXE (CVE-2026-123824) | config | No: configuration is YAML/PHP only; no XML is parsed from users |
| Path treats `scheme://` prefixes as roots | filesystem | No: `Path` is not used by PAL code |
| YAML parser exponential time (CVE-2026-123792) | yaml | No: YAML is parsed only from trusted repo config, never from requests |

Verified locally (PHP 8.5.10, PostgreSQL `pal_test`): PHPUnit 269 tests OK, PHPStan (src at max, tests at level 6) clean, Deptrac 0 violations, `lint:container` dev and prod OK. Three test-only PHPStan findings that the failing audit had been hiding in CI were fixed in the same change.

| Open item | Impact | Suggested action |
|---|---|---|
| Frontend ESLint failed in CI (`@typescript-eslint/no-unnecessary-type-assertion` in `RichTextEditor.vue`, since the native editor change) | PAL CI was red on the frontend job, which also skipped the container job (Trivy) | ✅ Done (2026-11-10): removed the redundant cast in `withoutCellLayout()`; lint, vue-tsc and 74 frontend tests pass on a clean `npm ci` |
| No automated dependency updates | Advisories are noticed only when CI fails | Add Renovate/Dependabot (already listed under L5 / SECURITY.md §1) |

## Product and UX gaps
| Item | Impact | Action |
|---|---|---|
| Editor scope: no callouts, cross-references or section numbering; no PDF rendition. Revision comparison ✅ (decision #28) and images ✅ (decision #29) done 2026-11-11 | Authors needing images still attach a file | Remaining ADR-0009 Phase 3 items |
| Soft checkout | ✅ **Done (2026-11-10):** while someone types in a draft, PAL records them as its editor (heartbeat at most once a minute, lapses after 150 s, released on leaving the page); other editors see "X has been editing this draft since …". Advisory by design: saves are still protected by the row version, so concurrent edits are never silently overwritten | — |
| Template version history | ✅ **Done (2026-11-11, decision #27):** every content change is an immutable numbered version (DB trigger refuses edits and deletes); administrators list, view and restore versions (restoring saves a new version); each document records and shows the template version it started from | — |
| Editor UI audit leftovers | ✅ **Fixed (2026-11-10):** editor headings render as `<h3>`–`<h6>` (with `data-level` so copy/paste keeps levels); roving-tabindex toolbars; autosave refuses to guess a row version after a failed reload and says so; the sticky toolbar no longer slides under the app header | — |
| Soft checkout limits (accepted for v1) | Only typing claims a draft (opening or reading it does not); the "someone else is editing" banner refreshes on reload or on your next keystroke, so it can briefly outlive the other person's session; the same person in two tabs is not warned | Revisit if users report confusion |
| Images: container build with `gd`/`exif` not run locally (no Docker) | The image sanitizer returns 503 `image_processing_unavailable` if GD is missing, so images would be refused rather than stored unsanitized | Build the image once and upload a JPEG; CI now installs `gd` and `exif` |
| Editor bundle is ~140 KB gzipped | Slower first open of a draft on slow links | Loaded only when editing; acceptable for v1 |
| ~~No warning before idle session expiry (WCAG 2.2.1)~~ | — | ✅ **Done (2026-11-28):** `SessionTimeoutWarning.vue`, see "Done: High-priority fixes" |
| Periodic review: no email reminders, no cooldown | Owners must look at the dashboard; repeated confirmations each add a review row and an audit event (owner/author only, so noise rather than abuse) | Reminders with notifications (R21); add a cooldown if the trail gets noisy |
| Revision page: breadcrumb skips the document level | The trail reads Library / Revision; the document is linked from the page header instead | Allow a dynamic breadcrumb parent in route meta |
| Session warning and as-of filter not tested with VoiceOver/Safari or in a real browser | The dialog uses `aria-labelledby`/`aria-describedby` and focus moves to it; behaviour with assistive tech is unverified | Manual screen-reader pass before go-live (with the R15 axe run) |
| Past approvers can read the superseded revision they approved | Same rule as download and compare (work-in-progress access includes past workflow assignees) | Accepted as the record-keeping rule; revisit if approvers should lose access after release |
| Retiring a document (disposition other than `ACTIVE`) is not built yet | When it is, it must also close the publication's `visible_period`; otherwise the revision page and download would keep treating the last version as current | Part of the Phase 5 publication work |
| Branding not yet in print/PDF output (repo branding standard) | Standard incomplete until reports exist | Add with reports/print styles (Phase 6). The "printed output" claim was removed from the UI |
| Breadcrumbs (repo UI standard) | Not added in Phase 2 (the library has a filter toggle; no breadcrumbs anywhere) | Add with categories (Phase 3) |
| Custom confirm dialog with `aria-labelledby` (Quasar's plugin dialog has no accessible name) | Screen readers announce an unnamed dialog | Not built in Phase 2; build a `ConfirmDialog` component (Phase 3) |
| Brief branding flash before the organisation's name and logo load | Cosmetic | Inline branding in the HTML response, or show a skeleton |

## Configuration and operations
| Item | Impact | Action |
|---|---|---|
| ClamAV memory and plan sizing not measured (~1.5 GB for signatures per compose/render comments; Render plan `2c-4g`) | Under-sized hosts OOM-kill clamd; uploads then fail closed (503 `scanner_unavailable`) | Measure clamd RSS during a signature reload; size hosts and the Render plan from that |
| Upload limit coupling: `PAL_MAX_UPLOAD_BYTES` must stay ≤ clamd `StreamMaxLength` (default 25 MiB per the repo's comments) and ≤ PHP `upload_max_filesize` (50M) / nginx 52m | Above clamd's limit, scans fail and uploads are refused; above PHP's, PHP rejects first (413) | `deploy/pal.env.example` and `render.yaml` set 26214400 (25 MiB) to stay within it; the app default is 52428800 (`backend/.env.example`), which a deployment without an override inherits. Raise clamd's limit before raising the app limit |
| Blob verification / garbage-collection command | ✅ **Done (2026-11-07):** `pal:storage:verify` (exists + SHA-256, used by DISASTER_RECOVERY §4 step 8a) and `pal:storage:gc` (reclaims on-disk orphans + stale `.incoming-*`, dry-run default, `--delete`/`--older-than`). Both backend-agnostic/filesystem, unit-tested against the real store | Follow-ups: disk-usage visibility now covered by `pal:storage:unattached` (read-only report + `--fail-over-bytes` for alerting); actual never-attached-upload reclamation still needs a retention-policy decision |
| S3-compatible blob backend | Only filesystem/NAS today | Phase 6 (PHASE2_PLAN.md) |
| `PAL_DEFAULT_TIMEZONE` is only a fallback; the stored setting has no admin UI | Changing the org timezone needs SQL | Add an admin setting (Phase 5, with scheduling) |
| Audit anchors need a write-once mount; Compose has none (read-only FS) | `--anchor` fails in default Compose | Mount a WORM/append-only share at `PAL_AUDIT_ANCHOR_DIR`. `pal:audit:verify` does not yet compare against anchors automatically |
| Scheduler state and rate-limit counters are per container (tmpfs) | Limits per replica; schedule state resets on restart | Shared cache pool (DBAL) if running more than one replica |
| `Version20261026000001::down()` drops the audit table | Data loss if run on real data | Never run down-migrations in production (documented) |
| OpenTelemetry tracing (Phase 1 plan) | Logs only, no traces | Add with Phase 6 observability |
| Secrets via files | 🟡 ✅ `*_FILE` support added (2026-11-07): the entrypoint reads `APP_SECRET`, `DATABASE_URL`, `DATABASE_URL_MIGRATIONS`, `OIDC_CLIENT_SECRET`, `OIDC_CLIENT_KEY_PASSPHRASE` and `PAL_BOOTSTRAP_LOCAL_ADMIN_PASSWORD` from a `<NAME>_FILE` path (Docker/K8s secrets, Vault/CSI mounts), trailing newline stripped, erroring if both forms are set. Passphrase-protected private keys are now supported: `OIDC_CLIENT_KEY_PASSPHRASE` (optional, default empty) decrypts an encrypted `OIDC_CLIENT_KEY_PATH` when building the certificate assertion (`ClientCredentials`; `ClientCredentialsTest`) | ✅ Done |
| No managed/workload identity for the Entra credential and no token-based DB auth | Certificate and DB passwords must be managed and rotated | Evaluate Azure workload identity federation / IAM DB auth if a cloud target is chosen |
| Database TLS not configured in-app | Two connections (Doctrine + sessions) rely on `PGSSLMODE`/`PGSSLROOTCERT` | 🟡 **Documented (2026-11-08):** [DEPLOYMENT.md §4.4](docs/DEPLOYMENT.md#44-database-tls) gives the `sslmode=verify-full` + `sslrootcert` config for both connections (they share `DATABASE_URL`) via DSN or `PGSSL*`, plus a `pg_stat_ssl` verification query. **Still open:** end-to-end test against a TLS-enabled server (needs staging with TLS Postgres) |
| Readiness detects pending migrations and an unwritable blob directory; newer-schema detection added, scanner status still not surfaced | ✅ **Newer-schema done (2026-11-08):** `/health/ready` adds a `schema_version` check (`getExecutedUnavailableMigrations`) that fails when the DB has executed a migration this image lacks, so an older image against a newer schema now reports `not_ready` (503) instead of `ready` — a lingering old replica during a rolling deploy is pulled from rotation. `HealthTest` covers the fail path. **Still open:** uploads can fail while the app reports ready (ClamAV is intentionally not part of readiness; consider a non-blocking scanner status) |
| Cache volumes hide the build-time warmed cache; OIDC discovery/JWKS cache per container | Slower first request after start | Warm cache at start, or move cache.app to a shared pool |
| Offline/enclave builds need package mirror build args (Alpine, npm, Composer) | Air-gapped builds need Dockerfile edits | Add build args for package sources |
| Fully disconnected (air-gapped) operation: local accounts now allow sign-in without Entra, but OIDC still assumes Entra (issuer shape, `tid`/`oid`, Graph) and there is no group sync | Enclave users must be managed one by one in PAL; no other IdP | Generalise the OIDC validator and add an LDAP/AD directory adapter if required. ClamAV signatures need an offline mirror (AIRGAPPED.md §8.5) |
| Image does not use a FIPS-validated crypto module | Matters for Azure Government / GovCloud | Use a FIPS base image if a Gov target is chosen |
| `admin.workflows` sits with System Administrator | May conflict with SoD once workflows exist | Revisit in Phase 4 (decision) |

## Decisions still open
| ID | Decision | Recommendation |
|---|---|---|
| D10 | RPO/RTO (provisional 15 min / 4 h) | IT confirms before Phase 7 |
| D14 / D15 | In-browser Office editing; real-time co-authoring | Defer to Phase 9 |
| D16 | Graph read-only consent | Entra admin grants it (certificate credential) |
| D17 | Sentinel collector and uptime monitor | SOC confirms |
| D19 | Confluence inventory | Needed before Phase 6b |
| ✅ #27 | Templates keep full version history | Done 2026-11-11 (backend, API, history panel, document-page origin line). Templates are still administrator-controlled rather than approved like documents; revisit only if auditors require template approval |
| D20 | Second control on document-role mappings | Separate permission (`admin.roles.document`) held by a different group |
| — | Record the "no CUI" constraint formally | Add to requirements and the decision log |
