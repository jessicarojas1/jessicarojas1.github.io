# Changelog and release notes

## 1.0.0-rc1 (unreleased)

First complete version. There is no earlier version to upgrade from.

**Added after the first release candidate was merged:** two-step sign-in for local accounts, which can be
required; provisioning of people and groups with SCIM 2.0; Prometheus metrics; several background jobs at a
time per worker (`SIGNET_WORKER_THREADS`); browser tests with accessibility rules; a load test.

**Legal and privacy:** a page for administrators with consent text, privacy notice, record of the legal review, rules for
kinds of documents, limits on signer data and export about a person. Signers can withdraw consent and ask for paper. The
default consent text is longer. **Sending can now ask for a confirmation** (`409 legal_warning`) when the title or type
matches a rule. Migration `0003` adds a table and gives the two new permissions to the built-in super and compliance
administrators. Sign-in sessions of existing organizations are kept until a period is set; new ones use 180 days.

**Render, passkeys and installation check:** the blueprint alone is enough to deploy, including the first administrator;
[guide](docs/RENDER.md). People with two-step sign-in can add passkeys. *Check now* under Health and jobs tries database, worker,
email, storage, PDF processing, seal, timestamps and scanner for real. New settings `SIGNET_CLIENT_IP_HEADER` and
`SIGNET_BOOTSTRAP_*`. Migration `0004` adds one table. **If you deployed the earlier blueprint:** it used other names for the plans,
and `SIGNET_TRUSTED_PROXIES`; compare before you apply the new one.

**Fixed:** a container with both processes cut off running work when it was stopped, and reported success when one of the two had died.

**Changed:** new organizations require two-step sign-in for password accounts; existing ones keep their setting. A
process runs two PDF operations at a time instead of four (`SIGNET_PDF_PARALLEL`). The Kubernetes manifest limits outgoing
ports: **add yours if a service uses another one**. Web containers may use 8 GB. Checking a file through the API needs `documents:read`. Revoking an API credential stops the
batches and schedules that it started. Migration `0002` adds columns only.

**Fixed after tests with real services:** a host with an address that does not answer, such as IPv6, could not be reached;
an unreachable sign-in service caused a server error; the signing page could scroll sideways on a phone.

**Fixed after measuring and reviewing:** lists, the home page and search read the whole document table for
everybody; uploads, sealing and bulk sending blocked the other people of an organization; on phones the button for a new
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
