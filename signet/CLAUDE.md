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
- Do not claim Adobe Acrobat compatibility. It has not been tested there.
- Keep `IMPLEMENTATION_PLAN.md` honest in the same change that alters its state.
