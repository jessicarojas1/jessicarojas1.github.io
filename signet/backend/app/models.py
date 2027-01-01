"""Database models. Every tenant table carries org_id and is covered by row-level security."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Computed,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

TS = DateTime(timezone=True)


class Base(DeclarativeBase):
    metadata = MetaData(
        naming_convention={
            "ix": "ix_%(table_name)s_%(column_0_N_name)s",
            "uq": "uq_%(table_name)s_%(column_0_N_name)s",
            "ck": "ck_%(table_name)s_%(constraint_name)s",
            "fk": "fk_%(table_name)s_%(column_0_name)s",
            "pk": "pk_%(table_name)s",
        }
    )
    type_annotation_map = {
        uuid.UUID: UUID(as_uuid=True),
        datetime: TS,
        dict[str, Any]: JSONB,
        list[Any]: JSONB,
        str: Text,
    }


def fk(target: str, ondelete: str = "RESTRICT", **kw: Any) -> Any:
    return mapped_column(ForeignKey(target, ondelete=ondelete), index=True, **kw)


def obj() -> Any:
    return mapped_column(JSONB, default=dict, server_default=text("'{}'::jsonb"))


def arr() -> Any:
    return mapped_column(JSONB, default=list, server_default=text("'[]'::jsonb"))


def flag(value: bool = False) -> Any:
    return mapped_column(default=value, server_default=text("true" if value else "false"))


def num(value: int = 0) -> Any:
    return mapped_column(default=value, server_default=text(str(value)))


def one_of(column: str, *values: str) -> CheckConstraint:
    allowed = ", ".join(f"'{v}'" for v in values)
    return CheckConstraint(f"{column} IN ({allowed})", name=column)


class Id:
    id: Mapped[uuid.UUID] = mapped_column(
        primary_key=True, default=uuid.uuid4, server_default=text("gen_random_uuid()")
    )


class Stamped(Id):
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())


class Tenant(Stamped):
    org_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT"), index=True
    )


# ---------------------------------------------------------------- organization and identity


class Organization(Stamped, Base):
    __tablename__ = "organizations"
    name: Mapped[str]
    settings: Mapped[dict[str, Any]] = obj()


class BusinessUnit(Tenant, Base):
    __tablename__ = "business_units"
    __table_args__ = (UniqueConstraint("org_id", "name"),)
    name: Mapped[str]


class Department(Tenant, Base):
    __tablename__ = "departments"
    __table_args__ = (UniqueConstraint("org_id", "name"),)
    name: Mapped[str]
    business_unit_id: Mapped[uuid.UUID | None] = fk("business_units.id", "SET NULL")
    head_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL", use_alter=True), index=True
    )


class User(Tenant, Base):
    __tablename__ = "users"
    __table_args__ = (
        one_of("status", "active", "disabled"),
        one_of("kind", "person", "service", "emergency"),
        Index("uq_users_email_lower", text("lower(email)"), unique=True),
        Index("uq_users_external_subject", "external_subject", unique=True),
    )
    email: Mapped[str]
    full_name: Mapped[str]
    first_name: Mapped[str | None]
    last_name: Mapped[str | None]
    job_title: Mapped[str | None]
    employee_number: Mapped[str | None]
    department_id: Mapped[uuid.UUID | None] = fk("departments.id", "SET NULL")
    manager_id: Mapped[uuid.UUID | None] = fk("users.id", "SET NULL")
    status: Mapped[str] = mapped_column(default="active", server_default="active")
    kind: Mapped[str] = mapped_column(default="person", server_default="person")
    timezone: Mapped[str] = mapped_column(default="UTC", server_default="UTC")
    password_hash: Mapped[str | None]
    must_change_password: Mapped[bool] = flag()
    external_subject: Mapped[str | None]
    external_id: Mapped[str | None] = mapped_column(index=True)  # the directory's own identifier
    deprovisioned_at: Mapped[datetime | None]
    totp_secret: Mapped[str | None]
    totp_enabled_at: Mapped[datetime | None]
    totp_step: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0")
    recovery_codes: Mapped[list[Any]] = arr()  # hashes
    failed_logins: Mapped[int] = num()
    locked_until: Mapped[datetime | None]
    last_login_at: Mapped[datetime | None]
    prefs: Mapped[dict[str, Any]] = obj()
    department: Mapped[Department | None] = relationship(foreign_keys=[department_id])
    roles: Mapped[list[Role]] = relationship(
        secondary="user_roles", order_by="Role.name", viewonly=True
    )


class Passkey(Tenant, Base):
    """A device's public key. Exists only while the person also uses two-step sign-in."""

    __tablename__ = "passkeys"
    user_id: Mapped[uuid.UUID] = fk("users.id", "CASCADE")
    name: Mapped[str]
    credential_id: Mapped[str] = mapped_column(unique=True)
    public_key: Mapped[str]
    sign_count: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0")
    synced: Mapped[bool] = flag()  # kept in a password manager, so more than one device has it
    last_used_at: Mapped[datetime | None]


class Group(Tenant, Base):
    __tablename__ = "groups"
    __table_args__ = (UniqueConstraint("org_id", "name"),)
    name: Mapped[str]
    external_id: Mapped[str | None] = mapped_column(index=True)
    provisioned: Mapped[bool] = flag()  # managed by the directory through SCIM
    role_id: Mapped[uuid.UUID | None] = fk("roles.id", "SET NULL")


class GroupMember(Base):
    __tablename__ = "group_members"
    org_id: Mapped[uuid.UUID] = fk("organizations.id")
    group_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("groups.id", ondelete="CASCADE"), primary_key=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True, index=True
    )


class Role(Tenant, Base):
    __tablename__ = "roles"
    __table_args__ = (UniqueConstraint("org_id", "key"),)
    key: Mapped[str]
    name: Mapped[str]
    description: Mapped[str | None]
    system: Mapped[bool] = flag()
    permissions: Mapped[list[Any]] = arr()


class UserRole(Base):
    __tablename__ = "user_roles"
    org_id: Mapped[uuid.UUID] = fk("organizations.id")
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    role_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("roles.id", ondelete="CASCADE"), primary_key=True, index=True
    )


class UserPermission(Base):
    """Explicit grant or denial for one person. Denials win over every role."""

    __tablename__ = "user_permissions"
    __table_args__ = (one_of("effect", "allow", "deny"),)
    org_id: Mapped[uuid.UUID] = fk("organizations.id")
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    permission: Mapped[str] = mapped_column(primary_key=True)
    effect: Mapped[str]


class AuthSession(Tenant, Base):
    __tablename__ = "auth_sessions"
    user_id: Mapped[uuid.UUID] = fk("users.id", "CASCADE")
    refresh_hash: Mapped[str] = mapped_column(unique=True)
    previous_hash: Mapped[str | None] = mapped_column(index=True)
    rotated_at: Mapped[datetime | None]
    last_seen_at: Mapped[datetime] = mapped_column(server_default=func.now())
    expires_at: Mapped[datetime]
    revoked_at: Mapped[datetime | None]
    auth_method: Mapped[str]
    ip: Mapped[str | None]
    user_agent: Mapped[str | None]


class LoginState(Id, Base):
    """Short-lived state of a single sign-on or passkey. The tenant is not known yet."""

    __tablename__ = "login_states"
    state_hash: Mapped[str] = mapped_column(unique=True)
    secret: Mapped[str]
    expires_at: Mapped[datetime]


class RateCounter(Base):
    __tablename__ = "rate_counters"
    key: Mapped[str] = mapped_column(primary_key=True)
    window: Mapped[datetime] = mapped_column(primary_key=True)
    hits: Mapped[int] = num()


# ---------------------------------------------------------------- governance


class Classification(Tenant, Base):
    __tablename__ = "classifications"
    __table_args__ = (UniqueConstraint("org_id", "key"),)
    key: Mapped[str]
    name: Mapped[str]
    rank: Mapped[int] = num()
    enabled: Mapped[bool] = flag(True)
    policy: Mapped[dict[str, Any]] = obj()


class RetentionPolicy(Tenant, Base):
    __tablename__ = "retention_policies"
    __table_args__ = (
        UniqueConstraint("org_id", "name"),
        CheckConstraint("retain_days > 0", name="retain_days"),
    )
    name: Mapped[str]
    retain_days: Mapped[int]
    description: Mapped[str | None]
    is_default: Mapped[bool] = flag()


class Holiday(Tenant, Base):
    __tablename__ = "holidays"
    __table_args__ = (UniqueConstraint("org_id", "day"),)
    day: Mapped[date]
    name: Mapped[str]


# ---------------------------------------------------------------- storage and documents


class Blob(Tenant, Base):
    __tablename__ = "blobs"
    key: Mapped[str] = mapped_column(unique=True)
    size: Mapped[int] = mapped_column(BigInteger)
    sha256: Mapped[str] = mapped_column(String(64))
    content_type: Mapped[str]
    wrapped_key: Mapped[str]
    deleted_at: Mapped[datetime | None]


DOCUMENT_STATUSES = (
    "draft", "preparing", "ready_to_send", "sent", "viewed", "pending_review", "pending_approval",
    "pending_signature", "partially_approved", "partially_signed", "changes_requested", "returned",
    "rejected", "expired", "completed", "declined", "recalled", "cancelled", "voided", "archived",
    "disposed",
)  # fmt: skip


class Document(Tenant, Base):
    __tablename__ = "documents"
    __table_args__ = (
        one_of("status", *DOCUMENT_STATUSES),
        one_of("routing", "sequential", "parallel"),
        Index("ix_documents_org_status", "org_id", "status"),
    )
    title: Mapped[str]
    description: Mapped[str | None]
    message: Mapped[str | None]
    doc_type: Mapped[str | None]
    status: Mapped[str] = mapped_column(default="draft", server_default="draft")
    routing: Mapped[str] = mapped_column(default="sequential", server_default="sequential")
    owner_id: Mapped[uuid.UUID] = fk("users.id")
    created_by: Mapped[uuid.UUID] = fk("users.id")
    department_id: Mapped[uuid.UUID | None] = fk("departments.id", "SET NULL")
    classification_id: Mapped[uuid.UUID] = fk("classifications.id")
    amount: Mapped[Decimal | None] = mapped_column(Numeric(18, 2))
    currency: Mapped[str | None]
    doc_metadata: Mapped[dict[str, Any]] = mapped_column(
        "metadata", JSONB, default=dict, server_default=text("'{}'::jsonb")
    )
    effective_date: Mapped[date | None]
    expiration_date: Mapped[date | None]
    due_at: Mapped[datetime | None]
    round: Mapped[int] = num(1)
    workflow_version_id: Mapped[uuid.UUID | None] = fk("workflow_versions.id")
    template_version_id: Mapped[uuid.UUID | None] = fk("template_versions.id")
    batch_id: Mapped[uuid.UUID | None] = fk("send_batches.id", "SET NULL")
    current_version_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("document_versions.id", use_alter=True, ondelete="RESTRICT")
    )
    certificate_version_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("document_versions.id", use_alter=True, ondelete="RESTRICT")
    )
    finalizing: Mapped[bool] = flag()
    sent_at: Mapped[datetime | None]
    completed_at: Mapped[datetime | None]
    archived_at: Mapped[datetime | None]
    closed_reason: Mapped[str | None]
    retention_policy_id: Mapped[uuid.UUID | None] = fk("retention_policies.id", "SET NULL")
    retain_until: Mapped[date | None]
    verification_code: Mapped[str] = mapped_column(unique=True)
    search_text: Mapped[str | None] = mapped_column(deferred=True)
    # Precomputed instead of indexed: row-level security keeps PostgreSQL from using a GIN index
    # here, because the text match operator is not leakproof. A search scans one organization.
    search_vector: Mapped[Any] = mapped_column(
        TSVECTOR,
        Computed(
            "to_tsvector('simple', title || ' ' || coalesce(search_text, ''))", persisted=True
        ),
        deferred=True,
    )
    owner: Mapped[User] = relationship(foreign_keys=[owner_id])
    department: Mapped[Department | None] = relationship()
    classification: Mapped[Classification] = relationship()
    versions: Mapped[list[DocumentVersion]] = relationship(
        foreign_keys="DocumentVersion.document_id", order_by="DocumentVersion.number"
    )
    current_version: Mapped[DocumentVersion | None] = relationship(
        foreign_keys=[current_version_id], post_update=True
    )
    fields: Mapped[list[DocumentField]] = relationship(
        order_by="(DocumentField.page, DocumentField.y, DocumentField.x)"
    )
    recipients: Mapped[list[Recipient]] = relationship(
        order_by="(Recipient.position, Recipient.created_at)"
    )


class DocumentVersion(Tenant, Base):
    __tablename__ = "document_versions"
    __table_args__ = (
        UniqueConstraint("document_id", "number"),
        one_of("kind", "original", "edited", "prepared", "revision", "final", "certificate"),
    )
    document_id: Mapped[uuid.UUID] = fk("documents.id")
    number: Mapped[int]
    kind: Mapped[str]
    note: Mapped[str | None]
    blob_id: Mapped[uuid.UUID] = fk("blobs.id")
    sha256: Mapped[str] = mapped_column(String(64), index=True)
    size: Mapped[int] = mapped_column(BigInteger)
    pages: Mapped[list[Any]] = arr()
    signatures: Mapped[list[Any]] = arr()
    created_by: Mapped[uuid.UUID | None] = fk("users.id")
    blob: Mapped[Blob] = relationship()


class Recipient(Tenant, Base):
    __tablename__ = "recipients"
    __table_args__ = (
        one_of("action", "sign", "approve", "review", "acknowledge", "cc", "observe"),
        one_of(
            "status",
            "waiting",
            "active",
            "viewed",
            "completed",
            "declined",
            "skipped",
            "delegated",
            "removed",
        ),
        one_of("auth_method", "account", "link", "email_otp", "access_code"),
    )
    document_id: Mapped[uuid.UUID] = fk("documents.id")
    role_key: Mapped[str]
    name: Mapped[str]
    email: Mapped[str]
    user_id: Mapped[uuid.UUID | None] = fk("users.id")
    position: Mapped[int] = num(1)
    action: Mapped[str] = mapped_column(default="sign", server_default="sign")
    status: Mapped[str] = mapped_column(default="waiting", server_default="waiting")
    auth_method: Mapped[str] = mapped_column(default="account", server_default="account")
    access_code_hash: Mapped[str | None]
    token_hash: Mapped[str | None] = mapped_column(unique=True)
    token_expires_at: Mapped[datetime | None]
    session_epoch: Mapped[int] = num()
    otp_hash: Mapped[str | None]
    otp_expires_at: Mapped[datetime | None]
    due_days: Mapped[int | None]
    viewed_at: Mapped[datetime | None]
    completed_at: Mapped[datetime | None]
    consent_at: Mapped[datetime | None]
    consent_hash: Mapped[str | None]
    delegated_from_id: Mapped[uuid.UUID | None] = fk("recipients.id")
    user: Mapped[User | None] = relationship()


class DocumentField(Tenant, Base):
    __tablename__ = "document_fields"
    __table_args__ = (
        CheckConstraint(
            "x >= 0 AND y >= 0 AND w > 0 AND h > 0 AND x + w <= 1.0001 AND y + h <= 1.0001",
            name="bounds",
        ),
    )
    document_id: Mapped[uuid.UUID] = fk("documents.id")
    recipient_id: Mapped[uuid.UUID | None] = fk("recipients.id")
    key: Mapped[str]
    label: Mapped[str | None]
    type: Mapped[str]
    page: Mapped[int]
    x: Mapped[float]
    y: Mapped[float]
    w: Mapped[float]
    h: Mapped[float]
    required: Mapped[bool] = flag(True)
    config: Mapped[dict[str, Any]] = obj()
    source_name: Mapped[str | None]
    value: Mapped[str | None]
    filled_at: Mapped[datetime | None]


class DocumentAttachment(Tenant, Base):
    __tablename__ = "document_attachments"
    document_id: Mapped[uuid.UUID] = fk("documents.id")
    recipient_id: Mapped[uuid.UUID | None] = fk("recipients.id")
    field_id: Mapped[uuid.UUID | None] = fk("document_fields.id", "SET NULL")
    blob_id: Mapped[uuid.UUID] = fk("blobs.id")
    filename: Mapped[str]
    uploaded_by: Mapped[uuid.UUID | None] = fk("users.id")
    blob: Mapped[Blob] = relationship()


class DocumentShare(Tenant, Base):
    __tablename__ = "document_shares"
    __table_args__ = (
        one_of("level", "view", "manage"),
        CheckConstraint("(user_id IS NULL) <> (group_id IS NULL)", name="target"),
        UniqueConstraint("document_id", "user_id", "group_id", postgresql_nulls_not_distinct=True),
    )
    document_id: Mapped[uuid.UUID] = fk("documents.id")
    user_id: Mapped[uuid.UUID | None] = fk("users.id", "CASCADE")
    group_id: Mapped[uuid.UUID | None] = fk("groups.id", "CASCADE")
    level: Mapped[str]


class Favorite(Base):
    __tablename__ = "favorites"
    org_id: Mapped[uuid.UUID] = fk("organizations.id")
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    document_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"), primary_key=True, index=True
    )


class SavedView(Tenant, Base):
    __tablename__ = "saved_views"
    user_id: Mapped[uuid.UUID] = fk("users.id", "CASCADE")
    name: Mapped[str]
    query: Mapped[dict[str, Any]] = obj()


class LegalHold(Tenant, Base):
    __tablename__ = "legal_holds"
    document_id: Mapped[uuid.UUID] = fk("documents.id")
    reason: Mapped[str]
    placed_by: Mapped[uuid.UUID] = fk("users.id")
    released_by: Mapped[uuid.UUID | None] = fk("users.id")
    released_at: Mapped[datetime | None]


# ---------------------------------------------------------------- signatures


class SignatureProfile(Tenant, Base):
    __tablename__ = "signature_profiles"
    __table_args__ = (
        one_of("kind", "signature", "initials"),
        one_of("method", "typed", "drawn", "uploaded"),
    )
    user_id: Mapped[uuid.UUID] = fk("users.id", "CASCADE")
    kind: Mapped[str]
    method: Mapped[str]
    style: Mapped[str | None]
    blob_id: Mapped[uuid.UUID] = fk("blobs.id")
    is_default: Mapped[bool] = flag()
    blob: Mapped[Blob] = relationship()


class Disclosure(Id, Base):
    """The exact wording of a consent or privacy text. Evidence names it by its hash."""

    __tablename__ = "disclosures"
    __table_args__ = (
        UniqueConstraint("org_id", "kind", "sha256"),
        one_of("kind", "consent", "privacy"),
    )
    org_id: Mapped[uuid.UUID] = fk("organizations.id")
    kind: Mapped[str]
    sha256: Mapped[str]
    text: Mapped[str]
    created_at: Mapped[datetime]


class SignatureEvent(Id, Base):
    """Evidence of one completed signing or approval. Never updated (database trigger)."""

    __tablename__ = "signature_events"
    org_id: Mapped[uuid.UUID] = fk("organizations.id")
    document_id: Mapped[uuid.UUID] = fk("documents.id")
    recipient_id: Mapped[uuid.UUID] = fk("recipients.id")
    task_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workflow_tasks.id"), unique=True)
    user_id: Mapped[uuid.UUID | None] = fk("users.id")
    occurred_at: Mapped[datetime]
    round: Mapped[int]
    action: Mapped[str]
    comment: Mapped[str | None]
    signer_name: Mapped[str]
    signer_email: Mapped[str]
    auth_method: Mapped[str]
    method: Mapped[str | None]
    ip: Mapped[str | None]
    user_agent: Mapped[str | None]
    timezone: Mapped[str | None]
    consent_hash: Mapped[str | None]
    sha256_before: Mapped[str]
    sha256_after: Mapped[str]
    certificate: Mapped[dict[str, Any] | None] = mapped_column(JSONB)


class DigitalSignSession(Tenant, Base):
    """A prepared PDF waiting for a signature made with the signer's own key."""

    __tablename__ = "digital_sign_sessions"
    document_id: Mapped[uuid.UUID] = fk("documents.id")
    recipient_id: Mapped[uuid.UUID] = fk("recipients.id")
    base_version_id: Mapped[uuid.UUID] = fk("document_versions.id")
    blob_id: Mapped[uuid.UUID] = fk("blobs.id")
    state: Mapped[dict[str, Any]] = obj()
    expires_at: Mapped[datetime]
    used_at: Mapped[datetime | None]
    blob: Mapped[Blob] = relationship()


class TrustedCertificate(Tenant, Base):
    __tablename__ = "trusted_certificates"
    __table_args__ = (
        one_of("kind", "root", "intermediate"),
        UniqueConstraint("org_id", "fingerprint"),
    )
    name: Mapped[str]
    kind: Mapped[str]
    fingerprint: Mapped[str]
    pem: Mapped[str]
    not_after: Mapped[datetime]
    added_by: Mapped[uuid.UUID | None] = fk("users.id")


# ---------------------------------------------------------------- workflow


class WorkflowDefinition(Tenant, Base):
    __tablename__ = "workflow_definitions"
    __table_args__ = (UniqueConstraint("org_id", "name"),)
    name: Mapped[str]
    description: Mapped[str | None]
    category: Mapped[str | None]
    active: Mapped[bool] = flag(True)
    created_by: Mapped[uuid.UUID | None] = fk("users.id")
    versions: Mapped[list[WorkflowVersion]] = relationship(order_by="WorkflowVersion.number")


class WorkflowVersion(Tenant, Base):
    __tablename__ = "workflow_versions"
    __table_args__ = (
        one_of("status", "draft", "published", "retired"),
        UniqueConstraint("definition_id", "number"),
        Index(
            "uq_workflow_versions_one_draft", "definition_id", unique=True,
            postgresql_where=text("status = 'draft'"),
        ),
    )  # fmt: skip
    definition_id: Mapped[uuid.UUID] = fk("workflow_definitions.id")
    number: Mapped[int]
    status: Mapped[str] = mapped_column(default="draft", server_default="draft")
    graph: Mapped[dict[str, Any]] = obj()
    published_at: Mapped[datetime | None]
    published_by: Mapped[uuid.UUID | None] = fk("users.id")
    definition: Mapped[WorkflowDefinition] = relationship(viewonly=True)


class WorkflowInstance(Tenant, Base):
    __tablename__ = "workflow_instances"
    __table_args__ = (
        one_of("status", "running", "completed", "stopped"),
        UniqueConstraint("document_id", "round"),
    )
    document_id: Mapped[uuid.UUID] = fk("documents.id")
    version_id: Mapped[uuid.UUID | None] = fk("workflow_versions.id")
    round: Mapped[int]
    status: Mapped[str] = mapped_column(default="running", server_default="running")
    graph: Mapped[dict[str, Any]] = obj()
    context: Mapped[dict[str, Any]] = obj()
    ended_at: Mapped[datetime | None]


class NodeExecution(Tenant, Base):
    __tablename__ = "node_executions"
    __table_args__ = (
        one_of("status", "active", "completed", "skipped", "stopped"),
        Index(
            "uq_node_executions_one_active", "instance_id", "node_id", unique=True,
            postgresql_where=text("status = 'active'"),
        ),
    )  # fmt: skip
    instance_id: Mapped[uuid.UUID] = fk("workflow_instances.id")
    node_id: Mapped[str]
    node_type: Mapped[str]
    label: Mapped[str | None]
    status: Mapped[str] = mapped_column(default="active", server_default="active")
    outcome: Mapped[str | None]
    due_at: Mapped[datetime | None] = mapped_column(index=True)
    ended_at: Mapped[datetime | None]


class WorkflowTask(Tenant, Base):
    __tablename__ = "workflow_tasks"
    __table_args__ = (
        one_of("status", "queued", "open", "done", "skipped", "stopped"),
        UniqueConstraint("execution_id", "recipient_id"),
        Index("ix_workflow_tasks_open_due", "due_at", postgresql_where=text("status = 'open'")),
    )
    document_id: Mapped[uuid.UUID] = fk("documents.id")
    execution_id: Mapped[uuid.UUID] = fk("node_executions.id")
    recipient_id: Mapped[uuid.UUID] = fk("recipients.id")
    kind: Mapped[str]
    position: Mapped[int] = num()
    status: Mapped[str] = mapped_column(default="queued", server_default="queued")
    outcome: Mapped[str | None]
    opened_at: Mapped[datetime | None]
    due_at: Mapped[datetime | None]
    decided_at: Mapped[datetime | None]
    escalated_at: Mapped[datetime | None]
    recipient: Mapped[Recipient] = relationship()
    execution: Mapped[NodeExecution] = relationship()


# ---------------------------------------------------------------- templates and bulk


class Template(Tenant, Base):
    __tablename__ = "templates"
    __table_args__ = (UniqueConstraint("org_id", "name"),)
    name: Mapped[str]
    description: Mapped[str | None]
    category: Mapped[str | None]
    owner_id: Mapped[uuid.UUID | None] = fk("users.id")
    department_id: Mapped[uuid.UUID | None] = fk("departments.id", "SET NULL")
    shared: Mapped[bool] = flag(True)
    active: Mapped[bool] = flag(True)
    versions: Mapped[list[TemplateVersion]] = relationship(order_by="TemplateVersion.number")


class TemplateVersion(Tenant, Base):
    __tablename__ = "template_versions"
    __table_args__ = (
        one_of("status", "draft", "submitted", "published", "retired"),
        UniqueConstraint("template_id", "number"),
    )
    template_id: Mapped[uuid.UUID] = fk("templates.id")
    number: Mapped[int]
    status: Mapped[str] = mapped_column(default="draft", server_default="draft")
    blob_id: Mapped[uuid.UUID] = fk("blobs.id")
    sha256: Mapped[str] = mapped_column(String(64))
    pages: Mapped[list[Any]] = arr()
    roles: Mapped[list[Any]] = arr()
    fields: Mapped[list[Any]] = arr()
    defaults: Mapped[dict[str, Any]] = obj()
    created_by: Mapped[uuid.UUID | None] = fk("users.id")
    submitted_by: Mapped[uuid.UUID | None] = fk("users.id")
    published_by: Mapped[uuid.UUID | None] = fk("users.id")
    published_at: Mapped[datetime | None]
    blob: Mapped[Blob] = relationship()
    template: Mapped[Template] = relationship(viewonly=True)


class SendBatch(Tenant, Base):
    __tablename__ = "send_batches"
    name: Mapped[str]
    template_version_id: Mapped[uuid.UUID] = fk("template_versions.id")
    created_by: Mapped[uuid.UUID] = fk("users.id")
    credential_id: Mapped[uuid.UUID | None] = fk("api_credentials.id", "SET NULL")
    total: Mapped[int]


class SendBatchRow(Tenant, Base):
    __tablename__ = "send_batch_rows"
    __table_args__ = (
        one_of("status", "queued", "sent", "failed"),
        UniqueConstraint("batch_id", "row_number"),
    )
    batch_id: Mapped[uuid.UUID] = fk("send_batches.id")
    row_number: Mapped[int]
    data: Mapped[dict[str, Any]] = obj()
    status: Mapped[str] = mapped_column(default="queued", server_default="queued")
    error: Mapped[str | None]
    document_id: Mapped[uuid.UUID | None] = fk("documents.id")


class Recurrence(Tenant, Base):
    __tablename__ = "recurrences"
    name: Mapped[str]
    template_id: Mapped[uuid.UUID] = fk("templates.id")
    created_by: Mapped[uuid.UUID] = fk("users.id")
    credential_id: Mapped[uuid.UUID | None] = fk("api_credentials.id", "SET NULL")
    cron: Mapped[str]
    timezone: Mapped[str]
    recipients: Mapped[dict[str, Any]] = obj()
    active: Mapped[bool] = flag(True)
    next_run_at: Mapped[datetime] = mapped_column(index=True)
    last_error: Mapped[str | None]


class ReportSchedule(Tenant, Base):
    __tablename__ = "report_schedules"
    user_id: Mapped[uuid.UUID] = fk("users.id", "CASCADE")
    name: Mapped[str]
    report: Mapped[str]
    format: Mapped[str]
    filters: Mapped[dict[str, Any]] = obj()
    cron: Mapped[str]
    timezone: Mapped[str]
    active: Mapped[bool] = flag(True)
    next_run_at: Mapped[datetime] = mapped_column(index=True)


class ReportFile(Tenant, Base):
    __tablename__ = "report_files"
    user_id: Mapped[uuid.UUID] = fk("users.id", "CASCADE")
    schedule_id: Mapped[uuid.UUID | None] = fk("report_schedules.id", "SET NULL")
    filename: Mapped[str]
    blob_id: Mapped[uuid.UUID] = fk("blobs.id")
    blob: Mapped[Blob] = relationship()


# ---------------------------------------------------------------- messaging, jobs, audit


class Notification(Tenant, Base):
    __tablename__ = "notifications"
    __table_args__ = (UniqueConstraint("user_id", "dedupe_key"),)
    user_id: Mapped[uuid.UUID] = fk("users.id", "CASCADE")
    kind: Mapped[str]
    title: Mapped[str]
    body: Mapped[str | None]
    document_id: Mapped[uuid.UUID | None] = fk("documents.id", "CASCADE")
    link: Mapped[str | None]
    dedupe_key: Mapped[str]
    read_at: Mapped[datetime | None]


class Job(Stamped, Base):
    __tablename__ = "jobs"
    __table_args__ = (
        one_of("status", "queued", "running", "done", "dead"),
        Index("ix_jobs_ready", "run_at", postgresql_where=text("status IN ('queued','running')")),
    )
    org_id: Mapped[uuid.UUID | None] = fk("organizations.id")
    kind: Mapped[str]
    payload: Mapped[dict[str, Any]] = obj()
    dedupe_key: Mapped[str | None] = mapped_column(unique=True)
    status: Mapped[str] = mapped_column(default="queued", server_default="queued")
    run_at: Mapped[datetime] = mapped_column(server_default=func.now())
    attempts: Mapped[int] = num()
    max_attempts: Mapped[int] = num(6)
    lease_until: Mapped[datetime | None]
    last_error: Mapped[str | None]


class AuditHead(Base):
    __tablename__ = "audit_heads"
    org_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"), primary_key=True)
    seq: Mapped[int] = mapped_column(BigInteger)
    hash: Mapped[str]
    mac: Mapped[str]


class AuditEvent(Id, Base):
    """Append-only, hash-chained per organization. Protected by database triggers."""

    __tablename__ = "audit_events"
    __table_args__ = (
        UniqueConstraint("org_id", "seq"),
        Index("ix_audit_events_target", "org_id", "target_type", "target_id"),
        Index("ix_audit_events_org_time", "org_id", "occurred_at"),
    )
    org_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    seq: Mapped[int] = mapped_column(BigInteger)
    occurred_at: Mapped[datetime]
    actor_type: Mapped[str]
    actor_id: Mapped[str | None] = mapped_column(index=True)
    actor_label: Mapped[str | None]
    action: Mapped[str] = mapped_column(index=True)
    target_type: Mapped[str | None]
    target_id: Mapped[str | None]
    ip: Mapped[str | None]
    auth_context: Mapped[str | None]
    correlation_id: Mapped[str | None]
    data: Mapped[dict[str, Any]] = obj()
    prev_hash: Mapped[str]
    hash: Mapped[str]


# ---------------------------------------------------------------- integrations and API


class Integration(Tenant, Base):
    __tablename__ = "integrations"
    __table_args__ = (UniqueConstraint("org_id", "kind"),)
    kind: Mapped[str]
    enabled: Mapped[bool] = flag()
    config: Mapped[dict[str, Any]] = obj()
    secret: Mapped[str | None]
    cursor: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0")
    last_ok_at: Mapped[datetime | None]
    last_error: Mapped[str | None]


class ApiCredential(Tenant, Base):
    __tablename__ = "api_credentials"
    name: Mapped[str]
    prefix: Mapped[str]
    token_hash: Mapped[str] = mapped_column(unique=True)
    user_id: Mapped[uuid.UUID] = fk("users.id", "CASCADE")
    scopes: Mapped[list[Any]] = arr()
    expires_at: Mapped[datetime]
    last_used_at: Mapped[datetime | None]
    revoked_at: Mapped[datetime | None]
    user: Mapped[User] = relationship()


class Webhook(Tenant, Base):
    __tablename__ = "webhooks"
    url: Mapped[str]
    events: Mapped[list[Any]] = arr()
    secret: Mapped[str]
    active: Mapped[bool] = flag(True)
    created_by: Mapped[uuid.UUID | None] = fk("users.id")


class WebhookDelivery(Tenant, Base):
    __tablename__ = "webhook_deliveries"
    webhook_id: Mapped[uuid.UUID] = fk("webhooks.id", "CASCADE")
    event: Mapped[str]
    payload: Mapped[dict[str, Any]] = obj()
    status_code: Mapped[int | None]
    delivered_at: Mapped[datetime | None]
    error: Mapped[str | None]


class IdempotencyKey(Base):
    __tablename__ = "idempotency_keys"
    org_id: Mapped[uuid.UUID] = fk("organizations.id")
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    key: Mapped[str] = mapped_column(primary_key=True)
    request_hash: Mapped[str]
    response: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    status_code: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now(), index=True)


# Recipients that no longer take part. They stay for the history of earlier rounds.
GONE = ("delegated", "removed")
NOT_TENANT = {"organizations", "login_states", "rate_counters", "jobs"}
IMMUTABLE = ("audit_events", "signature_events", "disclosures")
