# Sentinel QMS — Production-Readiness Open Items

An honest checklist of what is done versus outstanding for a hardened, CUI-bearing
production deployment. Grouped by theme; each item lists **impact** and a
**suggested action**. This mirrors and extends
[`docs/KNOWN_LIMITATIONS.md`](docs/KNOWN_LIMITATIONS.md) (which names the exact
implementing files).

Legend: ✅ done · 🟡 partial / config-dependent · ⬜ outstanding

---

## 1. Identity & access

- ✅ Local auth (bcrypt), short-lived access JWTs, rotating revocable refresh tokens.
- ✅ OIDC + SAML 2.0 + CAC/PIV federation implemented, fail-closed when unconfigured.
- ✅ Optional TOTP MFA; revocable Personal Access Tokens.
- 🟡 **Access tokens are stateless** (not individually revocable until expiry).
  - *Impact:* an issued access token stays valid up to `ACCESS_TOKEN_EXPIRE_MINUTES`
    (30) after a revocation event.
  - *Action:* keep the lifetime short; use PATs for revocable programmatic access;
    rotate `JWT_SECRET` in an emergency. (KNOWN_LIMITATIONS #7.)
- 🟡 **CAC/PIV trust is delegated to the proxy** — the app does not validate the
  cert chain itself.
  - *Action:* configure `ssl_client_certificate` / `ssl_verify_client` at the proxy;
    set `CLIENT_CERT_PROXY_AUTH=true` + `TRUST_PROXY_HEADERS=true`. (KNOWN #1.)

## 2. Rate limiting & abuse

- 🟡 **In-process fixed-window limiter**; per-replica unless a shared store is set.
  - *Impact:* effective limit is N× the config across N replicas without Redis;
    a fixed window can admit ~2× the budget across a boundary.
  - *Action:* set `REDIS_URL` for a shared limiter **and** enforce hard caps at the
    WAF/gateway. (KNOWN #2.)
- ✅ Login throttling is audit-log based and works across replicas.

## 3. Background processing & delivery

- ✅ In-process scheduler (SLA sweep + report digest); jobs claim work atomically,
  safe across replicas.
- 🟡 **Notification delivery is best-effort — no retry queue** (email/Teams/Slack).
  - *Impact:* transient delivery failures are logged only; in-app notifications
    always persist.
  - *Action:* front SMTP/webhooks with a durable queue or managed notification
    service for guaranteed delivery. (KNOWN #4.)
- ⬜ **No external job queue.** If all workers are down, scheduled jobs wait.
  - *Action:* optionally dedicate a `RUN_SCHEDULER=true` worker replica; consider a
    managed scheduler for strict SLAs. (KNOWN #6.)

## 4. Storage & data durability

- 🟡 **`local` storage backend is ephemeral** — not durable on container platforms.
  - *Action:* use `STORAGE_BACKEND=s3` (SSE-KMS) or `azure_blob` (CMK) in production;
    `local` is dev/demo only. (KNOWN #5.)
- ✅ Postgres-first models (JSONB, native enums); SQLite only for tests.
  - *Action:* always run production on **PostgreSQL 16+** via Alembic. (KNOWN #8.)

## 5. Observability

- ✅ Structured JSON logs; `/health` with DB probe; `X-Request-ID` correlation;
  queryable immutable audit log.
- ✅ **Built-in Prometheus `/metrics` endpoint.** Dependency-free text exposition
  (`app/core/metrics.py`), gated by `METRICS_ENABLED` (off by default), optionally
  protected by `METRICS_TOKEN`, and served outside `/api` (exempt from the rate
  limiter). Series: `sentinel_build_info`, `sentinel_http_requests_total{method,status}`,
  `sentinel_http_requests_in_progress`, and a `sentinel_http_request_duration_seconds`
  histogram. *Verified:* new `tests/test_metrics.py` (5 tests — gating, exposition
  format/content-type, counter increment, scrape not self-counted, token auth) pass;
  full backend suite green (see note below).
  - *Remaining (deferred):* OpenTelemetry **traces** are still out of the box — add an
    OTel exporter if distributed tracing SLOs require it.

## 6. AI features (optional)

- ⬜ **Self-hosted LLM (Ollama) wiring is documented but off by default.**
  - *Action:* when enabling AI-assisted features, run Ollama in-boundary and keep
    `AI_FEATURES_ENABLED=false` until validated; block egress to public model APIs.
    (See [`docs/DEPLOYMENT.md` §6–7](docs/DEPLOYMENT.md#6-ollama-optional-self-hosted-llm).)

## 7. Hardening not-yet-applied (deployment-dependent)

- ✅ Non-root container image with `HEALTHCHECK`; production JWT-secret boot guard;
  security headers + HSTS.
- 🟡 **FIPS endpoints / read-only root FS / WAF** are deployment responsibilities.
  - *Action:* follow the production checklist in
    [`docs/DEPLOYMENT.md` §9](docs/DEPLOYMENT.md#9-production-checklist) and the
    security guide [`docs/SECURITY.md`](docs/SECURITY.md).

## 8. Disaster recovery

- ⬜ **Restore drills are a standing operational task, not a one-time setup.**
  - *Action:* run the quarterly restore drill and validate RPO/RTO per
    [`docs/DISASTER_RECOVERY.md`](docs/DISASTER_RECOVERY.md).

---

## 9. Recent hardening (dependency robustness)

- ✅ **Password hashing no longer depends on the unmaintained passlib wrapper.**
  `app/core/security.py` now calls `bcrypt` directly (72-byte truncation matching
  passlib's historical behavior; `$2b$` hashes remain format-compatible, so
  verification of existing hashes is unchanged). This removes a hard break with
  modern `bcrypt` (≥ 4.1 / 5.x), whose version probe passlib 1.7.4 could not read.
  The `bcrypt` pin in `pyproject.toml` was corrected accordingly.
- ✅ **Portable `TypedDict` import.** `app/core/pages.py` and `app/core/iam.py` now
  import `TypedDict` from `typing_extensions`, which pydantic requires on Python
  < 3.12 (the runtime falls back gracefully across 3.11/3.12).
- *Verification:* on the CI Python 3.11 image the clean tree could not even collect
  the suite (pydantic `TypedDict` error). After these two robustness fixes plus the
  `/metrics` feature, the **full backend suite is green: `325 passed, 1 skipped`**
  (0 failed, 0 errors) via `python -m pytest`.

- ✅ **Frontend packages patched (2026-12-27).** `axios`, `react-router-dom` (v7),
  `zod` (v4), `@hookform/resolvers` (v5), `vite` (v6) and `vitest` (v4) were raised
  past their published advisories; `npm audit --omit=dev` reports none.
- 🟡 **Lint tooling has moderate advisories** (`@typescript-eslint` v7 → `minimatch`).
  - *Impact:* developer machines and CI only; not shipped to users.
  - *Action:* move to `@typescript-eslint` v8 when an ESLint config is added.
- 🟡 **`python-jose` 3.5.0 has an unpatched advisory** (GHSA-3qf3-8w2g-rqmx, HMAC /
  public-key algorithm confusion; no fixed release exists).
  - *Impact:* the advisory applies when `algorithms` is not restricted. Every
    `jwt.decode` call here passes an explicit list: `JWT_ALGORITHM` for app tokens and
    the signing key's own `alg` for OIDC (`app/services/oidc.py`), so no exploitable
    path is known.
  - *Action:* replace `python-jose` with a maintained library such as PyJWT. That also
    removes `ecdsa` (PYSEC-2026-1325, unpatched), which the app does not import.
- 🟡 **`Pillow` 13.0.0 has an unpatched advisory** (CVE-2026-137940, `ImageMath`).
  - *Impact:* none known; the app does not use `ImageMath`.
  - *Action:* upgrade when a fix ships.
- ✅ **Package audit runs on GitHub** (`/.github/workflows/sentinel-qms-audit.yml` at the
  repository root): `npm audit` (high+) and `pip-audit`, on dependency changes and
  weekly. The three unpatched advisories above are its only exceptions; remove each
  one when a fix ships.
- ✅ **Backend tests and security scans run on GitHub** (2026-12-27,
  `/.github/workflows/sentinel-qms-ci.yml` at the repository root), on every change and
  weekly: ruff, `pytest`, gitleaks, Trivy on all four images, and CodeQL. The first run
  led to newer base images, `/health` no longer returning database error text, and
  stricter sign-in redirect checks.
- ✅ **Kubernetes setup is scanned and run in CI** (2026-12-27). Three HIGH findings on
  `sentinel-backend` were false alarms: Trivy read an Azure overlay patch without the base
  it merges into. CI now scans the merged manifests and fails on high or critical, and
  `infra/scripts/kind-smoke.sh` deploys the Kustomize base and the Helm chart to a kind
  cluster. That exposed faults that stopped the app starting, now fixed: `ENVIRONMENT`
  set to `prod` (also in Terraform), comma-separated `CORS_ORIGINS` rejected at startup,
  DNS blocked by relabelled NetworkPolicies, no `backend` Service for nginx, and no
  frontend NetworkPolicy in the chart.
- 🟡 **Terraform scan is report-only.** One HIGH finding: the AWS load balancer is public.
  - *Action:* accept it, or make the load balancer internal, then set `exit-code: '1'`.
- ✅ **Azure uploads use the managed identity** (2026-12-31). The app now reads
  `AZURE_STORAGE_ACCOUNT_URL` and signs in with its own identity; the Azure Terraform,
  overlay and chart set it. (The storage account disables keys, so a connection string
  could not have worked there.) CI uploads and downloads against the Azurite emulator.
  The app also refuses to start when the chosen storage is not configured, instead of
  silently using local disk.
  - 🟡 Not tested against a real Azure storage account or a real Entra sign-in.
- 🟡 **Backend pods can restart once on first start.** In the CI cluster, two of three pods
  restarted once and then ran normally, most likely because all three apply the database
  migrations at the same time (not confirmed from their logs).
  - *Action:* set `AUTO_MIGRATE=0` on the Deployment and run migrations in a Job, as
    `deployments/KUBERNETES.md` §7.2 describes, or take a database lock while migrating.
- 🟡 **The cloud overlays are rendered and scanned, not deployed.** Load balancers, secret
  stores and workload identity need a real AWS or Azure cluster to test.
- 🟡 **Two CodeQL alerts need review** in the repository's Security tab. Both look like
  false positives: the CAC redirect (always prefixed with the app's own origin and
  checked by `_safe_redirect`) and the logo preview (passed through `sanitizeLogoUrl`).
  - *Action:* confirm and dismiss them.
- 🟡 **`pytest` uses in-memory SQLite.** CI does run the Alembic migrations on an empty
  PostgreSQL when it starts the API images, but no test exercises PostgreSQL-specific
  behaviour or upgrades a database that holds data.
  - *Action:* run the suite against PostgreSQL too.
- ⬜ **The deployment workflows in `sentinel-qms/.github/` do not run here.** GitHub only
  runs workflows from the repository root; they need cloud accounts and OIDC roles first.

---

### Reporting
Found a gap not listed here or in `docs/KNOWN_LIMITATIONS.md`? Open an issue with
the affected file path and expected behavior. Keep this file and the doc set
(`deployments/`, `docs/`, `README.md`) current as the app changes.
