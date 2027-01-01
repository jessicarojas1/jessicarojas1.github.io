"""Permission catalogue and the built-in roles. Deny by default: unknown strings never match."""

from __future__ import annotations

CATALOG: dict[str, dict] = {
    "document": {
        "label": "Documents", "icon": "file-text",
        "actions": {
            "create": "Upload and prepare documents", "send": "Send documents for signing",
            "bulk_send": "Send in bulk from a template", "external": "Send to external recipients",
            "share": "Share documents", "transfer": "Transfer ownership of any visible document",
            "view_department": "Open all documents of their own department",
            "view_all": "Open every document, including contents",
            "view_metadata": "See titles and status of every document, not contents",
        },
    },
    "signing": {
        "label": "Signing", "icon": "pen-line",
        "actions": {
            "act": "Sign, approve and review when asked",
            "digital": "Sign with a personal certificate",
            "delegate": "Delegate their own tasks",
        },
    },
    "template": {
        "label": "Templates", "icon": "layout-template",
        "actions": {
            "view": "Use shared templates", "manage": "Create and edit templates",
            "publish": "Approve templates for use",
        },
    },
    "workflow": {
        "label": "Workflows", "icon": "workflow",
        "actions": {
            "view": "Use published workflows", "manage": "Design workflows",
            "publish": "Publish and activate workflows",
            "administer": "Reassign tasks and cancel running workflows",
        },
    },
    "report": {
        "label": "Reports", "icon": "bar-chart-3",
        "actions": {"view": "View reports", "export": "Export reports"},
    },
    "user": {
        "label": "People", "icon": "users",
        "actions": {
            "view": "View the user directory", "manage": "Create, edit and disable users",
            "structure": "Manage departments, business units and groups",
            "roles": "Assign roles and permissions", "review": "Run access reviews",
        },
    },
    "security": {
        "label": "Security", "icon": "shield",
        "actions": {
            "settings": "Change signing and external access policy",
            "certificates": "Manage trusted certificates",
            "api": "Manage API credentials and webhooks",
            "sessions": "View and revoke sessions",
        },
    },
    "compliance": {
        "label": "Compliance", "icon": "scale",
        "actions": {
            "classifications": "Manage classifications", "retention": "Manage retention policies",
            "holds": "Place and release legal holds",
            "legal": "Manage consent and privacy texts, document rules and signer data",
            "privacy": "Export what is stored about a person",
            "dispose": "Dispose of documents past retention",
            "audit_view": "View the audit log", "audit_export": "Export and verify the audit log",
        },
    },
    "system": {
        "label": "System", "icon": "server",
        "actions": {
            "health": "View system health", "jobs": "View and retry background jobs",
            "settings": "Change branding, calendar and general settings",
            "integrations": "Configure integrations",
        },
    },
}  # fmt: skip

ALL = frozenset(f"{m}.{a}" for m, d in CATALOG.items() for a in d["actions"])
_USER = {
    "document.create", "document.send", "document.external", "document.share", "signing.act",
    "signing.digital", "signing.delegate", "template.view", "workflow.view",
}  # fmt: skip


def _module(*names: str) -> set[str]:
    return {p for p in ALL if p.split(".")[0] in names}


# Administrators do not get document contents by default. That has to be granted on purpose.
ROLES: dict[str, tuple[str, str, set[str]]] = {
    "super_administrator": (
        "Super Administrator", "Everything except opening other people's documents",
        set(ALL) - {"document.view_all", "document.view_department"},
    ),
    "system_administrator": (
        "System Administrator", "Runs the platform: health, jobs, settings, integrations",
        _module("system") | {"user.view", "user.structure", "signing.act"},
    ),
    "security_administrator": (
        "Security Administrator", "Identity, access and signing security policy",
        _module("user", "security") | {"compliance.audit_view", "signing.act"},
    ),
    "compliance_administrator": (
        "Compliance Administrator", "Classification, retention, holds and audit evidence",
        _module("compliance") | {"document.view_metadata", "report.view", "report.export",
                                 "user.view", "user.review", "signing.act"},
    ),
    "workflow_administrator": (
        "Workflow Administrator", "Designs and operates workflows",
        _module("workflow") | {"template.view", "document.view_metadata", "report.view",
                               "user.view", "signing.act"},
    ),
    "template_administrator": (
        "Template Administrator", "Creates and publishes templates",
        _module("template") | {"workflow.view", "document.create", "user.view", "signing.act"},
    ),
    "department_administrator": (
        "Department Administrator", "Manages the documents of their own department",
        _USER | {"document.view_department", "document.bulk_send", "document.transfer",
                 "report.view", "user.view"},
    ),
    "document_manager": (
        "Document Manager", "Opens and manages all documents",
        _USER | {"document.view_all", "document.view_metadata", "document.bulk_send",
                 "document.transfer", "report.view", "report.export", "user.view"},
    ),
    "standard_user": ("Standard User", "Prepares, sends and signs documents", set(_USER)),
    "approver": (
        "Approver", "Approves and reviews documents",
        {"signing.act", "signing.digital", "signing.delegate"},
    ),
    "signer": ("Signer", "Signs documents they receive", {"signing.act", "signing.digital"}),
    "auditor": (
        "Auditor", "Reads the audit log and document status",
        {"compliance.audit_view", "compliance.audit_export", "document.view_metadata",
         "report.view", "report.export", "user.view", "user.review"},
    ),
    "read_only_user": ("Read-Only User", "Opens documents shared with them", set()),
}  # fmt: skip

# What an API credential may be limited to. Fails closed on unknown scopes.
SCOPES: dict[str, set[str]] = {
    "documents:read": {"document.view_all", "document.view_metadata", "document.view_department"},
    "documents:write": {"document.create", "document.share"},
    "documents:send": {"document.send", "document.external", "document.bulk_send"},
    "templates:read": {"template.view"},
    "templates:write": {"template.manage"},
    "workflows:read": {"workflow.view"},
    "webhooks:manage": {"security.api"},
    "audit:read": {"compliance.audit_view", "compliance.audit_export"},
    "reports:read": {"report.view", "report.export"},
    "scim:manage": {"user.view", "user.manage", "user.structure"},
}
