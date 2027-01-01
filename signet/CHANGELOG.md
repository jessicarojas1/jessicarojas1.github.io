# Changelog and release notes

## 1.0.0-rc1 (unreleased)

First complete version. There is no earlier version to upgrade from.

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
