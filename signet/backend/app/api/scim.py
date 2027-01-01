"""SCIM 2.0 (RFC 7643 and 7644): an identity provider creates, changes and disables accounts.

It manages people and the groups it created itself. It never sets passwords and roles. It cannot
touch super administrators, nor change the address of other administrators. Deleting disables the
account, because documents and the audit log refer to it.
"""

from __future__ import annotations

import json
import re
import uuid
from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Body, Depends, Query, Request, Response
from fastapi.responses import JSONResponse
from pydantic import EmailStr, TypeAdapter, ValidationError
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session, selectinload

from app.core.config import settings
from app.core.context import Actor
from app.core.errors import AppError, conflict, forbidden, not_found
from app.models import Department, Group, GroupMember, Role, User, UserPermission, UserRole
from app.services import access, audit, mfa

from .admin import SUPER, _guard_super, change_status, check_manager
from .deps import CurrentActor, Db, needs_scope

SCHEMA = "urn:ietf:params:scim:schemas:core:2.0:"
ENTERPRISE = "urn:ietf:params:scim:schemas:extension:enterprise:2.0:User"
MESSAGE = "urn:ietf:params:scim:api:messages:2.0:"
ROOT = "/api/v1/scim/v2"
PAGE = 200
Resource = Annotated[dict[str, Any], Body()]


class ScimResponse(JSONResponse):
    media_type = "application/scim+json"


router = APIRouter(
    prefix=ROOT, tags=["scim"], default_response_class=ScimResponse,
    dependencies=[Depends(needs_scope("scim:manage"))],
)  # fmt: skip


def _provisioner(actor: CurrentActor) -> Actor:
    if actor.type != "api":
        raise forbidden("Only an API credential with the scim:manage scope can be used here.")
    for permission in ("user.view", "user.manage", "user.structure"):
        actor.require(permission)
    return actor


Provisioner = Annotated[Actor, Depends(_provisioner)]


def bad(code: str, message: str) -> AppError:
    """``code`` is one of the scimType values of RFC 7644."""
    return AppError(400, code, message)


def error_body(status: int, code: str, message: str) -> ScimResponse:
    body = {"schemas": [MESSAGE + "Error"], "status": str(status), "detail": message}
    known = {"invalidFilter", "invalidValue", "invalidPath", "invalidSyntax", "mutability",
             "noTarget", "tooMany", "uniqueness"}  # fmt: skip
    if status == 409:
        body["scimType"] = "uniqueness"
    elif code in known:
        body["scimType"] = code
    return ScimResponse(body, status)


# ------------------------------------------------------------------ discovery


@router.get("/ServiceProviderConfig")
def service_config(actor: Provisioner) -> dict[str, Any]:
    off = {"supported": False}
    return {
        "schemas": [SCHEMA + "ServiceProviderConfig"], "patch": {"supported": True},
        "bulk": {"supported": False, "maxOperations": 0, "maxPayloadSize": 0},
        "filter": {"supported": True, "maxResults": PAGE}, "changePassword": off, "sort": off,
        "etag": off,
        "authenticationSchemes": [{
            "type": "oauthbearertoken", "name": "API credential",
            "description": "An API credential with the scim:manage scope", "primary": True,
        }],
    }  # fmt: skip


@router.get("/ResourceTypes")
def resource_types(actor: Provisioner) -> dict[str, Any]:
    kind = {"schemas": [SCHEMA + "ResourceType"]}
    return _list([
        {**kind, "id": "User", "name": "User", "endpoint": "/Users", "schema": SCHEMA + "User",
         "schemaExtensions": [{"schema": ENTERPRISE, "required": False}]},
        {**kind, "id": "Group", "name": "Group", "endpoint": "/Groups",
         "schema": SCHEMA + "Group"},
    ], 2, 1)  # fmt: skip


def _attribute(name: str, kind: str = "string", **more: Any) -> dict[str, Any]:
    return {"name": name, "type": kind, "multiValued": False, "required": False,
            "mutability": "readWrite", "returned": "default", **more}  # fmt: skip


@router.get("/Schemas")
def schemas(actor: Provisioner) -> dict[str, Any]:
    a = _attribute
    definitions = {
        SCHEMA + "User": ("User", [
            a("userName", required=True, uniqueness="server"), a("displayName"), a("title"),
            a("externalId"), a("active", "boolean"),
            a("name", "complex", subAttributes=[a("givenName"), a("familyName"), a("formatted")]),
            a("emails", "complex", multiValued=True, mutability="readOnly",
              subAttributes=[a("value"), a("type"), a("primary", "boolean")]),
        ]),
        ENTERPRISE: ("EnterpriseUser", [
            a("employeeNumber"), a("department"), a("manager", "complex",
                                                    subAttributes=[a("value")]),
        ]),
        SCHEMA + "Group": ("Group", [
            a("displayName", required=True, uniqueness="server"), a("externalId"),
            a("members", "complex", multiValued=True, subAttributes=[a("value"), a("display")]),
        ]),
    }  # fmt: skip
    rows = [{"schemas": [SCHEMA + "Schema"], "id": key, "name": name, "attributes": attributes}
            for key, (name, attributes) in definitions.items()]  # fmt: skip
    return _list(rows, len(rows), 1)


# ------------------------------------------------------------------ shared


def _list(rows: list[Any], total: int, start: int) -> dict[str, Any]:
    return {"schemas": [MESSAGE + "ListResponse"], "totalResults": total, "startIndex": start,
            "itemsPerPage": len(rows), "Resources": rows}  # fmt: skip


def _meta(kind: str, row: User | Group) -> dict[str, Any]:
    return {"resourceType": kind, "created": row.created_at, "lastModified": row.updated_at,
            "location": f"{settings.base_url}{ROOT}/{kind}s/{row.id}"}  # fmt: skip


def _filter(text: str) -> tuple[str, Any]:
    found = re.fullmatch(r'\s*([A-Za-z.]{1,40})\s+eq\s+("(?:[^"\\]|\\.)*"|true|false)\s*', text,
                         re.IGNORECASE)  # fmt: skip
    if found is None:
        raise bad("invalidFilter", 'Only filters such as userName eq "ana@example.com" work.')
    raw = found[2]
    try:
        value = json.loads(raw if raw.startswith('"') else raw.lower())
    except ValueError as exc:
        raise bad("invalidFilter", "The value of the filter is not valid.") from exc
    if "\x00" in str(value):
        raise bad("invalidFilter", "The value of the filter is not valid.")
    return found[1].lower(), value


def _uuid(value: Any) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(value))
    except ValueError:
        return None


def _text(value: Any, label: str, limit: int = 200) -> str | None:
    if value is None or value == "":
        return None
    if not isinstance(value, str) or len(value) > limit or any(ord(c) < 32 for c in value):
        raise bad("invalidValue", f"{label} is not valid.")
    return value.strip() or None


def _bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str) and value.lower() in ("true", "false"):  # Entra ID sends text
        return value.lower() == "true"
    raise bad("invalidValue", "active has to be true or false.")


def _operations(body: dict[str, Any]) -> list[tuple[str, str | None, Any]]:
    """PATCH operations as (op, path, value)."""
    found = {k.lower(): v for k, v in body.items()}.get("operations")
    if not isinstance(found, list) or not 1 <= len(found) <= 1000:
        raise bad("invalidSyntax", "Operations is missing.")
    out = []
    for item in found:
        if not isinstance(item, dict):
            raise bad("invalidSyntax", "An operation has to be an object.")
        item = {k.lower(): v for k, v in item.items()}
        op, path, value = str(item.get("op", "")).lower(), item.get("path"), item.get("value")
        if op not in ("add", "replace", "remove") or not isinstance(path, str | None):
            raise bad("invalidSyntax", "An operation is not valid.")
        if path is None and (op == "remove" or not isinstance(value, dict)):
            raise bad("noTarget", "This operation needs a path.")
        out.append((op, path, value))
    return out


# ------------------------------------------------------------------ people

USER_PATHS = {
    "username": "email", "displayname": "full_name", "name.formatted": "formatted",
    "name.givenname": "first_name", "name.familyname": "last_name", "title": "job_title",
    "externalid": "external_id", "active": "active",
    f"{ENTERPRISE}:employeenumber".lower(): "employee_number",
    f"{ENTERPRISE}:department".lower(): "department",
    f"{ENTERPRISE}:manager".lower(): "manager", f"{ENTERPRISE}:manager.value".lower(): "manager",
}  # fmt: skip
CORE_PREFIX = (SCHEMA + "User:").lower()


def _flatten(resource: dict[str, Any], prefix: str = "") -> dict[str, Any]:
    """{"name": {"givenName": "A"}} becomes {"name.givenname": "A"}. Case is not significant."""
    out: dict[str, Any] = {}
    for key, value in resource.items():
        path = prefix + key.lower()
        if isinstance(value, dict) and path in ("name", ENTERPRISE.lower()):
            out |= _flatten(value, path + ("." if path == "name" else ":"))
        else:
            out[path.removeprefix(CORE_PREFIX)] = value
    return out


def _user_values(flat: dict[str, Any]) -> dict[str, Any]:
    """Known attributes under our own names. Attributes that Signet does not keep are ignored,
    as RFC 7644 allows, because providers send whole profiles."""
    return {USER_PATHS[p]: v for p, v in flat.items() if p in USER_PATHS}


def _find_user(db: Session, actor: Actor, user_id: str, *, lock: bool = True) -> User:
    query = select(User).where(
        User.id == (_uuid(user_id) or uuid.UUID(int=0)), User.org_id == actor.org_id,
        User.kind == "person", User.deprovisioned_at.is_(None),
    )  # fmt: skip
    user = db.scalars(query.with_for_update(of=User) if lock else query).first()
    if user is None:
        raise not_found("User")
    return user


def user_resource(u: User) -> dict[str, Any]:
    name = {"formatted": u.full_name, "givenName": u.first_name, "familyName": u.last_name}
    work = {"employeeNumber": u.employee_number,
            "department": u.department.name if u.department else None,
            "manager": {"value": str(u.manager_id)} if u.manager_id else None}  # fmt: skip
    out = {
        "schemas": [SCHEMA + "User", ENTERPRISE], "id": str(u.id), "externalId": u.external_id,
        "userName": u.email, "displayName": u.full_name, "title": u.job_title,
        "name": {k: v for k, v in name.items() if v}, "active": u.status == "active",
        "emails": [{"value": u.email, "type": "work", "primary": True}],
        ENTERPRISE: {k: v for k, v in work.items() if v}, "meta": _meta("User", u),
    }  # fmt: skip
    return {k: v for k, v in out.items() if v is not None}


def _apply(db: Session, actor: Actor, user: User, v: dict[str, Any]) -> None:
    """Set the given values. Keys that are missing keep what is stored."""
    if "email" in v:
        _text(v["email"], "userName", 320)
        try:
            email = str(TypeAdapter(EmailStr).validate_python(v["email"])).lower()
        except ValidationError as exc:
            raise bad("invalidValue", "userName has to be the person's email address.") from exc
        taken = select(User.id).where(func.lower(User.email) == email, User.id != user.id)
        if db.scalar(taken):
            raise conflict("uniqueness", "An account with this userName already exists.")
        if user.email and user.email.lower() != email:
            _guard_address(db, actor, user)
        user.email = email
    for key, label, limit in (
        ("first_name", "name.givenName", 100), ("last_name", "name.familyName", 100),
        ("job_title", "title", 200), ("employee_number", "employeeNumber", 60),
        ("external_id", "externalId", 200),
    ):  # fmt: skip
        if key in v:
            setattr(user, key, _text(v[key], label, limit))
    if {"full_name", "formatted", "first_name", "last_name"} & set(v):
        parts = " ".join(p for p in (user.first_name, user.last_name) if p)
        user.full_name = (_text(v.get("full_name"), "displayName")
                          or _text(v.get("formatted"), "name.formatted")
                          or (user.full_name if "full_name" not in v and user.full_name else None)
                          or parts[:200] or user.email)  # fmt: skip
    if "department" in v:
        name = _text(v["department"], "department", 120)
        user.department = _department(db, actor, name) if name else None
    if "manager" in v:
        raw = v["manager"].get("value") if isinstance(v["manager"], dict) else v["manager"]
        manager = _find_user(db, actor, str(raw), lock=False) if raw else None
        check_manager(db, actor, manager.id if manager else None, user.id)
        user.manager_id = manager.id if manager else None


def _guard_address(db: Session, actor: Actor, user: User) -> None:
    """Whoever receives an account's email can take it over. So a provisioning credential must
    not redirect an account that administers more than the credential itself."""
    held = {p for p in access.effective(db, user)[0]
            if p.partition(".")[0] in ("user", "security", "compliance", "system")}  # fmt: skip
    if held - actor.permissions:
        raise forbidden("This account has administrative permissions. A super administrator has "
                        "to change its address.")  # fmt: skip


def _department(db: Session, actor: Actor, name: str) -> Department:
    found = db.scalars(select(Department).where(
        Department.org_id == actor.org_id, func.lower(Department.name) == name.lower())).first()  # fmt: skip
    if found is None:
        found = Department(org_id=actor.org_id, name=name)
        db.add(found)
        db.flush()
        audit.record(db, actor, "departments.created", "departments", found.id,
                     after={"name": name})  # fmt: skip
    return found


def _changed(before: dict[str, Any], after: dict[str, Any]) -> dict[str, Any]:
    keys = [k for k in {**before, **after} if k not in ("meta", "schemas")]
    return {k: {"before": before.get(k), "after": after.get(k)}
            for k in keys if before.get(k) != after.get(k)}  # fmt: skip


def _save_user(db: Session, actor: Actor, user: User, values: dict[str, Any]) -> dict[str, Any]:
    _guard_super(db, actor, user)
    before = user_resource(user)
    _apply(db, actor, user, values)
    if "active" in values and _bool(values["active"]) != (user.status == "active"):
        change_status(db, actor, user, "active" if _bool(values["active"]) else "disabled")
    db.flush()
    db.refresh(user)
    after = user_resource(user)
    if changes := _changed(before, after):
        audit.record(db, actor, "user.updated", "user", user.id, changes=changes, source="scim")
    return after


@router.get("/Users")
def list_users(
    actor: Provisioner, db: Db, filter: Annotated[str | None, Query(max_length=500)] = None,
    start: Annotated[int, Query(alias="startIndex")] = 1, count: int = 100,
) -> dict[str, Any]:  # fmt: skip
    where = [User.org_id == actor.org_id, User.kind == "person", User.deprovisioned_at.is_(None)]
    if filter:
        name, value = _filter(filter)
        text = str(value)
        match name:
            case "username" | "emails.value" | "emails":
                where.append(func.lower(User.email) == text.lower())
            case "externalid":
                where.append(User.external_id == text)
            case "id":
                where.append(User.id == (_uuid(text) or uuid.UUID(int=0)))
            case "active":
                where.append(User.status == ("active" if _bool(value) else "disabled"))
            case _:
                raise bad("invalidFilter", "Filter by userName, externalId, id or active.")
    start, count = min(max(1, start), 10**9), min(PAGE, max(0, count))
    total = db.scalar(select(func.count()).select_from(User).where(*where)) or 0
    rows = db.scalars(select(User).where(*where).options(selectinload(User.department))
                      .order_by(User.created_at, User.id).offset(start - 1).limit(count))  # fmt: skip
    return _list([user_resource(u) for u in rows], total, start)


@router.get("/Users/{user_id}")
def get_user(user_id: str, actor: Provisioner, db: Db) -> dict[str, Any]:
    return user_resource(_find_user(db, actor, user_id, lock=False))


@router.post("/Users", status_code=201)
def create_user(body: Resource, actor: Provisioner, db: Db, response: Response) -> dict[str, Any]:
    values = _user_values(_flatten(body))
    if not values.get("email"):
        raise bad("invalidValue", "userName is missing.")
    _text(values["email"], "userName", 320)
    back = db.scalars(select(User).where(
        User.org_id == actor.org_id, func.lower(User.email) == str(values["email"]).lower(),
        User.deprovisioned_at.is_not(None)).with_for_update()).first()  # fmt: skip
    # Somebody who returns gets their old account, which kept its history but no access.
    user = back or User(org_id=actor.org_id, full_name="", prefs={"sso_link_allowed": True})
    user.deprovisioned_at = None
    _apply(db, actor, user, {"first_name": None, "full_name": None, **values})
    active = _bool(values.get("active", True))
    user.status = "active" if active else "disabled"
    db.add(user)
    db.flush()
    role = db.scalar(select(Role.id).where(Role.org_id == user.org_id, Role.key == "signer"))
    if role:
        db.add(UserRole(org_id=user.org_id, user_id=user.id, role_id=role))
    db.flush()
    db.refresh(user)
    out = user_resource(user)
    audit.record(db, actor, "user.provisioned", "user", user.id, email=user.email, source="scim",
                 returned=back is not None)  # fmt: skip
    response.headers["Location"] = out["meta"]["location"]
    return out


@router.put("/Users/{user_id}")
def replace_user(user_id: str, body: Resource, actor: Provisioner, db: Db) -> dict[str, Any]:
    user = _find_user(db, actor, user_id)
    values = _user_values(_flatten(body))
    if not values.get("email"):
        raise bad("invalidValue", "userName is missing.")
    empty = dict.fromkeys(("full_name", "formatted", "first_name", "last_name", "job_title",
                           "external_id", "employee_number", "department", "manager"))  # fmt: skip
    return _save_user(db, actor, user, {**empty, **values})


@router.patch("/Users/{user_id}")
def patch_user(user_id: str, body: Resource, actor: Provisioner, db: Db) -> dict[str, Any]:
    user = _find_user(db, actor, user_id)
    flat: dict[str, Any] = {}
    for op, path, value in _operations(body):
        if path is None:
            flat |= _flatten(value)
        elif op == "remove":
            if path.lower() in ("username", "active"):
                raise bad("mutability", f"{path} cannot be removed.")
            flat |= dict.fromkeys(_flatten({path: None}))
        else:
            flat |= _flatten({path: value})
    return _save_user(db, actor, user, _user_values(flat))


@router.delete("/Users/{user_id}", status_code=204, response_class=Response)
def delete_user(user_id: str, actor: Provisioner, db: Db) -> None:
    """Take away every way in and all access. The person's name stays on what they signed."""
    user = _find_user(db, actor, user_id)
    _guard_super(db, actor, user)
    if user.status == "active":
        change_status(db, actor, user, "disabled")
    roles = db.scalars(select(Role.key).join(UserRole).where(UserRole.user_id == user.id)).all()
    groups = db.scalars(select(Group.name).join(GroupMember).where(
        GroupMember.user_id == user.id)).all()  # fmt: skip
    for table in (UserRole, UserPermission, GroupMember):
        db.execute(delete(table).where(table.user_id == user.id))
    user.password_hash, user.external_subject = None, None
    user.prefs = {**user.prefs, "sso_link_allowed": True}
    mfa.clear(db, user)
    user.deprovisioned_at = datetime.now(UTC)
    audit.record(db, actor, "user.deprovisioned", "user", user.id, roles=list(roles),
                 groups=list(groups), source="scim")  # fmt: skip


# ------------------------------------------------------------------ groups


def _find_group(db: Session, actor: Actor, group_id: str, *, lock: bool = True) -> Group:
    query = select(Group).where(
        Group.id == (_uuid(group_id) or uuid.UUID(int=0)), Group.org_id == actor.org_id,
        Group.provisioned,
    )  # fmt: skip
    group = db.scalars(query.with_for_update() if lock else query).first()
    if group is None:
        raise not_found("Group")
    return group


def _members(db: Session, groups: list[Group]) -> dict[uuid.UUID, list[dict[str, str]]]:
    out: dict[uuid.UUID, list[dict[str, str]]] = {g.id: [] for g in groups}
    rows = db.execute(
        select(GroupMember.group_id, User.id, User.full_name)
        .join(User, User.id == GroupMember.user_id)
        .where(GroupMember.group_id.in_(out)).order_by(User.full_name, User.id)
    )  # fmt: skip
    for group_id, user_id, name in rows:
        out[group_id].append({"value": str(user_id), "display": name, "type": "User",
                              "$ref": f"{settings.base_url}{ROOT}/Users/{user_id}"})  # fmt: skip
    return out


def _group_resource(g: Group, members: list[dict[str, str]] | None) -> dict[str, Any]:
    out = {"schemas": [SCHEMA + "Group"], "id": str(g.id), "externalId": g.external_id,
           "displayName": g.name, "members": members, "meta": _meta("Group", g)}  # fmt: skip
    return {k: v for k, v in out.items() if v is not None}


def _hides_members(request: Request) -> bool:
    return "members" in request.query_params.get("excludedAttributes", "").lower().split(",")


@router.get("/Groups")
def list_groups(
    request: Request, actor: Provisioner, db: Db,
    filter: Annotated[str | None, Query(max_length=500)] = None,
    start: Annotated[int, Query(alias="startIndex")] = 1, count: int = 100,
) -> dict[str, Any]:  # fmt: skip
    where = [Group.org_id == actor.org_id, Group.provisioned]
    if filter:
        name, value = _filter(filter)
        match name:
            case "displayname":
                where.append(func.lower(Group.name) == str(value).lower())
            case "externalid":
                where.append(Group.external_id == str(value))
            case "id":
                where.append(Group.id == (_uuid(value) or uuid.UUID(int=0)))
            case _:
                raise bad("invalidFilter", "Filter by displayName, externalId or id.")
    start, count = min(max(1, start), 10**9), min(PAGE, max(0, count))
    total = db.scalar(select(func.count()).select_from(Group).where(*where)) or 0
    rows = list(db.scalars(select(Group).where(*where).order_by(Group.created_at, Group.id)
                           .offset(start - 1).limit(count)))  # fmt: skip
    members = {} if _hides_members(request) else _members(db, rows)
    return _list([_group_resource(g, members.get(g.id)) for g in rows], total, start)


@router.get("/Groups/{group_id}")
def get_group(group_id: str, request: Request, actor: Provisioner, db: Db) -> dict[str, Any]:
    group = _find_group(db, actor, group_id, lock=False)
    return _group_resource(
        group, None if _hides_members(request) else _members(db, [group])[group.id]
    )


def _ids(db: Session, actor: Actor, value: Any) -> set[uuid.UUID]:
    """Member references. An unknown person is an error, so that nobody is left out silently."""
    items = value if isinstance(value, list) else [value] if value else []
    if len(items) > 10_000:
        raise bad("tooMany", "Send at most 10,000 members at a time.")
    ids = {_uuid(m.get("value") if isinstance(m, dict) else m) for m in items}
    known = set(db.scalars(select(User.id).where(
        User.id.in_({i for i in ids if i}), User.org_id == actor.org_id, User.kind == "person",
        User.deprovisioned_at.is_(None))))  # fmt: skip
    if ids != known:
        raise bad("invalidValue", "A member of the group does not exist.")
    return known


def _save_group(db: Session, actor: Actor, group: Group, *, name: Any, external_id: Any,
                wanted: set[uuid.UUID] | None) -> dict[str, Any]:  # fmt: skip
    title = _text(name, "displayName", 120)
    if title is None:
        raise bad("invalidValue", "displayName is missing.")
    taken = select(Group.id).where(Group.org_id == actor.org_id, Group.id != group.id,
                                   Group.name == title)  # fmt: skip
    if db.scalar(taken):
        raise conflict("uniqueness", "A group with this displayName already exists.")
    before = (group.name, group.external_id)
    group.name, group.external_id = title, _text(external_id, "externalId")
    db.flush()
    if before != (group.name, group.external_id):
        audit.record(db, actor, "groups.updated", "groups", group.id, before=list(before),
                     after=[group.name, group.external_id], source="scim")  # fmt: skip
    if wanted is not None:
        _set_members(db, actor, group, wanted)
    db.refresh(group)
    return _group_resource(group, _members(db, [group])[group.id])


def _set_members(db: Session, actor: Actor, group: Group, wanted: set[uuid.UUID]) -> None:
    now = set(db.scalars(select(GroupMember.user_id).where(GroupMember.group_id == group.id)))
    joined, left = wanted - now, now - wanted
    if not joined and not left:
        return
    role = db.get(Role, group.role_id) if group.role_id else None
    if role and role.key == SUPER:
        raise forbidden("Provisioning cannot decide who is a super administrator.")
    for user_id in joined:
        db.add(GroupMember(org_id=actor.org_id, group_id=group.id, user_id=user_id))
    if left:
        db.execute(delete(GroupMember).where(
            GroupMember.group_id == group.id, GroupMember.user_id.in_(left)))  # fmt: skip
    db.flush()
    audit.record(db, actor, "groups.members", "groups", group.id, source="scim",
                 joined=sorted(map(str, joined)), left=sorted(map(str, left)))  # fmt: skip


@router.post("/Groups", status_code=201)
def create_group(body: Resource, actor: Provisioner, db: Db, response: Response) -> dict[str, Any]:
    flat = {k.lower(): v for k, v in body.items()}
    external = _text(flat.get("externalid"), "externalId")
    # An administrator linked this group to the directory before provisioning was set up.
    group = db.scalars(select(Group).where(
        Group.org_id == actor.org_id, Group.external_id == external, ~Group.provisioned
    ).with_for_update()).first() if external else None  # fmt: skip
    if group is None:
        name = _text(flat.get("displayname"), "displayName", 120)
        if name is None:
            raise bad("invalidValue", "displayName is missing.")
        if db.scalar(select(Group.id).where(Group.org_id == actor.org_id, Group.name == name)):
            raise conflict("uniqueness", "A group with this displayName already exists.")
        group = Group(org_id=actor.org_id, name=name, external_id=external)
        db.add(group)
    group.provisioned = True
    db.flush()
    audit.record(db, actor, "groups.provisioned", "groups", group.id, name=group.name)
    out = _save_group(db, actor, group, name=flat.get("displayname"), external_id=external,
                      wanted=_ids(db, actor, flat.get("members")))  # fmt: skip
    response.headers["Location"] = out["meta"]["location"]
    return out


@router.put("/Groups/{group_id}")
def replace_group(group_id: str, body: Resource, actor: Provisioner, db: Db) -> dict[str, Any]:
    group = _find_group(db, actor, group_id)
    flat = {k.lower(): v for k, v in body.items()}
    return _save_group(db, actor, group, name=flat.get("displayname"),
                       external_id=flat.get("externalid"),
                       wanted=_ids(db, actor, flat.get("members")))  # fmt: skip


@router.patch("/Groups/{group_id}")
def patch_group(group_id: str, body: Resource, actor: Provisioner, db: Db) -> dict[str, Any]:
    group = _find_group(db, actor, group_id)
    name, external = group.name, group.external_id
    wanted = set(db.scalars(select(GroupMember.user_id).where(GroupMember.group_id == group.id)))
    for op, path, value in _operations(body):
        parts = {k.lower(): v for k, v in value.items()} if path is None else {path.lower(): value}
        for key, item in parts.items():
            one = re.fullmatch(r'members\[\s*value\s+eq\s+"([^"]+)"\s*\]', key)
            if one and op == "remove":
                wanted.discard(_uuid(one[1]) or group.id)
            elif key == "members" and op == "remove":
                # Without a value everybody leaves. With one, only those people.
                gone = item if isinstance(item, list) else [item] if item else None
                wanted -= wanted if gone is None else {
                    _uuid(m.get("value") if isinstance(m, dict) else m) for m in gone}  # fmt: skip
            elif key == "members":
                wanted = _ids(db, actor, item) | (wanted if op == "add" else set())
            elif key == "displayname" and op != "remove":
                name = item
            elif key == "externalid":
                external = None if op == "remove" else item
            elif key not in ("id", "schemas"):
                raise bad("invalidPath", "Only displayName, externalId and members can change.")
    return _save_group(db, actor, group, name=name, external_id=external, wanted=wanted)


@router.delete("/Groups/{group_id}", status_code=204, response_class=Response)
def delete_group(group_id: str, actor: Provisioner, db: Db) -> None:
    group = _find_group(db, actor, group_id)
    _set_members(db, actor, group, set())
    db.delete(group)
    audit.record(db, actor, "groups.deleted", "groups", group.id, name=group.name, source="scim")
