# AEGIS GRC — Technical Debt, Limitations & Future Enhancements

This document is the engineering team's working register of **technical debt**,
**known limitations**, and **prioritized future enhancements** for the AEGIS GRC
platform. It is grounded in the actual code — every item cites a file (and line
numbers where useful).

It is a **companion to [`MODERNIZATION.md`](./MODERNIZATION.md)**, the durable
record of the 12-agent modernization audit (180 findings, fixes shipped in PR
#345 / #346 / #347). Where MODERNIZATION.md already adjudicated an item — as a
shipped fix (its §3), a verified false-positive / by-design decision (its §4), or
a backlog entry (its §5) — this document **references that decision rather than
re-litigating it**. New material here is the debt and rough edges that the
modernization pass either deferred, left implicit, or did not enumerate as a
register.

> **How to read priority.** P1 = address soon (correctness, scale, or
> operational risk that will bite under growth). P2 = address opportunistically
> (maintainability, consistency, mild risk). P3 = cosmetic / nice-to-have.
> None of the items below are security-critical — that surface was swept clean in
> MODERNIZATION.md §6a (zero SQLi, clean CSRF/auth/upload/redirect coverage).

---

## 1. Codebase debt-marker scan

A direct scan for the conventional debt markers (`TODO`, `FIXME`, `HACK`, `XXX`,
`@deprecated`, `BUG:`) across `controllers/`, `src/`, `views/`, and `scripts/`
returns **no code-level debt comments**. The only `XXXX-XXXX` hits are the MFA
backup-code *format* string (`controllers/AuthController.php:442,487`,
`views/auth/mfa_verify.php:81`), not debt markers.

This is a genuinely positive signal: the team does not leave loose `TODO`s in the
tree. The consequence is that the debt in this codebase is **architectural and
implicit**, not annotated — which is exactly why this register exists. The items
below were found by reading the code, not by grepping for markers.

The `legacy` / `fallback` mentions that *do* appear in `src/` are deliberate
backward-compatibility code paths (key derivation fallbacks, API-key hash
upgrades), documented in §2 and §3 below — they are managed compatibility, not
unmanaged debt.

---

## 2. Technical Debt Register

| # | Item | Location | Impact | Suggested remediation | Priority |
|---|------|----------|--------|----------------------|----------|
| TD-1 | **Reassessed + slimmed (Phase 26) — the `index.php` runtime schema block is version-gated, NOT per-request.** The block is gated by a `schema_runtime_state` table: it runs the full reconciliation once per `RUNTIME_SCHEMA_VERSION` and records the version at the **end** (fail-safe), so in steady state every request does just **one indexed SELECT** and skips the block entirely. It is a deliberate **self-heal safety net**, not per-request bloat — the earlier "runs on every request" framing was inaccurate. Phase 26 removed the block's **dead-module resurrections**: it was re-`CREATE`ing `account_reviews`/`account_review_items` and `ALTER`ing `change_requests`, all **dropped by migration 032** (removed modules, no controller/route/view). `schema.full.sql` also had `account_reviews` wrongly re-added in Phase 22; that was removed too. A fresh migrations-only install correctly does **not** contain these tables. | The runtime block in `index.php` (`if ($__runMigrations) { … }`), gated by the `schema_runtime_state` table. | No per-request cost of note (one indexed SELECT in steady state). Residual: redundant-but-harmless self-heal DDL for **live** tables (all also created by `database/schema.sql` + `database/migrations/`) plus data seeds/backfills — a drift surface, now **CI-guarded by `scripts/verify_fresh_schema.php`** (Phase 25). | Optional future cleanup: drop the live-table `CREATE`/`ALTER` self-heal once confident every deploy runs `install.php` (migrations). Low priority — the block is a safety net, not a defect. | **P3** |
| TD-2 | **RESOLVED — per-request `active_sessions` UPSERT now throttled.** The write is gated on a session-stored timestamp (`ACTIVE_SESSION_WRITE_INTERVAL = 60s`), so an authenticated session writes `last_seen_at` at most once per minute instead of on every request. Session validity/revocation are governed by `users.sessions_revoked_at` in `Auth::requireAuth`, not this row, so throttling can't affect auth. Verified against live Postgres (last_seen_at frozen across 4 requests over 5s; one row). | `index.php` (active-session tracking block). | n/a — closed. | n/a | **DONE** |
| TD-3 | **Linear dynamic-route matching.** Dynamic routes are matched by iterating every pattern and running `preg_match` until one hits. | `index.php` lines **1211–1218** (`foreach ($dynamicRoutes[$method] ?? [] as $pattern => …) { if (preg_match(...)) … }`). | O(n) regex evaluations per unmatched/late-matched request across a 407-route app. Currently fine at this scale; degrades as routes grow and inflates 404 cost (every miss runs the full loop). | Acceptable for now. If route count keeps growing, bucket dynamic routes by first path segment, or compile a single combined regex with named groups. Document as a deliberate simplicity tradeoff until then. | **P3** |
| TD-4 | **RESOLVED (Phase 31) — schema collapsed to two authoritative sources.** Migration **039** promoted the last 6 runtime-only columns (`risks.treatment_plan/treatment_status/due_date`, `vendor_assessments.overall_score/risk_rating/next_assessment_date`) into `database/migrations/` + `database/schema.sql` + `schema.full.sql`. A schema diff proves a fresh `install.php` (schema.sql + migrations) and the schema after the `index.php` runtime block runs are now **identical** — the runtime block is no longer a schema source. | `database/schema.sql` + `database/migrations/` (39 files, latest `039_promote_runtime_columns.sql`) are the two sources; the `index.php` block is a redundant self-heal mirror (TD-1). | CLAUDE.md rule #3 holds: `schema.sql` reflects the combined migrations, and `scripts/verify_fresh_schema.php` CI-asserts fresh-install completeness (incl. the 6 promoted columns). | Done. Physically deleting the redundant runtime mirror is optional cosmetics (TD-1). | **DONE** |
| TD-5 | **ADDRESSED for the high-cardinality lists — shared pagination helper added.** New `src/Pagination.php` (`build()` → LIMIT/OFFSET window from a COUNT + `?page=`; `render()` → filter-preserving, CSP-safe `<a>` controls + "Showing X–Y of Z"). Applied to the **risk register**, **issue tracker**, **vendor**, **asset inventory**, **audit**, **threat register** and **POA&M** lists (COUNT on the same WHERE, then `LIMIT ? OFFSET ?`); the **activity/audit log** was already paginated (`AdminController`). The IAM user list stays client-side by design (KL-1). Browser-verified: correct page windows, last-page handling, and filters preserved across pages (`/risk?status=open&page=2`). | `src/Pagination.php`; `RiskController::index` + `views/risk/index.php`; `IssueController::index` + `views/issue/index.php`; pagination styles in `app.css`. | The two largest growth-unbounded user lists now fetch/render one 25-row page instead of every row. | Remaining list pages still `fetchAll` unbounded but are lower-cardinality (compliance controls are grouped per-package/bounded; evidence/incidents are not standalone flat lists). Apply the same 3-line pattern to any that grow. Consider keyset pagination if deep offsets become hot. | **P3** (core lists done) |
| TD-6 | **Query/result caching — PARTIALLY ADDRESSED.** A `src/Cache.php` TTL cache now exists (APCu-backed, tenant-namespaced, graceful pass-through when APCu is absent) and is applied to the heaviest org-wide read-only aggregates: the main dashboard stat counts / risk-distribution / compliance-by-package, and every custom-dashboard widget. Short TTL (`Cache::DEFAULT_TTL = 30s`) is used in place of explicit write-invalidation, so staleness is bounded with no busting logic. Per-user dashboard queries (pending approvals/questionnaires, alerts) are deliberately left uncached to avoid cross-user leakage under a tenant-only key. | `src/Cache.php`; `controllers/DashboardController.php`, `controllers/CustomDashboardController.php`. Remaining uncached: report aggregations, compliance %, and other list/aggregate controllers. | Most-visited aggregate pages now reuse results within the TTL window; the rest still recompute every load. | **(2) DONE** — `src/Cache.php` now has a pluggable backend: **Redis** (opt-in via `REDIS_URL` + the optional phpredis extension; a SHARED store, correct across multiple instances) → **APCu** (single node) → **pass-through**. No Composer dependency added. Redis selection + graceful fallback are unit-tested; the live-Redis path needs a Redis server to exercise. **(1) DONE** — caching extended to the compliance-rollup page (`ComplianceController::index`) and the executive report (`ReportController::executive`, ~13 aggregate round-trips cached as one block), alongside the dashboard/metrics/custom-dashboard paths already cached. Remaining: (3) targeted `Cache::forget()` where freshness must beat the 30s window. | **P3** |
| TD-7 | **ADDRESSED — rate limiting uses a shared Redis counter when configured.** `Security::checkRateLimit()` now takes a Redis fast-path (atomic `INCR` + window TTL + lockout flag) via the `Cache` shared-counter primitives, mirroring the DB semantics exactly (allow `login_attempts` per `window_seconds`, then lock out for `lockout_seconds`). APCu is deliberately NOT used here (a per-node counter would weaken cross-instance brute-force protection), so without Redis it falls through to the authoritative `rate_limits` DB store — unchanged. | `src/Security.php` `checkRateLimit()`/`resetRateLimit()`; `src/Cache.php` counter primitives. | DB-store hot-row contention is removed when Redis is configured; single-instance deploys keep the zero-dependency DB path. | Verified against live Postgres that the DB fallback still enforces (correct password blocked while locked; reset restores login). The live-Redis path needs a Redis server to exercise. | **P3** (residual is Redis runtime verification) |
| TD-8 | **Documentation drift: README says SSO is "not yet live," but the OIDC flow is fully implemented and wired.** | `README.md:894` ("SSO (SAML2/OIDC) not yet live … placeholder controller … not implemented") vs. `src/SSO.php` (full OIDC client: `config()`, `discovery()`, `authorizationUrl()`, `handleCallback()`, `provisionUser()`) and `controllers/SSOController.php` (live `login()`/`callback()` with state validation, MFA hand-off, open-redirect-guarded post-login redirect, settings CRUD). | A new engineer reading the README will wrongly believe SSO is a stub and may rebuild or distrust working code. Note also: the implementation is **OIDC/OAuth2**, not SAML2 — the README conflates the two. | Update `README.md:894` to reflect that OIDC SSO is implemented and operational (provisioning, role mapping, MFA hand-off), and clarify that **SAML2 specifically** is not implemented (only OIDC is). | **P1** (cheap, high-confusion) |
| TD-9 | **RESOLVED — failed email sends are queued and retried.** A failed immediate send in `Mailer::sendFromSettings` is now enqueued into a new `email_queue` table (instead of being dropped); `scripts/drain_email_queue.php` retries due rows with exponential back-off (2,4,8,…,60 min, capped) and marks a row `failed` after `max_attempts`. The happy path still sends immediately, so latency-sensitive mail (password reset, MFA) is unaffected. Provisioned as the `aegis-cron-email` Render cron (every 5 min). | `src/Mailer.php` (`smtpConfig`/`queue`/`sendFromSettings`); `scripts/drain_email_queue.php`; `email_queue` table in `install.php` + `schema.sql` + `schema.full.sql`; `render.yaml`. | Transient SMTP failures no longer silently lose review reminders / attestation campaigns / notifications. | Verified against live Postgres: a failed send enqueues; the drainer retries with back-off (attempts++, next_attempt_at advanced) and gives up to `failed` after `max_attempts`. | **DONE** |
| TD-10 | **ADDRESSED — background cron provisioned in the deploy manifest.** `render.yaml` now defines five `cron` services (notifications hourly, webhooks per-minute, reports hourly, workflows every 15 min, metrics daily), each running the matching CLI script via `dockerCommand` on the same image + database. Shared secrets that must match the web process (JWT_SECRET via `fromService`; APP_ENCRYPTION_KEY / AUDIT_HMAC_KEY / SMTP_* via a new `aegis-secrets` env-var group) are wired so settings decryption and the audit-HMAC chain stay consistent across processes. | `render.yaml` (web + 5 cron + `aegis-secrets` group). | Scheduled jobs now run on the Render deployment instead of silently never firing. | **Operator actions remaining (can't be verified from the repo):** (1) Render `cron` requires a **paid** plan — services are set to `starter`; review cost or consolidate jobs. (2) Populate the `aegis-secrets` group once in the dashboard. (3) The per-minute webhook cron cold-starts a container each run — fine for low volume; swap to a long-running worker if webhook latency/volume warrants. Could not deploy-test against Render from this environment; YAML structure validated locally. | **P3** (residual is operator/cost decisions) |
| TD-11 | **Category/status colour tokenization — LARGELY ADDRESSED.** Two passes shipped: (1) defined 34 CSS tokens that views referenced via `var(--x)` but were defined nowhere (a latent theming bug — e.g. `var(--moderate)` with no fallback was invalid and dropped); (2) replaced 313 literal hex colours across 48 views with `var(--token)` using an exact-value map, so light mode is pixel-identical and dark mode now themes them. New tokens (`--high`, `--gold`, `--neutral-*`, `--moderate`, …) added with light+dark values. Verified in a real browser (light+dark) — see below. | `public/css/app.css` (token defs); 48 swept views. | Brand-accent / dark-mode theming now reaches the converted category/status colours; they live in one place. | **Intentional residual:** hex inside `<script>`, SVG `fill=`/`stroke=`, and PHP colour maps that feed Chart.js (e.g. `kri/view.php $ragColor`) are left as literal hex on purpose — a CSS `var()` string can't be parsed by JS/Chart.js or applied as an SVG presentation attribute, so converting them would break charts/SVG. These are correctly NOT tokenizable. | **P4** (residual is by-design) |
| TD-12 | **Backward-compat key-derivation and hash fallbacks** (managed debt, not unmanaged). Settings-encryption falls back to a `JWT_SECRET`-derived legacy key for decrypt; API keys silently upgrade from plain SHA-256 to HMAC on first use. | `src/Security.php`: `decryptSetting()` legacy-key fallback (lines 222–228, 245–248); `validateApiKey()` legacy-hash path + in-place upgrade (lines 272–286). | These paths are correct and intentional, but they're permanent compatibility surface that must be carried until all legacy ciphertexts/keys are confirmed rotated. They add branches to security-sensitive code. | Once a deployment confirms all settings are re-encrypted under `APP_ENCRYPTION_KEY` and all API keys have been used at least once (upgraded to HMAC), schedule removal of the legacy branches. Track with a migration checklist; do not remove blindly. | **P3** |
| TD-13 | **RESOLVED — Bootstrap stylesheet vendored; app is now fully self-contained.** The last external asset (the Bootstrap CSS from jsdelivr) was vendored to `public/vendor/bootstrap/bootstrap.min.css` and `layout.php` repointed at the local copy. The vendored file is **byte-identical** to the CDN one (its SHA-384 matches the SRI hash that was already pinned in markup), so the change is provably zero visual difference — verified in a real browser (the stylesheet loads + parses into `document.styleSheets` under the strict CSP, no SRI/CSP rejection). With nothing left on jsdelivr, `cdn.jsdelivr.net` was dropped from `style-src`, so **no CSP directive carries an external origin**. `check_ui.php`'s external-host allowlist is now empty, failing CI if any CDN `<link>`/`<script>` is reintroduced. | `views/layout.php:8`; `public/vendor/bootstrap/bootstrap.min.css`; `src/Security.php` (`style-src`); `scripts/check_ui.php` (empty allowlist). | n/a — closed. | Optional future: tree-shake the vendored Bootstrap CSS to the ~handful of utility classes actually used (`.row`, `.col-*`, `.d-flex`, spacing), since the full file is 227 KB and only a subset is referenced. Cosmetic size win, not correctness. | **DONE** |

---

## 3. Known Limitations

These are **intentional design boundaries**, not bugs. They are documented so the
new team treats them as decisions, not omissions. Several are also recorded in
`README.md` "Known Limitations" and adjudicated in MODERNIZATION.md §4/§5; this
section consolidates and cross-references them.

### KL-1 — Admin user list has no server-side pagination *by design*
`AdminController::users()` (`controllers/AdminController.php:28`) loads all users
in one query. This is **deliberate**: the mandated two-pane IAM layout
(CLAUDE.md "User & Permission Management UI Standard") uses a scrollable list with
live **client-side** search, which needs the full set in the DOM. Server-side
pagination would regress that UX. (MODERNIZATION.md §5, "Deferred.") *Revisit only
at multi-thousand-user scale.* The broader unbounded-list pattern on **other**
pages is separate and is TD-5 above.

### KL-2 — Single-tenant deployment; RLS is the isolation mechanism, not WHERE clauses
AEGIS runs **single-tenant per deployment** (`README.md:895`). Tenant isolation is
enforced at the database layer by **Postgres Row-Level Security** (migration
`028_tenancy_rls.sql`) bound per-request via `setTenant()` GUC (`index.php:1170–
1187`), **not** by explicit `WHERE tenant_id` in queries — MODERNIZATION.md §4
verified that adding such clauses is redundant. In single-tenant mode the RLS
policy is permissive while the GUC matches the default tenant (`tenant_id`
DEFAULT 1), and the binding is guarded so a pre-migration DB cannot take down a
request. Multi-organization mode requires separate deployments.

### KL-3 — Audit-chain HMAC key has a single derived fallback *by design*
`Security::auditKey()` (`src/Security.php:256–262`) uses a dedicated
`AUDIT_HMAC_KEY` when set, otherwise derives from `JWT_SECRET` via a
**domain-separated** prefix (`aegis_audit_v1:`). The fallback is intentional and
documented: even unconfigured, the audit chain is **keyed (HMAC), not a forgeable
unkeyed hash**, and the derivation namespace separates it from JWT signing.
(MODERNIZATION.md §4 confirmed real key separation.) **Limitation:** without a
dedicated key in a secret store the DB role cannot read, true integrity
separation from `JWT_SECRET` is not achieved — set `AUDIT_HMAC_KEY` for the
strongest posture. The same single-derived-fallback shape exists for
settings-encryption (`_settingsKey()` → `APP_ENCRYPTION_KEY` else
`JWT_SECRET`-derived).

### KL-4 — Webhooks retry; email does not
Webhook delivery **does** implement durable retry — exponential back-off (2^attempts
minutes), giving up after 5 attempts (`scripts/dispatch_webhooks.php:6,84,112–119`).
Email (KL-3 of README / TD-9 here) does **not**. So the blanket README statement
that "missed triggers are not retried" (`README.md:892`) is true for email and
metric snapshots but **not** for webhooks. Both, however, depend on the external
cron of TD-10 actually being provisioned.

### KL-5 — Ephemeral local file storage; no horizontal scaling out of the box
Uploaded evidence is stored on the container's local filesystem; a redeploy wipes
it unless a persistent disk is mounted and `UPLOAD_PATH` points at it
(`README.md:882`). PHP file-based sessions + local file storage mean the app
**cannot run behind a load balancer with multiple replicas** without
session-sharing/shared-storage infrastructure (`README.md:883`). Note: a
`PgSessionHandler` exists (migration `030_php_sessions.sql`), which is the lever
to make sessions shareable — see FE-3.

### KL-6 — PostgreSQL only
The data layer uses Postgres-specific SQL (schemas, `SERIAL`, `ON CONFLICT`,
RLS). MySQL/MariaDB/SQLite are unsupported (`README.md:885`). This is foundational
and not intended to change.

### KL-7 — SSO is OIDC/OAuth2 only (not SAML2); AI Advisor and SMTP are config-gated
Despite the "SAML2/OIDC" label in the README, the implemented flow is **OIDC**
(`src/SSO.php`, `controllers/SSOController.php` — see TD-8). **SAML2 is not
implemented.** Separately, the AI Advisor requires an Anthropic API key
(`README.md:896`) and all email requires working SMTP config (`README.md:893`) —
without each, the respective feature is inactive.

### KL-8 — Export format and PDF-import constraints
XLSX export uses the **Excel 2003 SpreadsheetML (`.xls`)** format to avoid a
ZipArchive dependency — no modern OOXML tables/charts (`README.md:902`). PDF
*import* depends on the `pdftotext` binary and the PDF's embedded text layer;
scanned PDFs without OCR extract poorly and fall back to a single placeholder
control (`README.md:903,981`).

### KL-9 — No pre-loaded compliance frameworks
The platform ships with **no** standards; all compliance content is imported
(JSON/CSV/XLSX) or entered manually (`README.md:891`).

### KL-10 — CSP keeps `style-src 'unsafe-inline'`
Intentional — the app relies on inline styles throughout; removing it is a large
out-of-scope refactor (MODERNIZATION.md §4). All other CSP/XSS/CSRF rules from
CLAUDE.md §1 are enforced and verified clean (MODERNIZATION.md §6a).

---

## 4. Future Enhancement Recommendations (prioritized)

Ordered by recommended sequencing. Each is phrased as an outcome, with the debt/
limitation items it resolves.

### Priority 1 — operational correctness & scale foundations

- **FE-1 · Provision background scheduling in the deploy manifest.** Add cron/
  worker services to `render.yaml` for each `scripts/*` job (notifications,
  webhook dispatch, scheduled reports, workflows, metric snapshots). *Resolves
  TD-10; unblocks the email queue (TD-9) and webhook retry (KL-4) from actually
  draining.* This is the single highest-leverage operational fix — without it,
  time-based GRC features silently don't run.

- **FE-2 · Retire the runtime schema self-heal block.** The block is already
  version-gated (`schema_runtime_state`) and Phase 26 removed its dead-module
  resurrections, so the remaining work is to make `install.php` + numbered
  migrations the single schema source and drop the live-table self-heal DDL.
  *Advances TD-1 (now P3) and TD-4; removes a class of schema drift.* Low
  priority — the block is a self-heal safety net, not per-request overhead.

- **FE-3 · Make the app horizontally scalable.** Switch sessions to the existing
  `PgSessionHandler` (migration 030) as the default and move evidence storage to
  the S3-compatible `Storage` layer that already exists (`src/Storage.php`).
  *Resolves KL-5; enables multi-replica deploys behind a load balancer.*

- **FE-4 · Fix the SSO/SAML documentation drift.** Update `README.md:894` to state
  OIDC SSO is live and that SAML2 is the unimplemented piece. *Resolves TD-8;*
  trivial effort, prevents real engineer confusion. (If SAML2 is actually
  desired, scope it as a genuine future feature — it is currently absent.)

### Priority 2 — performance & resilience

- **FE-5 · Introduce a caching abstraction.** Small TTL cache (APCu single-node /
  Redis or Postgres multi-node) behind an interface; cache expensive read-only
  aggregates (compliance %, risk counts, custom-dashboard widgets) with explicit
  write-invalidation. *Resolves TD-6; also the natural home to move rate-limit
  counters off the DB — TD-7.*

- **FE-6 · Durable, retried outbound email.** Add an email-queue table draining via
  cron with the proven webhook back-off pattern. *Resolves TD-9; makes review
  reminders / attestation campaigns reliable.* Depends on FE-1.

- **FE-7 · Shared server-side pagination for high-cardinality lists.** A reusable
  keyset/offset helper applied to risks, controls, incidents, evidence, and the
  activity log. *Resolves TD-5* while explicitly preserving the client-side IAM
  user list (KL-1).

- **FE-8 · Throttle session-activity writes.** Update `active_sessions.last_seen_at`
  at most once per N seconds per session. *Resolves TD-2.*

### Priority 3 — maintainability & polish

- **FE-9 · Tokenize category/status colors.** Map category/status hex to `--cat-*`
  CSS custom properties across threat/treatment (and the 84 hex-bearing views) so
  branding and dark mode reach them. *Resolves TD-11.*

- **FE-10 · Scale dynamic routing if route count keeps growing.** Bucket dynamic
  routes by first path segment or compile a combined regex. *Resolves TD-3;* defer
  until the linear loop measurably hurts.

- **FE-11 · Plan removal of legacy crypto-compat branches.** After confirming all
  settings re-encrypted under `APP_ENCRYPTION_KEY` and all API keys upgraded to
  HMAC, remove the legacy fallbacks in `Security::decryptSetting()` /
  `validateApiKey()`. *Resolves TD-12; reduces branches in security code.*

- **FE-12 · SAML2 support and richer XLSX (OOXML) export** — genuine net-new
  features (KL-7, KL-8), to be scoped on demand, not debt.

### Cross-cutting (carried from MODERNIZATION.md, not duplicated here)

- **Device/responsive QA sweep** across every page on real devices — explicitly
  *not* performed in the modernization pass (MODERNIZATION.md §7). Recommended
  before any major release.
- **Deeper SSRF posture for infra endpoints** — an optional config to block all
  private ranges for SMTP/S3 when a deployment never uses internal relays
  (MODERNIZATION.md §5, "Needs a deployment decision"). Left as the safe default.

---

## 5. Summary

| Category | Count | Highest priority |
|---|---|---|
| Technical Debt Register items (§2) | 12 (TD-1…TD-12) | 3 × P1 (TD-4, TD-8, TD-10) |
| Known Limitations (§3) | 10 (KL-1…KL-10) | n/a — intentional boundaries |
| Future Enhancements (§4) | 12 (FE-1…FE-12) | 4 × P1 (FE-1…FE-4) |

**Headline.** AEGIS is a well-built, security-clean application (MODERNIZATION.md
baseline 6.5–7.4; zero loose `TODO`s in-tree). Its debt is **architectural and
operational**, not sloppiness: the un-provisioned background scheduler (TD-10),
the absent caching/pagination layers (TD-5/TD-6), and a handful of
documentation-drift fixes (TD-8). The four P1 items
in FE-1…FE-4 are the right first sprint — they are correctness/operational
foundations, each cheap-to-moderate, and they unblock most of the P2 work.
