# AEGIS GRC — Production-Readiness Open Items

> Honest status of what is done vs. outstanding, mined from `docs/TECH_DEBT.md`
> and `docs/VALIDATION_REPORT.md` plus the current code. Items are grouped by
> theme; each has **impact** and a **suggested action**. Nothing here is a known
> unresolved correctness, security, or data-integrity defect — the validation
> pass fixed those. These are hardening, scale, and operator-wiring items.

Legend: **P1** address soon · **P2** opportunistic · **P3** polish · **DONE** closed.

---

## 1. Schema Management

| ID | Item | Impact | Suggested action |
|---|---|---|---|
| TD-1 (P3, **reassessed + slimmed** — Phase 26/31) | Correction: the `index.php` runtime schema block is **version-gated** (`schema_runtime_state` — steady state is one indexed SELECT then the whole block is skipped), not per-request, and is a deliberate **fail-safe self-heal** (marker written last). So the original "per-request latency" premise was inaccurate. Phase 26 removed the block's **dead-module resurrections** (`account_reviews`/`account_review_items`/`change_requests`, dropped by migration 032). Phase 31 promoted the last 6 runtime-only columns to migration 039, so the block is now **proven 100% redundant for schema** (a fresh-install-vs-post-runtime schema diff is empty) and purely a self-heal mirror + data seeds/backfills | Drift risk eliminated (TD-4) and CI-gated; no runtime cost of note | Optional cosmetic cleanup remaining: physically delete the live-table CREATE/ALTER text from `index.php` (data seeds + version-gate must stay). Deliberately deferred — it's churn on a zero-cost, proven-redundant safety net with no functional gain |
| TD-1a (✅ resolved, Phase 22) | Runtime-only schema promoted into **migration 038** (`assets.created_by`, `compliance_objectives.additional_information`, `users.sessions_revoked_at`/`force_password_change`/`password_changed_at`, `incidents.phi_involved`/`breach_notification_required`/`breach_notification_sent_at`/`root_cause`, `issues.resolution`, `audit_findings.audit_id`; tables `totp_used_codes`, `ai_inference_log`, `password_history`; widened `incidents_status_check`/`issues_status_check`). Verified by `tests/integration/schema_completeness_db.php`. `change_requests.implemented_at` deliberately **excluded** — the table is dropped by migration 032 (removed module), so its runtime ALTER is dead code | Fresh-install/cron-only DBs now include these; `password_history` (backs `changePassword`) is present | Done. Runtime guards left in place as idempotent no-ops (removal tracked under TD-1) |
| TD-1b (✅ resolved, Phase 24) | A truly fresh `install.php` now builds a **warning-free, complete** schema independent of the `index.php` runtime heal. Root causes fixed: the enterprise vendor columns (incl. `risk_tier`, which `VendorController` filters/orders by — the vendor list was broken on a fresh migrate-only/cron DB until first web boot) and `user_notification_prefs` (referenced by migration 006's ALTERs, created only by 008) are folded into `database/schema.sql` (which runs before the index block and the migration files), so both the `idx_vendors_risk_tier` index and migration 006 succeed. `install.php` now also **reports a warning summary** ("Schema is complete — 0 warnings" / "⚠ Completed with N warning(s)") so a future fresh-install gap is loud, not silent. Guarded by `tests/integration/schema_completeness_db.php`. Not fatal-on-warning by design (a benign warning must never abort a deploy) | Fresh / cron-only / air-gapped installs are now complete on first `install.php` | Done. `change_requests` (dropped by 032) is left as a benign no-op — migration 038 already excludes it and the runtime ALTER is a caught no-op; fully removing the runtime block is tracked under TD-1 |
| TD-4 (✅ resolved — Phase 31) | Schema now lives authoritatively in **two** sources — `database/schema.sql` + `database/migrations/*` (39 files). Migration **039** promoted the last 6 runtime-only columns (`risks.treatment_plan/treatment_status/due_date`, `vendor_assessments.overall_score/risk_rating/next_assessment_date`) into the migration record + `schema.sql` + `schema.full.sql`. **Proven by a schema diff**: a fresh `install.php` (schema.sql + migrations, no web boot) and the schema after the `index.php` runtime block runs are now **identical** — the runtime block adds nothing, so it is no longer a schema source, just a redundant self-heal mirror. CI-guarded by `scripts/verify_fresh_schema.php` (now asserts all 6 promoted columns) | Drift risk eliminated: schema.sql + migrations are complete and the diff-equality is CI-gated | Done. The physical runtime block is retained (see TD-1) as redundant self-heal; removing its text is optional cosmetics |
| TD-4a (✅ resolved, Phase 22) | `schema.full.sql` staleness fixed: `account_reviews` + `account_review_items` (migration 012), `incident_updates.update_type`, and `issue_updates.update_type` were added to the dump; it now loads standalone with 0 errors (also spot-guarded by the Phase 25 drift gate) | — | Done |

---

## 2. Documentation Drift

| ID | Item | Impact | Suggested action |
|---|---|---|---|
| TD-8 (✅ resolved) | OIDC SSO is documented correctly across the doc set — `README.md` (SSOController/architecture lines + the capabilities table) and `docs/DEPENDENCIES.md` all state **OIDC/OAuth2 SSO is fully implemented and live**, and that **only SAML2** is not implemented. The old "SSO not yet live / placeholder" copy is gone | — | Done |
| — (✅ resolved, Phase 23) | `render.yaml` header comment said "five" cron jobs but defines **six** — corrected to "six". Doc-set migration counts (32/36) also refreshed to **38** across `docs/` | — | Done |

---

## 3. Performance & Scale

| ID | Item | Impact | Suggested action |
|---|---|---|---|
| TD-3 (P3) | Dynamic routes matched by O(n) `preg_match` loop over ~407 routes | Fine now; 404 cost + growth drag | Add a static-prefix bucket or compiled trie if route count grows materially |
| TD-5 (P3, core done) | Shared `src/Pagination.php` applied to major lists; some lower-cardinality lists still `fetchAll` | Unbounded result sets on large tenants | Extend pagination to remaining lists |
| TD-6 (P3, core done) | `src/Cache.php` (Redis→APCu→passthrough) applied to dashboards/rollups; some report aggregates uncached | Repeated heavy aggregates | Cache remaining report/list aggregates + targeted `Cache::forget()` invalidation |
| TD-7 (P3) | Rate limiting uses shared Redis when configured, else authoritative DB store | Correct; needs live-Redis runtime verification | Verify Redis-backed limiter under load in a staging env |

---

## 4. Operational Wiring (operator actions)

| ID | Item | Impact | Suggested action |
|---|---|---|---|
| TD-10 (P3) | Background cron now declared in `render.yaml` (6 services) | Render `cron` needs a **paid** plan (`starter`); web+DB are `free`. Per-minute webhook cron cold-starts a container each run | Accept the cost or consolidate hourly jobs; for high webhook volume use a long-running worker instead of per-minute cron |
| — (P1 operator) | Shared `aegis-secrets` env group is `sync:false` (unset by default) | Until set, app uses the `JWT_SECRET`-derived encryption/audit fallback and SMTP is off | Populate `APP_ENCRYPTION_KEY`, `AUDIT_HMAC_KEY`, `SMTP_*` in the dashboard |
| KL-4 | Webhooks retry; **email and metrics do not self-retry beyond their queue/cron** | Missed sends if cron isn't scheduled | Ensure all cron jobs are scheduled (email drainer covers failed sends via `email_queue`) |
| TD-9 | Failed email sends queue to `email_queue` + retried with back-off (`drain_email_queue.php`) | — | **DONE** |

---

## 5. Crypto / Compatibility Debt

| ID | Item | Impact | Suggested action |
|---|---|---|---|
| TD-12 (P3) | Permanent back-compat branches: legacy-key **decrypt** fallback for settings; API keys silently upgrade SHA-256 → HMAC on first use | Extra branches in security-sensitive code | After confirming all ciphertext re-encrypted and keys rotated, remove the legacy branches |
| KL-3 | Audit HMAC key has a `JWT_SECRET`-derived fallback | Weaker separation if left on fallback | Set dedicated `AUDIT_HMAC_KEY` (env/`*_FILE`) in production |

---

## 6. Deployment Hardening Not-Yet-Applied by Default

| Item | Impact | Suggested action |
|---|---|---|
| Default image runs the installer at boot and keeps `install.php` | Fine for Render; not ideal for locked-down orchestration | Use `docker/Dockerfile.hardened` (removes `install.php`, `readOnlyRootFilesystem`, drop caps) for K8s/IL |
| WORM audit log (`REVOKE UPDATE/DELETE/TRUNCATE ON activity_log`) is **commented out** in `roles.sql` | Audit log mutable by the app role by default | Enable for CUI/legal-hold; run retention as a separate audited role |
| Runtime role defaults to the migration owner unless operator applies `roles.sql` | SQLi/app compromise could alter schema | Apply `database/roles.sql`, switch `DATABASE_URL` to DML-only `aegis_app` |
| `SESSION_DRIVER` defaults to file sessions | No horizontal scaling without it | Set `SESSION_DRIVER=pg` for multi-replica |
| Local `uploads/` volume is the default storage | Single point of failure; not shareable across replicas | Use `s3` driver (versioned bucket) for production/HA |

---

## 7. AI Advisor — Ollama / Air-Gapped

| Item | Impact | Suggested action |
|---|---|---|
| AI clients are pinned to **Anthropic/OpenAI** HTTPS endpoints; **no Ollama branch exists in code** | Air-gapped sites can't use AI without egress | Add a config-driven base-URL provider branch (OpenAI-compatible) to route to Ollama; allow the internal Ollama host through the `Ssrf` infra guard. Until then, run air-gapped with AI **disabled** (`ai_enabled=0`) — degrades gracefully. See `docs/DEPLOYMENT.md` §14 |

---

## 8. Intentional Limitations (documented, not defects)

- **KL-1** Admin user list is client-side search only (IAM two-pane layout), by design.
- **KL-2** Single logical tenant model; isolation via **RLS**, not per-query `WHERE` — inert for single-tenant installs.
- **KL-5** Ephemeral local file storage without shared storage/sessions blocks horizontal scale (addressed by S3 + `SESSION_DRIVER=pg`).
- **KL-6** PostgreSQL only (no MySQL/SQLite).
- **KL-7** SSO is **OIDC-only** (no SAML2); AI Advisor + SMTP are config-gated (off until configured).
- **KL-8** XLSX export is Excel-2003 SpreadsheetML; PDF import needs `pdftotext` (poppler-utils) + a text layer.
- **KL-9** No pre-loaded compliance frameworks — import via JSON/CSV/XLSX or build custom.
- **KL-10** CSP keeps `style-src 'unsafe-inline'` (styles only; scripts are nonce-gated).

---

## 9. Correctness Fixes — SQL/column bug-hunt pass (✅ resolved)

A DB-backed audit (every static query `EXPLAIN`-checked against the live schema;
every `Database::insert/update` array cross-checked against real columns) found
**six** shipping defects — all fixed, all verified against a live PostgreSQL 16.
The whole class is now permanently guarded in CI by
**`scripts/verify_sql_columns.php`** (runs after a fresh `install.php` in the
DB-integration job: EXPLAINs every static **and resolvable-interpolated** query
against the real schema — ~1000 queries — and fails the build on any missing
column/table; it also substitutes safe tokens like `{$whereSQL}`/`{$placeholders}`
so the list/filter queries are covered, skipping only genuinely dynamic
identifiers), plus `tests/integration/bugfix_regression_db.php` (BUG6/BUG7 + the
boolean case). A one-off SQL-injection review of all 45 interpolated query calls
found **no injection** — every WHERE fragment uses hardcoded column names with
bound parameters, identifiers come from fixed `match`/maps, the API sort is
allowlist-validated, and interval counts are `(int)`-cast:

| ID | Defect | Fix |
|---|---|---|
| BUG6 (✅) | **Custom Fields admin was fully broken.** `AdminController` CRUD used columns that don't exist — `custom_field_definitions.field_key` (real column: `name`, `UNIQUE(entity_type,name)`) in the duplicate-check `SELECT` and the `INSERT`, and `custom_field_values.field_id` (real FK: `definition_id`) in the delete value-count. Each hard-500'd under `EMULATE_PREPARES=false`; the list view also rendered a blank key column. The working consumer `src/CustomFields.php` already used the correct columns | Aligned the admin CRUD + `views/admin/custom_fields.php` to `name` / `definition_id` (code-side; no risky rename migration) |
| BUG7 (✅) | **Full-data / policy CSV export 500'd.** `ExportController::fetchData('policies')` selected `p.effective_date` and `p.document_type`, neither of which exists on `policies` (it has `published_at`, `category`) | Aliased the real columns — `published_at AS effective_date`, `category AS document_type` — preserving the CSV header contract |
| BUG8 (✅, core) | **Latent app-wide: binding PHP `false` to a boolean column 500'd.** With native prepares, PDO binds `false` as `''`, which PostgreSQL rejects (SQLSTATE 22P02). Any `Database::insert/query` passing a real `false` (an unchecked checkbox — custom-field "required", user "is_active", etc.) crashed; `true` worked, so it hid in half-filled forms | `Database::query()` now normalizes booleans to `0/1` at the single bind chokepoint (valid for boolean and integer params and boolean `WHERE`), so `false` no longer crashes |
| BUG9 (✅) | **Editing an alert config 500'd.** `AdminController::saveAlertConfig` ran `UPDATE alert_configs SET … updated_at=NOW()`, but `alert_configs` has no `updated_at` column (only `created_at`) | Dropped the stray `updated_at=NOW()` from the UPDATE (nothing reads it; the list orders by `created_at`) |
| BUG10 (✅) | **AI Advisor gap-analysis & narrative 500'd.** `src/AIAdvisor.php` (two queries) joined `compliance_standards cs` — a table that exists nowhere in the schema — for `cs.name AS standard_name` | Removed the dead join; the existing `$package['standard_name'] ?? $package['name']` fallback already resolves the label from the package name |
| BUG11 (✅) | **AI Advisor gap-analysis 500'd.** Same method selected `ci.notes` from `control_implementations`, whose real column is `implementation_notes` | Selected `ci.implementation_notes AS notes` (preserves the downstream `notes` key) |

> BUG9–BUG11 were found by the new `scripts/verify_sql_columns.php` guard after
> it was wired in — i.e. the guard immediately earned its keep, surfacing three
> more latent hard-500s that the initial pass missed.

| BUG12 (✅) | **Saving a vendor as "Terminated" 500'd.** The vendor create/edit form, the status filter, and `VendorController`'s `$validStatuses` all offer `terminated`, but `vendors_status_check` only allowed `active/inactive/under_review` — so the write violated the CHECK (SQLSTATE 23514). Found by a `CHECK`-constraint consistency audit (every enumerated CHECK set compared against the code's validation allowlists) | Migration **040** widens `vendors_status_check` to include `terminated` (the code's clear intent; `schema.sql` + `schema.full.sql` updated to match); guarded by `bugfix_regression_db.php` |

> A full `CHECK`-constraint audit (42 enumerated constraints vs. every code
> validation allowlist and literal write) found **only** BUG12 — all other
> near-matches were the audit matching an allowlist to a different table's CHECK
> (the real column, e.g. `audits.status`, `audit_findings.status`,
> `poam_items.status`, has no CHECK), or read-side filters. No `CHECK` guard was
> added to CI: a sound one needs an allowlist→column mapping that can't be
> inferred without false positives, so this stays a documented one-off audit.

## 10. Validation Residuals (non-blocking)

From `docs/VALIDATION_REPORT.md` — all confirmed defects were fixed; these remain as documented residuals:

- Graceful FK-existence validation in create paths (DB already enforces integrity; cosmetic error-message improvement).
- Admin lists unpaginated **by design** (live client-side search).
- No caching layer for custom-dashboard widgets.

> **Bottom line:** no known correctness/security/data-integrity defect is
> outstanding. The open items above are prioritized hardening, scale, and
> operator-wiring tasks. Keep this file current as items land — see `CLAUDE.md`.
</content>
