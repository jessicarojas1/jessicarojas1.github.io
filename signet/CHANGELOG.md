# Changelog and release notes

## 1.0.0-rc1 (unreleased)

First complete version. There is no earlier version to upgrade from.

**Added after the first release candidate was merged:** two-step sign-in for local accounts, which can be
required; provisioning of people and groups with SCIM 2.0; Prometheus metrics; several background jobs at a
time per worker (`SIGNET_WORKER_THREADS`); browser tests with accessibility rules; a load test.

**Changed:** checking a file through the API needs `documents:read`. Revoking an API credential stops the
batches and schedules that it started. Migration `0002` adds columns only.

**Fixed after measuring and reviewing:** lists, the home page and search read the whole document table for
everybody; uploads and sealing blocked the other people of an organization; on phones the button for a new
document had no name for screen readers, and wide tables could not be scrolled with the keyboard.

**Included:** document management and the field editor, electronic and certificate signatures,
external signing, workflows and their builder, templates, bulk and recurring sending, reports,
administration, audit, retention, verification, API, webhooks, Microsoft 365, Sentinel and SIEM
connections, container image, Compose, Kubernetes and Render files, encrypted backups.

**Fixed after the security review:** senders could replace a demanded approver; user managers could
take over stronger accounts; integration secrets could be sent to a changed address; rules, formulas
and patterns could use unbounded time; the end of the audit log could be cut off unnoticed.

**Fixed after the interface review:** focus handling in dialogs, unsaved-changes warnings, text that
can be selected and read aloud in PDFs, phone layout, readable brand colours, saving templates.

**Fixed after the first CI run:** backup tools of another PostgreSQL version are refused.

**Before you use it:** read [OPEN_ITEMS.md](OPEN_ITEMS.md).
