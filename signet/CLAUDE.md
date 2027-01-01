# Signet: project guide

Follow the repository `CLAUDE.md` and `SECURITY_BASELINE.md`. In addition:

- **PDFs are hostile.** Parse them only in `app/pdf/ops.py`, called through `sandbox.run`. Never
  pass a key, credential or database handle into the sandbox.
- **Keys never meet PDFs.** `app/pdf/cms.py` signs a digest and must not parse a document.
- **Never rewrite a signed PDF.** Only incremental updates are allowed once a signature exists.
- **Every document query filters with `access.visible`** and every single-document route loads
  through `access.document`. Row-level security is the second barrier, not the first.
- **Audit in the same transaction** as the change, with `audit.record`.
- **Outbound HTTP only through `app/core/outbound.py`.**
- **Side effects go through `jobs.enqueue`** with a dedupe key. Handlers must be repeatable.
- After a model change: add a migration, run `python scripts/gen_schema.py > ../database/schema.sql`.
  Never edit `0001_initial.sql` once a deployment exists.
- Do not claim more about Adobe Acrobat than `docs/ACROBAT_COMPATIBILITY.md` records: one check by hand with sample
  files, without version or platform. Repeat it after changes to signing or appearances.
- Keep `REQUIREMENTS.md`, `IMPLEMENTATION_PLAN.md` and `OPEN_ITEMS.md` honest in the same change that alters
  their state, and update the affected guides in `docs/` and `deployments/`. This set is part of "done".
- A new setting goes into `core/config.py` and `docs/DEPLOYMENT.md`. A new package goes into both lock files,
  `docs/DEPENDENCIES.md` and `sbom/`. A new decision goes into `DECISIONS.md`.
- No dialog inside another `<form>`: the browser would submit the page instead.
- Use the linter version pinned in `pyproject.toml`; others sort imports differently.
- Slow work (PDF processes, outgoing requests) comes before the first `audit.record` of a transaction: that locks the
  organization's audit chain until the commit.
- Put tables into `Wide`. A new page goes into the list in `frontend/e2e/signet.spec.ts`, which checks accessibility.
- Compare dates in UTC. Deadlines end in the organization's time zone (`workflow/calendar.py`).

Tests: [TESTING.md](TESTING.md). Run the backend and frontend suites before every commit.
