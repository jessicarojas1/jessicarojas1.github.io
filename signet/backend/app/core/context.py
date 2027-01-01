"""Who is acting, for authorization and audit."""

from __future__ import annotations

import uuid
from contextvars import ContextVar
from dataclasses import dataclass, field

from .errors import forbidden

correlation_id: ContextVar[str | None] = ContextVar("correlation_id", default=None)


@dataclass
class Actor:
    org_id: uuid.UUID
    type: str  # user, api, external, system
    id: str | None = None
    label: str | None = None
    ip: str | None = None
    user_agent: str | None = None
    auth: str | None = None
    permissions: frozenset[str] = frozenset()
    user_id: uuid.UUID | None = None
    department_id: uuid.UUID | None = None
    group_ids: frozenset[uuid.UUID] = field(default_factory=frozenset)
    session_id: uuid.UUID | None = None
    credential_id: uuid.UUID | None = None
    role_keys: frozenset[str] = frozenset()
    scopes: frozenset[str] | None = None

    def can(self, permission: str) -> bool:
        return permission in self.permissions

    def require(self, permission: str) -> None:
        if permission not in self.permissions:
            raise forbidden()


def system_actor(org_id: uuid.UUID) -> Actor:
    return Actor(org_id=org_id, type="system", label="Signet")
