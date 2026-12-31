# Implementation plan and progress

Updated 2026-12-31. A phase is done only when its function, tests and documentation exist.

| Phase | State | Done | Missing |
|---|---|---|---|
| 1 Foundation | Backend done | Schema, sign-in, OIDC, roles, access rules, audit, storage, jobs, admin API | Web interface, container and deployment files, CI |
| 2 Documents | Backend mostly done | Upload, checks, page operations, versions, fields, sharing, search | Editor and viewer, conditional and calculated fields, attachments |
| 3 Electronic signing | Started | Saved signatures, evidence tables | Recipients, signing pages, one-time codes, consent, evidence capture |
| 4 Workflow | **Not started** | Tables only | Engine, rules, builder, deadlines, reminders, escalations |
| 5 Digital signatures | Core proven | Multi-signer PAdES, external-key signing, validation | API, organization seal, timestamps, revocation, smart card agent |
| 6 Administration | Backend started | Users, roles, groups, classifications, retention settings, holds, audit export | Templates, reports, disposition, verification portal, certificate of completion |
| 7 Integrations | Not started | Outbound guard | Email, Entra and GCC High checks, SharePoint, Teams, SIEM, webhooks |
| 8 Production readiness | Not started | | Security and UI audits, performance, accessibility, full documentation set |

`jobs.work_forever` refers to `app/services/scheduler.py`, which belongs to phase 4, so the worker
process cannot be started yet. Tests run jobs directly.

## Definition of done (from the brief)

Working through the API today: 1 sign in, 2 upload. Proven at library level only: 10 (certificate
signatures), 16, 20. Partly: 3, 4, 18. Everything else is outstanding.
