"""Administration: people, access, structure, governance, audit log and settings."""

from __future__ import annotations

import json
import re
import uuid
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from typing import Annotated, Any, Literal
from zoneinfo import available_timezones

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, EmailStr, Field, field_validator
from sqlalchemy import delete, func, or_, select
from sqlalchemy.orm import Session, selectinload

from app.core.config import settings
from app.core.context import Actor
from app.core.crypto import digest, hash_password, new_token
from app.core.errors import conflict, forbidden, invalid, not_found
from app.core.permissions import ALL, CATALOG, SCOPES
from app.models import (
    ApiCredential,
    AuditEvent,
    AuthSession,
    BusinessUnit,
    Classification,
    Department,
    Document,
    Group,
    GroupMember,
    Holiday,
    Job,
    LegalHold,
    Organization,
    Recurrence,
    RetentionPolicy,
    Role,
    User,
    UserPermission,
    UserRole,
)
from app.services import (
    access,
    audit,
    documents,
    integrations,
    mfa,
    notify,
    selfcheck,
    sessions,
)
from app.services.legal import DEFAULT_CONSENT
from app.services.notify import TEMPLATES

from .auth import PASSWORD_MIN, check_password_strength
from .deps import CurrentActor, Db, client_ip, people_only, rate_limit, requires

router = APIRouter(prefix="/api/v1/admin", tags=["admin"], dependencies=[Depends(people_only)])
SUPER = "super_administrator"


def can(permission: str) -> Any:
    return Annotated[Actor, Depends(requires(permission))]


def _own(db: Session, model: Any, item_id: uuid.UUID, actor: Actor, label: str) -> Any:
    row = db.get(model, item_id)
    if row is None or row.org_id != actor.org_id:
        raise not_found(label)
    return row


# ------------------------------------------------------------------ people


def user_out(u: User) -> dict[str, Any]:
    return {
        "id": u.id, "email": u.email, "full_name": u.full_name, "first_name": u.first_name,
        "last_name": u.last_name, "job_title": u.job_title, "employee_number": u.employee_number,
        "department_id": u.department_id, "department": u.department.name if u.department else None,
        "manager_id": u.manager_id, "status": u.status, "kind": u.kind, "timezone": u.timezone,
        "last_login_at": u.last_login_at, "mfa": u.totp_enabled_at is not None,
        "provisioned": u.external_id is not None, "sso": u.external_subject is not None,
        "sso_link_allowed": bool(u.prefs.get("sso_link_allowed")),
        "roles": [{"id": r.id, "key": r.key, "name": r.name} for r in u.roles],
    }  # fmt: skip


@router.get("/users")
def list_users(
    actor: can("user.view"), db: Db, q: str | None = None, status: str | None = None,
    page: Annotated[int, Query(ge=1)] = 1, size: Annotated[int, Query(ge=1, le=200)] = 100,
) -> dict[str, Any]:  # fmt: skip
    where = [User.org_id == actor.org_id]
    if q:
        needle = "%" + q.replace("%", r"\%").replace("_", r"\_") + "%"
        where.append(or_(User.full_name.ilike(needle), User.email.ilike(needle)))
    if status:
        where.append(User.status == status)
    total = db.scalar(select(func.count()).select_from(User).where(*where))
    rows = db.scalars(
        select(User).where(*where).order_by(User.full_name).offset((page - 1) * size).limit(size)
        .options(selectinload(User.roles), selectinload(User.department))
    )  # fmt: skip
    return {"items": [user_out(u) for u in rows], "total": total}


class UserBody(BaseModel):
    email: EmailStr
    full_name: str = Field(min_length=1, max_length=200)
    first_name: str | None = Field(None, max_length=100)
    last_name: str | None = Field(None, max_length=100)
    job_title: str | None = Field(None, max_length=200)
    employee_number: str | None = Field(None, max_length=60)
    department_id: uuid.UUID | None = None
    manager_id: uuid.UUID | None = None
    kind: Literal["person", "service", "emergency"] = "person"
    allow_sso_link: bool = False


class NewUser(UserBody):
    temporary_password: str | None = Field(None, min_length=PASSWORD_MIN, max_length=256)


def _check_refs(db: Session, actor: Actor, body: UserBody, user_id: uuid.UUID | None) -> None:
    if body.department_id:
        _own(db, Department, body.department_id, actor, "Department")
    check_manager(db, actor, body.manager_id, user_id)


def check_manager(
    db: Session, actor: Actor, manager_id: uuid.UUID | None, user_id: uuid.UUID | None
) -> None:
    seen, current = {user_id}, manager_id
    while current:
        if current in seen:
            raise invalid("manager_loop", "This manager reports to the same person.")
        seen.add(current)
        current = _own(db, User, current, actor, "Manager").manager_id


@router.post("/users", status_code=201)
def create_user(body: NewUser, actor: can("user.manage"), db: Db) -> dict[str, Any]:
    _check_refs(db, actor, body, None)
    if db.scalar(select(User.id).where(func.lower(User.email) == body.email.lower())):
        raise conflict("email_taken", "A user with this email already exists.")
    data = body.model_dump(exclude={"temporary_password", "email", "allow_sso_link"})
    user = User(org_id=actor.org_id, email=body.email.lower(), **data)
    if body.allow_sso_link:
        user.prefs = {"sso_link_allowed": True}
    if body.temporary_password:
        check_password_strength(body.temporary_password, user)
        user.password_hash, user.must_change_password = hash_password(body.temporary_password), True
    db.add(user)
    db.flush()
    audit.record(db, actor, "user.created", "user", user.id, email=user.email, kind=user.kind)
    return user_out(user)


@router.put("/users/{user_id}")
def update_user(user_id: uuid.UUID, body: UserBody, actor: can("user.manage"), db: Db
                ) -> dict[str, Any]:  # fmt: skip
    user = _own(db, User, user_id, actor, "User")
    _guard_super(db, actor, user)
    _check_refs(db, actor, body, user.id)
    if (body.email.lower(), body.kind) != (user.email, user.kind) or (
        body.allow_sso_link and not user.prefs.get("sso_link_allowed")
    ):
        _guard_identity(db, actor, user)
    if user.id == actor.user_id and body.department_id != user.department_id and actor.can(
            "document.view_department"):  # fmt: skip
        raise conflict("self", "Your department decides which documents you can open. Ask another "
                               "administrator to change it.")  # fmt: skip
    before = user_out(user)
    for key, value in body.model_dump(exclude={"allow_sso_link"}).items():
        setattr(user, key, value.lower() if key == "email" else value)
    user.prefs = {**user.prefs, "sso_link_allowed": body.allow_sso_link}
    db.flush()
    db.refresh(user)
    audit.record(db, actor, "user.updated", "user", user.id, before=before, after=user_out(user))
    return user_out(user)


def _is_super(db: Session, user_id: uuid.UUID) -> bool:
    return SUPER in access.role_permissions(db, user_id)[1]


def _guard_super(db: Session, actor: Actor, user: User) -> None:
    if _is_super(db, user.id) and SUPER not in actor.role_keys:
        raise forbidden("Only a super administrator can change a super administrator.")


def _guard_identity(db: Session, actor: Actor, user: User) -> None:
    """Whoever sets the password, address or sign-in method of an account can become its owner."""
    if SUPER not in actor.role_keys and access.effective(db, user)[0] - actor.permissions:
        raise forbidden("This account has permissions that you do not have. Ask a super "
                        "administrator to change how it signs in.")  # fmt: skip


def _keep_one_super(db: Session, actor: Actor, losing: uuid.UUID) -> None:
    left = db.scalar(
        select(func.count(func.distinct(User.id))).join(UserRole, UserRole.user_id == User.id)
        .join(Role, Role.id == UserRole.role_id)
        .where(User.org_id == actor.org_id, Role.key == SUPER, User.status == "active",
               User.id != losing)
    )  # fmt: skip
    if not left:
        raise conflict("last_super", "At least one active super administrator has to remain.")


class StatusBody(BaseModel):
    status: Literal["active", "disabled"]


@router.put("/users/{user_id}/status")
def set_status(user_id: uuid.UUID, body: StatusBody, actor: can("user.manage"), db: Db
               ) -> dict[str, Any]:  # fmt: skip
    user = _own(db, User, user_id, actor, "User")
    if user.id == actor.user_id:
        raise conflict("self", "You cannot change the status of your own account.")
    _guard_super(db, actor, user)
    change_status(db, actor, user, body.status)
    return user_out(user)


def change_status(db: Session, actor: Actor, user: User, status: str) -> None:
    if status == "disabled":
        if _is_super(db, user.id):
            _keep_one_super(db, actor, user.id)
        sessions.revoke_all(db, user.id)
        for credential in db.scalars(select(ApiCredential).where(
                ApiCredential.user_id == user.id, ApiCredential.revoked_at.is_(None))):  # fmt: skip
            credential.revoked_at = datetime.now(UTC)
    else:
        user.deprovisioned_at = None
    before, user.status = user.status, status
    user.failed_logins, user.locked_until = 0, None
    audit.record(db, actor, "user.status", "user", user.id, before=before, after=status)


class ResetBody(BaseModel):
    temporary_password: str = Field(min_length=PASSWORD_MIN, max_length=256)


@router.post("/users/{user_id}/password", status_code=204)
def reset_password(user_id: uuid.UUID, body: ResetBody, actor: can("user.manage"), db: Db) -> None:
    user = _own(db, User, user_id, actor, "User")
    if user.id == actor.user_id:
        raise conflict("self", "Change your own password from your profile.")
    _guard_super(db, actor, user)
    _guard_identity(db, actor, user)
    if user.external_subject:
        raise conflict("sso_account", "This person signs in through your identity provider. Reset "
                                      "the password there.")  # fmt: skip
    check_password_strength(body.temporary_password, user)
    user.password_hash, user.must_change_password = hash_password(body.temporary_password), True
    user.failed_logins, user.locked_until = 0, None
    sessions.revoke_all(db, user.id)
    audit.record(db, actor, "user.password_reset", "user", user.id)


@router.post("/users/{user_id}/password-link", status_code=204)
def send_password_link(user_id: uuid.UUID, actor: can("user.manage"), db: Db) -> None:
    """Let the person choose a password through their own mailbox, so nobody else learns it."""
    user = _own(db, User, user_id, actor, "User")
    if user.external_subject or user.kind == "service" or not settings.local_login:
        raise conflict("sso_account", "This account does not sign in with a password.")
    if user.status != "active":
        raise conflict("disabled", "This account is disabled.")
    rate_limit(f"password-link:{user.id}", 3)
    notify.password_link(db, user, new=user.password_hash is None)
    audit.record(db, actor, "user.password_link_sent", "user", user.id)


@router.delete("/users/{user_id}/mfa", status_code=204)
def reset_mfa(user_id: uuid.UUID, actor: can("user.manage"), db: Db) -> None:
    """For somebody who lost their phone and their recovery codes."""
    user = _own(db, User, user_id, actor, "User")
    if user.id == actor.user_id:
        raise conflict("self", "Turn off your own two-step sign-in from your profile.")
    _guard_super(db, actor, user)
    _guard_identity(db, actor, user)
    if not user.totp_enabled_at:
        raise conflict("mfa_off", "This person does not use two-step sign-in.")
    mfa.clear(db, user)
    sessions.revoke_all(db, user.id)
    audit.record(db, actor, "user.mfa_reset", "user", user.id)
    notify.alert(db, user, "Your two-step sign-in was reset",
                 "An administrator reset it. If you did not ask for this, tell them at once.",
                 "/profile", dedupe=f"mfa:{uuid.uuid4()}")  # fmt: skip


@router.delete("/users/{user_id}/sessions", status_code=204)
def end_sessions(user_id: uuid.UUID, actor: can("security.sessions"), db: Db) -> None:
    user = _own(db, User, user_id, actor, "User")
    sessions.revoke_all(db, user.id)
    audit.record(db, actor, "auth.sessions_revoked", "user", user.id)


# ------------------------------------------------------------------ roles and permissions


@router.get("/permissions")
def catalog(actor: can("user.view")) -> dict[str, Any]:
    return {"modules": CATALOG, "scopes": sorted(SCOPES)}


@router.get("/roles")
def roles(actor: can("user.view"), db: Db) -> list[dict[str, Any]]:
    rows = db.scalars(select(Role).where(Role.org_id == actor.org_id).order_by(Role.name))
    return [{"id": r.id, "key": r.key, "name": r.name, "description": r.description,
             "system": r.system, "permissions": r.permissions} for r in rows]  # fmt: skip


@router.get("/users/{user_id}/access")
def user_access(user_id: uuid.UUID, actor: can("user.view"), db: Db) -> dict[str, Any]:
    """Role defaults and explicit exceptions, kept apart so the editor can show both."""
    user = _own(db, User, user_id, actor, "User")
    defaults, _ = access.role_permissions(db, user.id)
    rows = db.scalars(select(UserPermission).where(UserPermission.user_id == user.id)).all()
    return {
        "role_ids": [r.id for r in user.roles], "defaults": sorted(defaults),
        "allow": sorted(r.permission for r in rows if r.effect == "allow"),
        "deny": sorted(r.permission for r in rows if r.effect == "deny"),
        "effective": sorted(access.effective(db, user)[0]),
    }  # fmt: skip


class AccessBody(BaseModel):
    role_ids: list[uuid.UUID] = Field(max_length=30)
    allow: list[str] = Field(default_factory=list, max_length=200)
    deny: list[str] = Field(default_factory=list, max_length=200)


@router.put("/users/{user_id}/access")
def set_access(user_id: uuid.UUID, body: AccessBody, actor: can("user.roles"), db: Db
               ) -> dict[str, Any]:  # fmt: skip
    user = _own(db, User, user_id, actor, "User")
    if user.id == actor.user_id:
        raise conflict("self", "You cannot change your own access. Ask another administrator.")
    _guard_super(db, actor, user)
    unknown = (set(body.allow) | set(body.deny)) - ALL
    if unknown or set(body.allow) & set(body.deny):
        raise invalid("permission", "The permission selection is not valid.")
    chosen = db.scalars(
        select(Role).where(Role.org_id == actor.org_id, Role.id.in_(body.role_ids))
    ).all()
    if len(chosen) != len(set(body.role_ids)):
        raise not_found("Role")
    before = user_access(user_id, actor, db)
    if SUPER not in actor.role_keys:
        # Nobody can hand out more than they hold.
        old = set(before["effective"])
        wanted = ({p for r in chosen for p in r.permissions} | set(body.allow)) - set(body.deny)
        extra = wanted - old - actor.permissions
        if extra or any(r.key == SUPER for r in chosen):
            raise forbidden("You can only grant permissions that you have yourself.")
    if _is_super(db, user.id) and not any(r.key == SUPER for r in chosen):
        _keep_one_super(db, actor, user.id)
    db.execute(delete(UserRole).where(UserRole.user_id == user.id))
    db.execute(delete(UserPermission).where(UserPermission.user_id == user.id))
    for role in chosen:
        db.add(UserRole(org_id=user.org_id, user_id=user.id, role_id=role.id))
    for effect, names in (("allow", body.allow), ("deny", body.deny)):
        for name in set(names):
            db.add(UserPermission(org_id=user.org_id, user_id=user.id, permission=name,
                                  effect=effect))  # fmt: skip
    db.flush()
    db.expire(user)
    after = user_access(user_id, actor, db)
    audit.record(db, actor, "user.access_changed", "user", user.id, before=before, after=after)
    return after


# ------------------------------------------------------------------ simple lists


class DepartmentBody(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    business_unit_id: uuid.UUID | None = None
    head_user_id: uuid.UUID | None = None


class NameBody(BaseModel):
    name: str = Field(min_length=1, max_length=120)


class GroupBody(NameBody):
    external_id: str | None = Field(None, max_length=200)
    role_id: uuid.UUID | None = None
    member_ids: list[uuid.UUID] = Field(default_factory=list, max_length=5000)


class ClassificationBody(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    enabled: bool
    allow_external: bool = False
    allow_link_auth: bool = False
    restrict_to_participants: bool = False
    block_download: bool = False
    block_export: bool = False
    allowed_departments: list[uuid.UUID] = Field(default_factory=list, max_length=200)
    confirm_cui_authorized: bool = False


class RetentionBody(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str | None = Field(None, max_length=1000)
    retain_days: int = Field(ge=1, le=36500)
    is_default: bool = False


class HolidayBody(BaseModel):
    day: date
    name: str = Field(min_length=1, max_length=120)


def _save(db: Session, actor: Actor, model: Any, item_id: uuid.UUID | None, values: dict[str, Any],
          label: str) -> Any:  # fmt: skip
    row = _own(db, model, item_id, actor, label) if item_id else model(org_id=actor.org_id)
    before = {k: getattr(row, k) for k in values} if item_id else None
    for key, value in values.items():
        setattr(row, key, value)
    db.add(row)
    db.flush()
    action = f"{model.__tablename__}.{'updated' if item_id else 'created'}"
    audit.record(db, actor, action, model.__tablename__, row.id, before=before, after=values)
    return row


def _remove(db: Session, actor: Actor, model: Any, item_id: uuid.UUID, label: str) -> None:
    row = _own(db, model, item_id, actor, label)
    db.delete(row)
    audit.record(db, actor, f"{model.__tablename__}.deleted", model.__tablename__, item_id,
                 name=getattr(row, "name", None))  # fmt: skip


@router.get("/structure")
def structure(actor: CurrentActor, db: Db) -> dict[str, Any]:
    """Names used by filters and pickers across the app."""

    def rows(model: Any) -> Any:
        return db.scalars(select(model).where(model.org_id == actor.org_id).order_by(model.name))

    members: dict[uuid.UUID, list[uuid.UUID]] = {}
    if actor.can("user.view"):
        for group_id, user_id in db.execute(select(GroupMember.group_id, GroupMember.user_id).where(
                GroupMember.org_id == actor.org_id)):  # fmt: skip
            members.setdefault(group_id, []).append(user_id)
    return {
        "departments": [{"id": d.id, "name": d.name, "business_unit_id": d.business_unit_id,
                         "head_user_id": d.head_user_id} for d in rows(Department)],
        "business_units": [{"id": b.id, "name": b.name} for b in rows(BusinessUnit)],
        "groups": [{"id": g.id, "name": g.name, "external_id": g.external_id,
                    "provisioned": g.provisioned, "role_id": g.role_id,
                    "member_ids": members.get(g.id, [])} for g in rows(Group)],
        "classifications": [
            {"id": c.id, "key": c.key, "name": c.name, "rank": c.rank, "enabled": c.enabled,
             "policy": c.policy}
            for c in db.scalars(select(Classification).where(
                Classification.org_id == actor.org_id).order_by(Classification.rank))
        ],
    }  # fmt: skip


@router.post("/departments", status_code=201)
@router.put("/departments/{item_id}")
def save_department(body: DepartmentBody, actor: can("user.structure"), db: Db,
                    item_id: uuid.UUID | None = None) -> dict[str, Any]:  # fmt: skip
    if body.business_unit_id:
        _own(db, BusinessUnit, body.business_unit_id, actor, "Business unit")
    if body.head_user_id:
        _own(db, User, body.head_user_id, actor, "User")
        old = _own(db, Department, item_id, actor, "Department").head_user_id if item_id else None
        if body.head_user_id == actor.user_id != old and not actor.can("user.roles"):
            raise conflict("self", "You cannot make yourself the head of a department.")
    return {"id": _save(db, actor, Department, item_id, body.model_dump(), "Department").id}


@router.delete("/departments/{item_id}", status_code=204)
def delete_department(item_id: uuid.UUID, actor: can("user.structure"), db: Db) -> None:
    _remove(db, actor, Department, item_id, "Department")


@router.post("/business-units", status_code=201)
@router.put("/business-units/{item_id}")
def save_unit(body: NameBody, actor: can("user.structure"), db: Db,
              item_id: uuid.UUID | None = None) -> dict[str, Any]:  # fmt: skip
    return {"id": _save(db, actor, BusinessUnit, item_id, body.model_dump(), "Business unit").id}


@router.delete("/business-units/{item_id}", status_code=204)
def delete_unit(item_id: uuid.UUID, actor: can("user.structure"), db: Db) -> None:
    _remove(db, actor, BusinessUnit, item_id, "Business unit")


@router.post("/groups", status_code=201)
@router.put("/groups/{item_id}")
def save_group(body: GroupBody, actor: can("user.structure"), db: Db,
               item_id: uuid.UUID | None = None) -> dict[str, Any]:  # fmt: skip
    current = _own(db, Group, item_id, actor, "Group") if item_id else None
    role_id = current.role_id if current else None
    if body.role_id != role_id or (role_id and item_id):
        actor.require("user.roles")  # membership of a group with a role grants permissions
    if body.role_id:
        role = _own(db, Role, body.role_id, actor, "Role")
        if SUPER not in actor.role_keys and (
            role.key == SUPER or set(role.permissions) - actor.permissions
        ):
            raise forbidden("You can only grant permissions that you have yourself.")
        if actor.user_id in body.member_ids:
            raise conflict("self", "You cannot add yourself to a group that has a role.")
    if actor.user_id in body.member_ids and not actor.can("user.roles"):
        # Documents can be shared with groups, so joining one can open documents.
        joined = select(GroupMember.user_id).where(GroupMember.group_id == item_id,
                                              GroupMember.user_id == actor.user_id)  # fmt: skip
        if item_id is None or db.scalar(joined) is None:
            raise conflict("self", "You cannot add yourself to a group.")
    people = set(db.scalars(select(User.id).where(User.org_id == actor.org_id,
                                                  User.id.in_(body.member_ids))))  # fmt: skip
    if people != set(body.member_ids):
        raise not_found("User")
    if current and current.provisioned and body.name != current.name:
        raise conflict("provisioned", "Your identity provider manages the name of this group.")
    row = _save(db, actor, Group, item_id, body.model_dump(exclude={"member_ids"}), "Group")
    db.execute(delete(GroupMember).where(GroupMember.group_id == row.id))
    for user_id in people:
        db.add(GroupMember(org_id=actor.org_id, group_id=row.id, user_id=user_id))
    audit.record(db, actor, "groups.members", "groups", row.id, members=sorted(map(str, people)))
    return {"id": row.id}


@router.delete("/groups/{item_id}", status_code=204)
def delete_group(item_id: uuid.UUID, actor: can("user.structure"), db: Db) -> None:
    _remove(db, actor, Group, item_id, "Group")


@router.put("/classifications/{item_id}")
def save_classification(item_id: uuid.UUID, body: ClassificationBody,
                        actor: can("compliance.classifications"), db: Db
                        ) -> dict[str, Any]:  # fmt: skip
    row = _own(db, Classification, item_id, actor, "Classification")
    if row.key == "cui" and body.enabled and not row.enabled and not body.confirm_cui_authorized:
        raise invalid("cui_confirmation",
                      "Confirm that this environment is authorized to process CUI.")  # fmt: skip
    policy = body.model_dump(mode="json", exclude={"name", "enabled", "confirm_cui_authorized"})
    values = {"name": body.name, "enabled": body.enabled, "policy": policy}
    if row.key == "cui" and body.enabled and not row.enabled:
        audit.record(db, actor, "classification.cui_authorized", "classifications", row.id)
    _save(db, actor, Classification, item_id, values, "Classification")
    return {"id": row.id}


@router.get("/retention-policies")
def retention(actor: CurrentActor, db: Db) -> list[dict[str, Any]]:
    rows = db.scalars(select(RetentionPolicy).where(RetentionPolicy.org_id == actor.org_id)
                      .order_by(RetentionPolicy.name))  # fmt: skip
    return [{"id": r.id, "name": r.name, "description": r.description,
             "retain_days": r.retain_days, "is_default": r.is_default} for r in rows]  # fmt: skip


@router.post("/retention-policies", status_code=201)
@router.put("/retention-policies/{item_id}")
def save_retention(body: RetentionBody, actor: can("compliance.retention"), db: Db,
                   item_id: uuid.UUID | None = None) -> dict[str, Any]:  # fmt: skip
    if body.is_default:
        for other in db.scalars(select(RetentionPolicy).where(
                RetentionPolicy.org_id == actor.org_id, RetentionPolicy.is_default)):  # fmt: skip
            other.is_default = False
    row = _save(db, actor, RetentionPolicy, item_id, body.model_dump(), "Retention policy")
    return {"id": row.id}


@router.get("/holidays")
def holidays(actor: CurrentActor, db: Db) -> list[dict[str, Any]]:
    rows = db.scalars(select(Holiday).where(Holiday.org_id == actor.org_id).order_by(Holiday.day))
    return [{"id": h.id, "day": h.day, "name": h.name} for h in rows]


@router.post("/holidays", status_code=201)
def add_holiday(body: HolidayBody, actor: can("system.settings"), db: Db) -> dict[str, Any]:
    return {"id": _save(db, actor, Holiday, None, body.model_dump(), "Holiday").id}


@router.delete("/holidays/{item_id}", status_code=204)
def delete_holiday(item_id: uuid.UUID, actor: can("system.settings"), db: Db) -> None:
    _remove(db, actor, Holiday, item_id, "Holiday")


class HoldBody(BaseModel):
    document_id: uuid.UUID
    reason: str = Field(min_length=3, max_length=2000)


@router.get("/holds")
def holds(actor: can("compliance.holds"), db: Db) -> list[dict[str, Any]]:
    rows = db.execute(
        select(LegalHold, Document.title).join(Document, Document.id == LegalHold.document_id)
        .where(LegalHold.org_id == actor.org_id).order_by(LegalHold.created_at.desc())
    )  # fmt: skip
    return [{"id": h.id, "document_id": h.document_id, "title": title, "reason": h.reason,
             "created_at": h.created_at, "released_at": h.released_at}
            for h, title in rows]  # fmt: skip


@router.post("/holds", status_code=201)
def place_hold(body: HoldBody, actor: can("compliance.holds"), db: Db) -> dict[str, Any]:
    doc = _own(db, Document, body.document_id, actor, "Document")
    row = LegalHold(org_id=actor.org_id, document_id=doc.id, reason=body.reason,
                    placed_by=actor.user_id)  # fmt: skip
    db.add(row)
    db.flush()
    audit.record(db, actor, "legal_hold.placed", "document", doc.id, reason=body.reason)
    return {"id": row.id}


@router.post("/holds/{hold_id}/release", status_code=204)
def release_hold(hold_id: uuid.UUID, actor: can("compliance.holds"), db: Db) -> None:
    row = _own(db, LegalHold, hold_id, actor, "Legal hold")
    if row.released_at is None:
        row.released_at, row.released_by = datetime.now(UTC), actor.user_id
        audit.record(db, actor, "legal_hold.released", "document", row.document_id)


# ------------------------------------------------------------------ audit


def _audit_filter(actor: Actor, action: str | None, target_id: str | None, who: str | None,
                  start: datetime | None, end: datetime | None) -> list[Any]:  # fmt: skip
    where: list[Any] = [AuditEvent.org_id == actor.org_id]
    if action:
        where.append(AuditEvent.action.startswith(action, autoescape=True))
    if target_id:
        where.append(AuditEvent.target_id == target_id)
    if who:
        where.append(AuditEvent.actor_label.icontains(who, autoescape=True))
    if start:
        where.append(AuditEvent.occurred_at >= start)
    if end:
        where.append(AuditEvent.occurred_at < end)
    return where


@router.get("/audit")
def audit_log(
    actor: can("compliance.audit_view"), db: Db, action: str | None = None,
    target_id: str | None = None, who: str | None = None, start: datetime | None = None,
    end: datetime | None = None, before: int | None = None,
    size: Annotated[int, Query(ge=1, le=200)] = 50,
) -> dict[str, Any]:  # fmt: skip
    where = _audit_filter(actor, action, target_id, who, start, end)
    if before:
        where.append(AuditEvent.seq < before)
    rows = db.scalars(
        select(AuditEvent).where(*where).order_by(AuditEvent.seq.desc()).limit(size + 1)
    ).all()
    items = [audit.event_dict(e) | {"hash": e.hash} for e in rows[:size]]
    return {"items": items, "next": items[-1]["seq"] if len(rows) > size else None}


@router.get("/audit/verify")
def verify_audit(actor: can("compliance.audit_export"), db: Db) -> dict[str, Any]:
    result = audit.verify(db, actor.org_id)
    audit.record(db, actor, "audit.verified", result_ok=result["ok"], checked=result["checked"])
    return result


@router.get("/audit/export")
def export_audit(
    actor: can("compliance.audit_export"), db: Db, start: datetime | None = None,
    end: datetime | None = None,
) -> StreamingResponse:  # fmt: skip
    """JSON Lines, oldest first, with hashes so a copy can be checked later."""
    audit.record(db, actor, "audit.exported", start=start, end=end)
    where = _audit_filter(actor, None, None, None, start, end)
    last = db.scalar(select(func.max(AuditEvent.seq)).where(*where)) or 0
    org_id = actor.org_id

    def lines() -> Iterator[str]:
        from app.core.db import SessionLocal

        with SessionLocal() as own:  # the request session has closed by the time this streams
            own.info["org_id"] = org_id
            query = select(AuditEvent).where(*where, AuditEvent.seq <= last)
            query = query.order_by(AuditEvent.seq).execution_options(yield_per=500)
            rows = own.scalars(query)
            for e in rows:
                yield json.dumps(audit.event_dict(e) | {"hash": e.hash}, ensure_ascii=False) + "\n"

    name = f"signet-audit-{datetime.now(UTC):%Y%m%d}.jsonl"
    headers = {"Content-Disposition": f'attachment; filename="{name}"'}
    return StreamingResponse(lines(), media_type="application/x-ndjson", headers=headers)


# ------------------------------------------------------------------ settings


class Branding(BaseModel):
    display_name: str | None = Field(None, max_length=80)
    logo_url: str | None = Field(None, max_length=700_000)
    accent: str | None = Field(None, pattern="^#[0-9a-fA-F]{6}$")
    email_footer: str | None = Field(None, max_length=500)

    @field_validator("logo_url")
    @classmethod
    def _logo(cls, value: str | None) -> str | None:
        if not value:
            return None
        inline = re.match(
            r"^data:image/(png|jpeg|gif|webp|svg\+xml);base64,[A-Za-z0-9+/=]+$", value
        )
        if not inline and not re.match(r"^https?://[^\s\"'<>]+$", value):
            raise ValueError("Use an http(s) address or an uploaded image")
        return value


class EmailTemplate(BaseModel):
    subject: str | None = Field(None, max_length=200)
    body: str | None = Field(None, max_length=4000)


class SettingsBody(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=200)
    timezone: str | None = None
    branding: Branding | None = None

    email_templates: dict[str, EmailTemplate] | None = None

    @field_validator("timezone")
    @classmethod
    def _zone(cls, value: str | None) -> str | None:
        if value is not None and value not in available_timezones():
            raise ValueError("Unknown time zone")
        return value

    @field_validator("email_templates")
    @classmethod
    def _kinds(cls, value: dict[str, EmailTemplate] | None) -> dict[str, EmailTemplate] | None:
        if value and set(value) - set(TEMPLATES):
            raise ValueError("Unknown message")
        if value and (t := value.get("otp")) and t.body and "{comment}" not in t.body:
            raise ValueError("The one-time code message must contain {comment}")
        return value


@router.get("/settings")
def get_settings(actor: can("system.settings"), db: Db) -> dict[str, Any]:
    org = db.get_one(Organization, actor.org_id)
    return {"name": org.name, "timezone": org.settings.get("timezone") or "UTC",
            "branding": org.settings.get("branding") or {},
            "email_templates": org.settings.get("email_templates") or {},
            "email_defaults": {k: {"subject": s, "body": b} for k, (s, b) in TEMPLATES.items()},
            }  # fmt: skip


@router.patch("/settings")
def patch_settings(body: SettingsBody, actor: can("system.settings"), db: Db) -> dict[str, Any]:
    org = db.get_one(Organization, actor.org_id, with_for_update=True)
    changes = body.model_dump(exclude_unset=True)
    if name := changes.pop("name", None):
        org.name = name
    org.settings = {**org.settings, **changes}
    db.flush()
    logged = {k: v for k, v in changes.items() if k != "branding"}
    audit.record(db, actor, "settings.updated", "organization", org.id, after=logged,
                 branding_changed="branding" in changes)  # fmt: skip
    return get_settings(actor, db)


class Reminders(BaseModel):
    every_days: int | None = Field(None, ge=1, le=365)
    before_days: int | None = Field(None, ge=0, le=365)
    escalate_after_days: int | None = Field(None, ge=0, le=365)


class PolicyBody(BaseModel):
    external_signing: bool | None = None
    public_verification: bool | None = None
    template_four_eyes: bool | None = None
    allow_bulk_send: bool | None = None
    require_mfa: bool | None = None
    certificate_email_must_match: bool | None = None
    link_days: int | None = Field(None, ge=1, le=90)
    consent_text: str | None = Field(None, min_length=40, max_length=10_000)
    reminders: Reminders | None = None


@router.get("/policy")
def get_policy(actor: can("security.settings"), db: Db) -> dict[str, Any]:
    """Signing rules. Security administrators own them, not system administrators."""
    s = db.get_one(Organization, actor.org_id).settings
    return {
        "external_signing": s.get("external_signing", True),
        "certificate_email_must_match": s.get("certificate_email_must_match", True),
        "public_verification": s.get("public_verification", True),
        "template_four_eyes": s.get("template_four_eyes", True),
        "require_mfa": s.get("require_mfa", False),
        "allow_bulk_send": s.get("allow_bulk_send", True), "link_days": s.get("link_days") or 14,
        "consent_text": s.get("consent_text") or DEFAULT_CONSENT,
        "reminders": s.get("reminders") or {},
    }  # fmt: skip


@router.patch("/policy")
def patch_policy(body: PolicyBody, actor: can("security.settings"), db: Db) -> dict[str, Any]:
    org = db.get_one(Organization, actor.org_id, with_for_update=True)
    changes = body.model_dump(exclude_unset=True)
    before = {k: org.settings.get(k) for k in changes}
    org.settings = {**org.settings, **changes}
    db.flush()
    audit.record(db, actor, "policy.updated", "organization", org.id, before=before, after=changes)
    return get_policy(actor, db)


# ------------------------------------------------------------------ disposition and access review


@router.get("/disposition")
def due_for_disposal(actor: can("compliance.dispose"), db: Db) -> list[dict[str, Any]]:
    rows = db.scalars(
        select(Document)
        .where(Document.org_id == actor.org_id, Document.retain_until < datetime.now(UTC).date(),
               Document.status != "disposed")
        .order_by(Document.retain_until).limit(500)
    )  # fmt: skip
    return [{"id": d.id, "title": d.title, "status": d.status, "completed_at": d.completed_at,
             "retain_until": d.retain_until, "on_hold": documents.on_hold(db, d)}
            for d in rows]  # fmt: skip


class DisposeBody(BaseModel):
    ids: list[uuid.UUID] = Field(min_length=1, max_length=100)
    reason: str = Field(min_length=3, max_length=1000)


@router.post("/disposition")
def dispose(body: DisposeBody, actor: can("compliance.dispose"), db: Db) -> dict[str, int]:
    """Destroy contents that are past retention. Metadata and the audit history stay."""
    for doc_id in sorted(set(body.ids)):
        doc = db.get(Document, doc_id, with_for_update=True)
        if doc is None or doc.org_id != actor.org_id:
            raise not_found("Document")
        documents.dispose(db, doc, actor, body.reason)
    return {"disposed": len(set(body.ids))}


@router.get("/access-review")
def access_review(actor: can("user.review"), db: Db) -> dict[str, Any]:
    users = db.scalars(
        select(User).where(User.org_id == actor.org_id, User.status == "active")
        .options(selectinload(User.roles), selectinload(User.department)).order_by(User.full_name)
    )  # fmt: skip
    extra: dict[uuid.UUID, list[str]] = {}
    for row in db.scalars(select(UserPermission).where(UserPermission.org_id == actor.org_id)):
        mark = "+" if row.effect == "allow" else "-"
        extra.setdefault(row.user_id, []).append(mark + row.permission)
    last = db.scalars(
        select(AuditEvent).where(AuditEvent.org_id == actor.org_id,
                                 AuditEvent.action == "access.reviewed")
        .order_by(AuditEvent.seq.desc()).limit(1)
    ).first()  # fmt: skip
    return {
        "last_review": {"at": last.occurred_at, "by": last.actor_label, "note": last.data["note"]}
        if last else None,
        "items": [{**user_out(u), "exceptions": sorted(extra.get(u.id, []))} for u in users],
    }  # fmt: skip


class ReviewBody(BaseModel):
    note: str = Field(min_length=3, max_length=2000)


@router.post("/access-review", status_code=204)
def record_review(body: ReviewBody, actor: can("user.review"), db: Db) -> None:
    audit.record(db, actor, "access.reviewed", "organization", actor.org_id, note=body.note)


# ------------------------------------------------------------------ API credentials


class CredentialBody(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    user_id: uuid.UUID
    scopes: list[str] = Field(min_length=1, max_length=20)
    days: int = Field(90, ge=1, le=365)


@router.get("/api-credentials")
def credentials(actor: can("security.api"), db: Db) -> list[dict[str, Any]]:
    rows = db.scalars(select(ApiCredential).where(ApiCredential.org_id == actor.org_id)
                      .order_by(ApiCredential.created_at.desc()))  # fmt: skip
    return [{"id": c.id, "name": c.name, "prefix": c.prefix, "scopes": c.scopes,
             "user": c.user.full_name, "expires_at": c.expires_at, "last_used_at": c.last_used_at,
             "revoked_at": c.revoked_at} for c in rows]  # fmt: skip


@router.post("/api-credentials", status_code=201)
def create_credential(body: CredentialBody, actor: can("security.api"), db: Db) -> dict[str, Any]:
    if unknown := set(body.scopes) - set(SCOPES):
        raise invalid("scope", f"Unknown scope: {', '.join(sorted(unknown))}.")
    user = _own(db, User, body.user_id, actor, "User")
    if user.kind != "service" and user.id != actor.user_id:
        raise invalid("credential_user", "Use a service account or your own account.")
    if access.effective(db, user)[0] - actor.permissions and SUPER not in actor.role_keys:
        raise forbidden("This account has permissions that you do not have.")
    token = new_token("sgn_")
    row = ApiCredential(org_id=actor.org_id, name=body.name, prefix=token[:10],
                        token_hash=digest(token), user_id=user.id, scopes=body.scopes,
                        expires_at=datetime.now(UTC) + timedelta(days=body.days))  # fmt: skip
    db.add(row)
    db.flush()
    audit.record(db, actor, "api_credential.created", "api_credential", row.id, name=body.name,
                 scopes=body.scopes, user=user.email)  # fmt: skip
    return {"id": row.id, "token": token, "expires_at": row.expires_at}


@router.delete("/api-credentials/{item_id}", status_code=204)
def revoke_credential(item_id: uuid.UUID, actor: can("security.api"), db: Db) -> None:
    row = _own(db, ApiCredential, item_id, actor, "Credential")
    row.revoked_at = row.revoked_at or datetime.now(UTC)
    schedules = db.scalars(select(Recurrence).where(
        Recurrence.credential_id == row.id, Recurrence.active)).all()  # fmt: skip
    for schedule in schedules:
        schedule.active = False
        schedule.last_error = "Stopped, because its API credential was revoked."
    audit.record(db, actor, "api_credential.revoked", "api_credential", row.id, name=row.name,
                 stopped_schedules=[str(s.id) for s in schedules])  # fmt: skip


# ------------------------------------------------------------------ operations


@router.get("/health")
def system_health(actor: can("system.health"), db: Db) -> dict[str, Any]:
    now = datetime.now(UTC)
    counts = dict(
        db.execute(
            select(Job.status, func.count()).where(Job.org_id == actor.org_id).group_by(Job.status)
        ).all()
    )
    oldest = db.scalar(
        select(func.min(Job.run_at)).where(
            Job.org_id == actor.org_id, Job.status == "queued", Job.run_at < now
        )
    )
    active = db.scalar(
        select(func.count()).select_from(AuthSession)
        .where(AuthSession.org_id == actor.org_id, AuthSession.revoked_at.is_(None),
               AuthSession.expires_at > now)
    )  # fmt: skip
    return {
        "database": "ok", "jobs": counts, "active_sessions": active,
        "queue_delay_seconds": round((now - oldest).total_seconds()) if oldest else 0,
        "storage": settings.storage_backend, "malware_scanning": bool(settings.clamav_host),
        "email": bool(settings.smtp_host), "single_sign_on": bool(settings.oidc_issuer),
        "trusted_timestamps": bool(settings.tsa_url),
        "organization_seal": bool(settings.seal_p12_path or settings.seal_keyvault_url),
    }  # fmt: skip


class SelfCheck(BaseModel):
    email: bool = False


@router.post("/health/check", dependencies=[Depends(people_only)])
def self_check(
    body: SelfCheck, request: Request, actor: can("system.health"), db: Db
) -> list[dict[str, str]]:
    """Try every part for real. The email goes only to the person who asks."""
    rate_limit(f"selfcheck:{actor.org_id}", 6, 300)
    to = db.get_one(User, actor.user_id).email if body.email else None
    graph = integrations.find(db, actor.org_id, "graph_mail") is not None
    found = selfcheck.run(db, actor.org_id, host=request.headers.get("host"),
                          ip=client_ip(request), mail_to=to, graph=graph)  # fmt: skip
    audit.record(db, actor, "system.checked", "organization", actor.org_id,
                 problems=[f["name"] for f in found if f["status"] == "fail"])  # fmt: skip
    return found


@router.get("/jobs")
def list_jobs(actor: can("system.jobs"), db: Db, status: str = "dead") -> list[dict[str, Any]]:
    rows = db.scalars(select(Job).where(Job.org_id == actor.org_id, Job.status == status)
                      .order_by(Job.updated_at.desc()).limit(200))  # fmt: skip
    return [{"id": j.id, "kind": j.kind, "status": j.status, "attempts": j.attempts,
             "run_at": j.run_at, "last_error": j.last_error, "updated_at": j.updated_at}
            for j in rows]  # fmt: skip


@router.post("/jobs/{job_id}/retry", status_code=204)
def retry_job(job_id: uuid.UUID, actor: can("system.jobs"), db: Db) -> None:
    job = db.get(Job, job_id, with_for_update=True)
    if job is None or job.org_id != actor.org_id:
        raise not_found("Job")
    if job.status != "dead":
        raise conflict("not_dead", "Only failed jobs can be retried.")
    job.status, job.attempts, job.run_at = "queued", 0, datetime.now(UTC)
    audit.record(db, actor, "job.retried", "job", job.id, kind=job.kind)
