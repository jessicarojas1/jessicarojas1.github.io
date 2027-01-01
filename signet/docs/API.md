# API

Base address: `https://<your Signet>/api/v1`. The complete, machine-readable description of every call is at
`/api/v1/openapi.json`. Import it into your API tool; Signet has no page for it.

## Sign in

Create a credential in Administration, API access. It belongs to a person, never has more rights than that
person, and is limited by its scopes:

| Scope | Allows |
|---|---|
| `documents:read` | Read documents, status, evidence; check a file |
| `documents:write` | Upload, prepare, share |
| `documents:send` | Send, also in bulk |
| `templates:read`, `templates:write` | Use; change |
| `workflows:read` | List and read workflows |
| `webhooks:manage` | Webhooks |
| `audit:read` | Audit log |
| `reports:read` | Reports |
| `scim:manage` | Provisioning, see [below](#provisioning-scim-20) |

    curl -H "Authorization: Bearer sgn_…" https://sign.example.com/api/v1/documents?size=20

A credential can never sign or approve, and only `scim:manage` administers people. It expires after at most a year.
To rotate it, create a second one, switch over, and revoke the first. **Revoking also stops the batches and schedules
that the credential started**; expiry does not. `GET /me` needs no scope and tells whose credential it is.

## Conventions

- Lists take `page` and `size`, and filters as named in the description.
- Times are UTC. Places of fields are fractions of the displayed page, from the top left.
- Send `Idempotency-Key` with a `POST` that must not happen twice. The same key and content return the first
  answer for 24 hours; the same key with other content is refused.
- Uploads and other bodies need a `Content-Length`. The default limit for files is 100 MB.
- 600 requests per minute. Beyond that: `429`, try again after a minute.

Errors:

    {"error": {"code": "document_changed", "message": "…", "details": null, "correlation_id": "…"}}

| Status | Meaning |
|---|---|
| 401, 403 | No or expired credential; missing right or scope |
| 404 | Does not exist, or you may not know that it does |
| 409 | The state does not allow it, or somebody was faster. Read again |
| 411, 413 | No length; too large |
| 422 | Invalid. `message` says what |
| 429 | Too many requests |

## Send a document

[`examples/send_document.py`](../examples/send_document.py) does all of this:

1. `POST /documents` with the form field `files`. The answer is `{"items": [{"id": …}]}`.
2. `PUT /documents/{id}/recipients` with the whole list.
3. `PUT /documents/{id}/fields` with the whole list.
4. `POST /documents/{id}/send`, with `{"workflow_version_id": …}` to use a workflow.
5. Wait for the webhook `document.completed`.
6. `GET /documents/{id}/versions/{number}/content`, with the `number` of `current_version`, and for the certificate.

Shorter, from a template: `POST /templates/{id}/use`

    {"title": "NDA for Lee", "send": true,
     "people": {"partner": {"name": "Lee Park", "email": "lee@example.com"}},
     "values": {"Company": "Example Ltd"}}

Other useful calls: `/documents/{id}/progress`, `/timeline`, `/evidence`, `/validate`; `/batches` for bulk
sending; `GET /verify/{code}?sha256=…`, which needs no credential.

When a title or type matches a legal rule with a warning, sending with an API credential goes ahead and the audit log records
`document.legal_warning`. Send `{"confirm_legal": true}` to record that electronic signing is allowed. A blocked kind returns
`422 legal_blocked`.

## Webhooks

Create them in Administration or with `POST /webhooks`. The secret is shown once. Signet sends `POST` with JSON
and these headers:

| Header | Content |
|---|---|
| `X-Signet-Event` | For example `document.completed` |
| `X-Signet-Delivery` | Id of the event. Repeated attempts have the same id |
| `X-Signet-Signature` | `t=<unix time>,v1=<HMAC-SHA-256 of "<t>.<body>" with the secret, in hex>` |

Check the signature over the raw body, refuse deliveries older than five minutes, and ignore ids you have seen.
[`examples/webhook_receiver.py`](../examples/webhook_receiver.py) does that. Answer with a 2xx status within
15 seconds. Otherwise Signet tries again, six times in all, with growing pauses, and then shows the job under
Health and jobs. Only public `https://` addresses are called, unless the operator allows private ones.

Events: `document.sent`, `.completed`, `.rejected`, `.declined`, `.changes_requested`, `.returned`, `.recalled`,
`.cancelled`, `.voided`, `.expired`; `recipient.viewed`, `.sign`, `.approve`, `.review`, `.acknowledge`, `.reject`,
`.decline`, `.request_changes`; `workflow.webhook`.

## Provisioning (SCIM 2.0)

Base address `https://<your Signet>/api/v1/scim/v2`, with `/Users`, `/Groups`, `/ServiceProviderConfig`,
`/ResourceTypes` and `/Schemas` (RFC 7643 and 7644). Setup: [ADMIN_GUIDE](ADMIN_GUIDE.md#provisioning).

- `userName` is the email address. Also kept: `displayName`, `name`, `title`, `externalId`, `active`, and of the
  enterprise extension `employeeNumber`, `department` and `manager`. Other attributes are ignored.
- Filters: `eq` on `userName`, `externalId`, `id` and `active`, and for groups on `displayName`, `externalId` and `id`.
- `PATCH` with `add`, `replace` and `remove`. No bulk, sorting, ETags or passwords.
- `DELETE` disables the person and removes roles, groups, grants and ways to sign in.
- Errors have the SCIM format.

## Versions

Within `/api/v1` fields and calls are added, not removed or changed. Ignore fields that you do not know.
