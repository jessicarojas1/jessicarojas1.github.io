"""Tamper-evident audit log.

Each event is chained to the one before it with HMAC-SHA-256. Database triggers reject changes;
the keyed chain exposes edits made by someone who bypasses those triggers but lacks the key.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.core.config import decode_key, settings
from app.core.context import Actor, correlation_id
from app.models import AuditEvent, AuditHead

GENESIS = "0" * 64
FIELDS = (
    "id", "org_id", "seq", "occurred_at", "actor_type", "actor_id", "actor_label", "action",
    "target_type", "target_id", "ip", "auth_context", "correlation_id", "data", "prev_hash",
)  # fmt: skip


def event_dict(e: AuditEvent) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for name in FIELDS:
        value = getattr(e, name)
        if isinstance(value, uuid.UUID):
            value = str(value)
        elif isinstance(value, datetime):
            value = value.astimezone(UTC).isoformat(timespec="microseconds")
        out[name] = value
    return out


def event_hash(e: AuditEvent) -> str:
    body = json.dumps(event_dict(e), sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    key = decode_key(settings.audit_key, "SIGNET_AUDIT_KEY")
    return hmac.new(key, body.encode(), hashlib.sha256).hexdigest()


def record(
    db: Session, actor: Actor, action: str, target_type: str | None = None,
    target_id: Any = None, **data: Any,
) -> AuditEvent:  # fmt: skip
    """Append an event in the caller's transaction, so an action and its record commit together."""
    db.flush()
    db.execute(
        insert(AuditHead).values(org_id=actor.org_id, seq=0, hash=GENESIS).on_conflict_do_nothing()
    )
    head = db.execute(
        select(AuditHead).where(AuditHead.org_id == actor.org_id).with_for_update(),
        execution_options={"populate_existing": True},
    ).scalar_one()
    event = AuditEvent(
        id=uuid.uuid4(), org_id=actor.org_id, seq=head.seq + 1, occurred_at=datetime.now(UTC),
        actor_type=actor.type, actor_id=actor.id, actor_label=actor.label, action=action,
        target_type=target_type, target_id=str(target_id) if target_id is not None else None,
        ip=actor.ip, auth_context=actor.auth, correlation_id=correlation_id.get(),
        data=json.loads(json.dumps(data, default=str)), prev_hash=head.hash,
    )  # fmt: skip
    event.hash = event_hash(event)
    head.seq, head.hash = event.seq, event.hash
    db.add(event)
    db.flush()
    return event


def verify(db: Session, org_id: uuid.UUID) -> dict[str, Any]:
    prev, expected, count = GENESIS, 1, 0
    rows = db.scalars(
        select(AuditEvent).where(AuditEvent.org_id == org_id).order_by(AuditEvent.seq)
        .execution_options(yield_per=500)
    )  # fmt: skip
    for e in rows:
        if e.seq != expected:
            return {"ok": False, "checked": count, "broken_at": expected, "reason": "missing"}
        if e.prev_hash != prev or not hmac.compare_digest(event_hash(e), e.hash):
            return {"ok": False, "checked": count, "broken_at": e.seq, "reason": "altered"}
        prev, expected, count = e.hash, expected + 1, count + 1
    head = db.get(AuditHead, org_id, populate_existing=True)
    if head and (head.seq != count or head.hash != prev):
        return {"ok": False, "checked": count, "broken_at": expected, "reason": "truncated"}
    return {"ok": True, "checked": count, "head": prev}
