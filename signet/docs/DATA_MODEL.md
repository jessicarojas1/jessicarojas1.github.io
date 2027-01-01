# Data model

Generated from `backend/app/models.py` by `scripts/gen_docs.py`. The full definition is in
[`database/schema.sql`](../database/schema.sql). Every table with an `org_id` column also
refers to `organizations` and has a row-level security policy; the diagrams leave that out.

## Organization and access

```mermaid
erDiagram
  departments o|--o{ users : department_id
  users o|--o{ users : manager_id
  organizations ||--o{ users : org_id
  business_units o|--o{ departments : business_unit_id
  users o|--o{ departments : head_user_id
  roles o|--o{ groups : role_id
  groups ||--o{ group_members : group_id
  users ||--o{ group_members : user_id
  roles ||--o{ user_roles : role_id
  users ||--o{ user_roles : user_id
  users ||--o{ auth_sessions : user_id
  users ||--o{ passkeys : user_id
  users ||--o{ api_credentials : user_id
```

## Documents

```mermaid
erDiagram
  send_batches o|--o{ documents : batch_id
  document_versions o|--o{ documents : certificate_version_id
  classifications ||--o{ documents : classification_id
  users ||--o{ documents : created_by
  document_versions o|--o{ documents : current_version_id
  departments o|--o{ documents : department_id
  organizations ||--o{ documents : org_id
  users ||--o{ documents : owner_id
  retention_policies o|--o{ documents : retention_policy_id
  template_versions o|--o{ documents : template_version_id
  workflow_versions o|--o{ documents : workflow_version_id
  blobs ||--o{ document_versions : blob_id
  users o|--o{ document_versions : created_by
  documents ||--o{ document_versions : document_id
  documents ||--o{ document_fields : document_id
  recipients o|--o{ document_fields : recipient_id
  documents ||--o{ document_shares : document_id
  groups o|--o{ document_shares : group_id
  users o|--o{ document_shares : user_id
  documents ||--o{ favorites : document_id
  users ||--o{ favorites : user_id
  users ||--o{ saved_views : user_id
```

## Signing

```mermaid
erDiagram
  recipients o|--o{ recipients : delegated_from_id
  documents ||--o{ recipients : document_id
  users o|--o{ recipients : user_id
  blobs ||--o{ signature_profiles : blob_id
  users ||--o{ signature_profiles : user_id
  documents ||--o{ signature_events : document_id
  recipients ||--o{ signature_events : recipient_id
  workflow_tasks ||--o{ signature_events : task_id
  users o|--o{ signature_events : user_id
  document_versions ||--o{ digital_sign_sessions : base_version_id
  blobs ||--o{ digital_sign_sessions : blob_id
  documents ||--o{ digital_sign_sessions : document_id
  recipients ||--o{ digital_sign_sessions : recipient_id
  users o|--o{ trusted_certificates : added_by
```

## Workflows, templates and operations

```mermaid
erDiagram
  blobs ||--o{ document_attachments : blob_id
  documents ||--o{ document_attachments : document_id
  document_fields o|--o{ document_attachments : field_id
  recipients o|--o{ document_attachments : recipient_id
  users o|--o{ document_attachments : uploaded_by
  users ||--o{ idempotency_keys : user_id
  documents ||--o{ legal_holds : document_id
  users ||--o{ legal_holds : placed_by
  users o|--o{ legal_holds : released_by
  workflow_instances ||--o{ node_executions : instance_id
  documents o|--o{ notifications : document_id
  users ||--o{ notifications : user_id
  users ||--o{ recurrences : created_by
  api_credentials o|--o{ recurrences : credential_id
  templates ||--o{ recurrences : template_id
  blobs ||--o{ report_files : blob_id
  report_schedules o|--o{ report_files : schedule_id
  users ||--o{ report_files : user_id
  users ||--o{ report_schedules : user_id
  send_batches ||--o{ send_batch_rows : batch_id
  documents o|--o{ send_batch_rows : document_id
  users ||--o{ send_batches : created_by
  api_credentials o|--o{ send_batches : credential_id
  template_versions ||--o{ send_batches : template_version_id
  blobs ||--o{ template_versions : blob_id
  users o|--o{ template_versions : created_by
  users o|--o{ template_versions : published_by
  users o|--o{ template_versions : submitted_by
  templates ||--o{ template_versions : template_id
  departments o|--o{ templates : department_id
  users o|--o{ templates : owner_id
  users ||--o{ user_permissions : user_id
  webhooks ||--o{ webhook_deliveries : webhook_id
  users o|--o{ webhooks : created_by
  users o|--o{ workflow_definitions : created_by
  documents ||--o{ workflow_instances : document_id
  workflow_versions o|--o{ workflow_instances : version_id
  documents ||--o{ workflow_tasks : document_id
  node_executions ||--o{ workflow_tasks : execution_id
  recipients ||--o{ workflow_tasks : recipient_id
  workflow_definitions ||--o{ workflow_versions : definition_id
  users o|--o{ workflow_versions : published_by
```

## Tables

| Table | Columns | Refers to |
|---|---|---|
| `api_credentials` | name, prefix, token_hash, user_id, scopes, expires_at, last_used_at, revoked_at, org_id, created_at, updated_at, id | organizations, users |
| `audit_events` | org_id, seq, occurred_at, actor_type, actor_id, actor_label, action, target_type, target_id, ip, auth_context, correlation_id, data, prev_hash, hash, id | organizations |
| `audit_heads` | org_id, seq, hash, mac | organizations |
| `auth_sessions` | user_id, refresh_hash, previous_hash, rotated_at, last_seen_at, expires_at, revoked_at, auth_method, ip, user_agent, org_id, created_at, updated_at, id | organizations, users |
| `blobs` | key, size, sha256, content_type, wrapped_key, deleted_at, org_id, created_at, updated_at, id | organizations |
| `business_units` | name, org_id, created_at, updated_at, id | organizations |
| `classifications` | key, name, rank, enabled, policy, org_id, created_at, updated_at, id | organizations |
| `departments` | name, business_unit_id, head_user_id, org_id, created_at, updated_at, id | business_units, organizations, users |
| `digital_sign_sessions` | document_id, recipient_id, base_version_id, blob_id, state, expires_at, used_at, org_id, created_at, updated_at, id | blobs, document_versions, documents, organizations, recipients |
| `disclosures` | org_id, kind, sha256, text, created_at, id | organizations |
| `document_attachments` | document_id, recipient_id, field_id, blob_id, filename, uploaded_by, org_id, created_at, updated_at, id | blobs, document_fields, documents, organizations, recipients, users |
| `document_fields` | document_id, recipient_id, key, label, type, page, x, y, w, h, required, config, source_name, value, filled_at, org_id, created_at, updated_at, id | documents, organizations, recipients |
| `document_shares` | document_id, user_id, group_id, level, org_id, created_at, updated_at, id | documents, groups, organizations, users |
| `document_versions` | document_id, number, kind, note, blob_id, sha256, size, pages, signatures, created_by, org_id, created_at, updated_at, id | blobs, documents, organizations, users |
| `documents` | title, description, message, doc_type, status, routing, owner_id, created_by, department_id, classification_id, amount, currency, metadata, effective_date, expiration_date, due_at, round, workflow_version_id, template_version_id, batch_id, current_version_id, certificate_version_id, finalizing, sent_at, completed_at, archived_at, closed_reason, retention_policy_id, retain_until, verification_code, search_text, search_vector, org_id, created_at, updated_at, id | classifications, departments, document_versions, organizations, retention_policies, send_batches, template_versions, users, workflow_versions |
| `favorites` | org_id, user_id, document_id | documents, organizations, users |
| `group_members` | org_id, group_id, user_id | groups, organizations, users |
| `groups` | name, external_id, provisioned, role_id, org_id, created_at, updated_at, id | organizations, roles |
| `holidays` | day, name, org_id, created_at, updated_at, id | organizations |
| `idempotency_keys` | org_id, user_id, key, request_hash, response, status_code, created_at | organizations, users |
| `integrations` | kind, enabled, config, secret, cursor, last_ok_at, last_error, org_id, created_at, updated_at, id | organizations |
| `jobs` | org_id, kind, payload, dedupe_key, status, run_at, attempts, max_attempts, lease_until, last_error, created_at, updated_at, id | organizations |
| `legal_holds` | document_id, reason, placed_by, released_by, released_at, org_id, created_at, updated_at, id | documents, organizations, users |
| `login_states` | state_hash, secret, expires_at, id |  |
| `node_executions` | instance_id, node_id, node_type, label, status, outcome, due_at, ended_at, org_id, created_at, updated_at, id | organizations, workflow_instances |
| `notifications` | user_id, kind, title, body, document_id, link, dedupe_key, read_at, org_id, created_at, updated_at, id | documents, organizations, users |
| `organizations` | name, settings, created_at, updated_at, id |  |
| `passkeys` | user_id, name, credential_id, public_key, sign_count, synced, last_used_at, org_id, created_at, updated_at, id | organizations, users |
| `rate_counters` | key, window, hits |  |
| `recipients` | document_id, role_key, name, email, user_id, position, action, status, auth_method, access_code_hash, token_hash, token_expires_at, session_epoch, otp_hash, otp_expires_at, due_days, viewed_at, completed_at, consent_at, consent_hash, delegated_from_id, org_id, created_at, updated_at, id | documents, organizations, recipients, users |
| `recurrences` | name, template_id, created_by, credential_id, cron, timezone, recipients, active, next_run_at, last_error, org_id, created_at, updated_at, id | api_credentials, organizations, templates, users |
| `report_files` | user_id, schedule_id, filename, blob_id, org_id, created_at, updated_at, id | blobs, organizations, report_schedules, users |
| `report_schedules` | user_id, name, report, format, filters, cron, timezone, active, next_run_at, org_id, created_at, updated_at, id | organizations, users |
| `retention_policies` | name, retain_days, description, is_default, org_id, created_at, updated_at, id | organizations |
| `roles` | key, name, description, system, permissions, org_id, created_at, updated_at, id | organizations |
| `saved_views` | user_id, name, query, org_id, created_at, updated_at, id | organizations, users |
| `send_batch_rows` | batch_id, row_number, data, status, error, document_id, org_id, created_at, updated_at, id | documents, organizations, send_batches |
| `send_batches` | name, template_version_id, created_by, credential_id, total, org_id, created_at, updated_at, id | api_credentials, organizations, template_versions, users |
| `signature_events` | org_id, document_id, recipient_id, task_id, user_id, occurred_at, round, action, comment, signer_name, signer_email, auth_method, method, ip, user_agent, timezone, consent_hash, sha256_before, sha256_after, certificate, id | documents, organizations, recipients, users, workflow_tasks |
| `signature_profiles` | user_id, kind, method, style, blob_id, is_default, org_id, created_at, updated_at, id | blobs, organizations, users |
| `template_versions` | template_id, number, status, blob_id, sha256, pages, roles, fields, defaults, created_by, submitted_by, published_by, published_at, org_id, created_at, updated_at, id | blobs, organizations, templates, users |
| `templates` | name, description, category, owner_id, department_id, shared, active, org_id, created_at, updated_at, id | departments, organizations, users |
| `trusted_certificates` | name, kind, fingerprint, pem, not_after, added_by, org_id, created_at, updated_at, id | organizations, users |
| `user_permissions` | org_id, user_id, permission, effect | organizations, users |
| `user_roles` | org_id, user_id, role_id | organizations, roles, users |
| `users` | email, full_name, first_name, last_name, job_title, employee_number, department_id, manager_id, status, kind, timezone, password_hash, must_change_password, external_subject, external_id, deprovisioned_at, totp_secret, totp_enabled_at, totp_step, recovery_codes, failed_logins, locked_until, last_login_at, prefs, org_id, created_at, updated_at, id | departments, organizations, users |
| `webhook_deliveries` | webhook_id, event, payload, status_code, delivered_at, error, org_id, created_at, updated_at, id | organizations, webhooks |
| `webhooks` | url, events, secret, active, created_by, org_id, created_at, updated_at, id | organizations, users |
| `workflow_definitions` | name, description, category, active, created_by, org_id, created_at, updated_at, id | organizations, users |
| `workflow_instances` | document_id, version_id, round, status, graph, context, ended_at, org_id, created_at, updated_at, id | documents, organizations, workflow_versions |
| `workflow_tasks` | document_id, execution_id, recipient_id, kind, position, status, outcome, opened_at, due_at, decided_at, escalated_at, org_id, created_at, updated_at, id | documents, node_executions, organizations, recipients |
| `workflow_versions` | definition_id, number, status, graph, published_at, published_by, org_id, created_at, updated_at, id | organizations, users, workflow_definitions |
