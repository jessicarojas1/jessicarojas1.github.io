"""Create an organization with its roles, classifications, retention default and first admin."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.context import system_actor
from app.core.crypto import hash_password
from app.core.errors import conflict
from app.core.permissions import ROLES
from app.models import Classification, Organization, RetentionPolicy, Role, User, UserRole

from . import audit

CLASSIFICATIONS = [
    # CUI stays off until the organization confirms its environment is authorized for it.
    ("public", "Public", 0, True, {"allow_external": True, "allow_link_auth": True}),
    ("internal", "Internal", 1, True, {"allow_external": True, "allow_link_auth": False}),
    ("confidential", "Confidential", 2, True, {"allow_external": True, "allow_link_auth": False}),
    ("restricted", "Restricted", 3, True,
     {"allow_external": False, "allow_link_auth": False, "restrict_to_participants": True}),
    ("cui", "CUI", 4, False,
     {"allow_external": False, "allow_link_auth": False, "restrict_to_participants": True}),
]  # fmt: skip


def create_organization(
    db: Session, name: str, admin_email: str, admin_name: str, password: str | None
) -> tuple[Organization, User]:
    if db.scalar(select(User.id).where(User.email == admin_email.lower())):
        raise conflict("email_taken", "A user with this email already exists.")
    org = Organization(
        name=name,
        settings={
            "timezone": "UTC",
            "external_signing": True,
            "require_mfa": True,
            "legal": {"session_days": 180},
        },
    )
    db.add(org)
    db.flush()
    roles = {}
    for key, (label, description, permissions) in ROLES.items():
        roles[key] = Role(
            org_id=org.id, key=key, name=label, description=description, system=True,
            permissions=sorted(permissions),
        )  # fmt: skip
        db.add(roles[key])
    for key, label, rank, enabled, policy in CLASSIFICATIONS:
        db.add(
            Classification(
                org_id=org.id, key=key, name=label, rank=rank, enabled=enabled, policy=policy
            )
        )
    db.add(
        RetentionPolicy(
            org_id=org.id, name="Seven years", retain_days=2557, is_default=True,
            description="Starting point. Confirm the period with your records officer.",
        )
    )  # fmt: skip
    user = User(
        org_id=org.id, email=admin_email.lower(), full_name=admin_name,
        password_hash=hash_password(password) if password else None,
        must_change_password=bool(password),
    )  # fmt: skip
    db.add(user)
    db.flush()
    db.add(UserRole(org_id=org.id, user_id=user.id, role_id=roles["super_administrator"].id))
    audit.record(db, system_actor(org.id), "organization.created", "organization", org.id,
                 name=name, admin=user.email)  # fmt: skip
    return org, user
