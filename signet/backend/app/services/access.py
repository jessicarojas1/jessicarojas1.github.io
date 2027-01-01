"""Effective permissions and object-level access to documents."""

from __future__ import annotations

import uuid
from typing import Any, Literal

from sqlalchemy import ColumnElement, and_, exists, false, or_, select, true, union
from sqlalchemy.orm import Session, aliased

from app.core.context import Actor
from app.core.errors import forbidden, not_found
from app.core.permissions import ALL, SCOPES
from app.models import (
    GONE,
    Classification,
    Document,
    DocumentShare,
    Group,
    GroupMember,
    Recipient,
    Role,
    User,
    UserPermission,
    UserRole,
)

Level = Literal["none", "metadata", "view", "manage"]
RANK = {"none": 0, "metadata": 1, "view": 2, "manage": 3}


def role_permissions(db: Session, user_id: uuid.UUID) -> tuple[set[str], set[str]]:
    """Permissions and role keys from direct roles and from group roles."""
    direct = select(UserRole.role_id).where(UserRole.user_id == user_id)
    via_group = (
        select(Group.role_id)
        .join(GroupMember, GroupMember.group_id == Group.id)
        .where(GroupMember.user_id == user_id, Group.role_id.is_not(None))
    )
    roles = db.scalars(select(Role).where(or_(Role.id.in_(direct), Role.id.in_(via_group)))).all()
    return {p for r in roles for p in r.permissions}, {r.key for r in roles}


def effective(db: Session, user: User) -> tuple[frozenset[str], frozenset[str]]:
    granted, keys = role_permissions(db, user.id)
    for row in db.scalars(select(UserPermission).where(UserPermission.user_id == user.id)):
        (granted.add if row.effect == "allow" else granted.discard)(row.permission)
    return frozenset(granted & ALL), frozenset(keys)


def actor_for(db: Session, user: User, **kw: Any) -> Actor:
    permissions, roles = effective(db, user)
    groups = db.scalars(select(GroupMember.group_id).where(GroupMember.user_id == user.id)).all()
    scopes = kw.get("scopes")
    if scopes is not None:
        kw["scopes"] = frozenset(scopes)
        allowed = {p for s in scopes for p in SCOPES.get(s, set())}
        permissions = permissions & allowed
    return Actor(
        org_id=user.org_id, type=kw.pop("type", "user"), id=str(user.id), label=user.email,
        user_id=user.id, department_id=user.department_id, permissions=permissions,
        group_ids=frozenset(groups), role_keys=roles, **kw,
    )  # fmt: skip


def _shared(actor: Actor, *levels: str) -> ColumnElement[bool]:
    return exists().where(
        DocumentShare.document_id == Document.id,
        DocumentShare.level.in_(levels),
        or_(
            DocumentShare.user_id == actor.user_id,
            DocumentShare.group_id.in_(actor.group_ids) if actor.group_ids else false(),
        ),
    )


def _own(actor: Actor) -> ColumnElement[bool]:
    """Owned, shared or taking part. As a list of ids, which PostgreSQL finds through indexes;
    the same rule written per document made every list read the whole table."""
    doc = aliased(Document)
    reader = or_(
        DocumentShare.user_id == actor.user_id,
        DocumentShare.group_id.in_(actor.group_ids) if actor.group_ids else false(),
    )
    return Document.id.in_(
        union(
            select(doc.id).where(doc.owner_id == actor.user_id),
            select(DocumentShare.document_id).where(
                reader, DocumentShare.level.in_(["view", "manage"])
            ),
            select(Recipient.document_id).where(
                Recipient.user_id == actor.user_id, Recipient.status.not_in(["waiting", *GONE])
            ),
        )
    )


def _open_class() -> ColumnElement[bool]:
    """Classifications can limit documents to owners, participants and explicit shares."""
    return Document.classification_id.not_in(
        select(Classification.id).where(
            Classification.policy["restrict_to_participants"].as_boolean()
        )
    )


def visible(actor: Actor, *, contents: bool = False) -> ColumnElement[bool]:
    """SQL filter matching ``level``. Every list, search and export has to use it."""
    if actor.user_id is None:
        return false()
    broad: list[ColumnElement[bool]] = []
    if actor.can("document.view_all"):
        broad.append(true())
    if actor.can("document.view_department") and actor.department_id:
        broad.append(Document.department_id == actor.department_id)
    options = [_own(actor)]
    if broad:
        options.append(and_(_open_class(), or_(*broad)))
    if actor.can("document.view_metadata") and not contents:
        options.append(true())
    return and_(Document.org_id == actor.org_id, or_(*options))


def level(db: Session, actor: Actor, doc: Document) -> Level:
    if doc.org_id != actor.org_id or actor.user_id is None:
        return "none"
    match = Document.id == doc.id
    if doc.owner_id == actor.user_id or db.scalar(
        select(exists().where(match, _shared(actor, "manage")))
    ):
        return "manage"
    if db.scalar(select(exists().where(match, visible(actor, contents=True)))):
        return "view"
    if actor.can("document.view_metadata"):
        return "metadata"
    return "none"


def may_download(actor: Actor, doc: Document) -> None:
    """A classification can forbid files. People can still read, so this deters copies only."""
    if doc.classification.policy.get("block_download") and doc.owner_id != actor.user_id:
        raise forbidden(f"“{doc.classification.name}” documents cannot be downloaded.")


def document(
    db: Session, actor: Actor, doc_id: uuid.UUID, need: Level = "view", *, lock: bool = False
) -> Document:
    """Load a document or fail. Documents the actor cannot see look like they do not exist."""
    query = select(Document).where(Document.id == doc_id, Document.org_id == actor.org_id)
    if lock:
        query = query.with_for_update().execution_options(populate_existing=True)
    doc = db.scalars(query).first()
    have = level(db, actor, doc) if doc else "none"
    if doc is None or have == "none":
        raise not_found("Document")
    if RANK[have] < RANK[need]:
        raise forbidden("You do not have access to this document's contents."
                        if need == "view" else "Only the document owner can do this.")  # fmt: skip
    return doc
