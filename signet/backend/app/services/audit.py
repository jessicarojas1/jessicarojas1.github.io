"""Tamper-evident audit log.

Each event is chained to the one before it with HMAC-SHA-256. Database triggers reject changes;
the keyed chain exposes edits made by someone who bypasses those triggers but lacks the key.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.core.config import decode_key, settings
from app.core.context import Actor, correlation_id
from app.models import AuditEvent, AuditHead

GENESIS = "0" * 64
VIEW_WINDOW = timedelta(minutes=30)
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


def head_mac(org_id: uuid.UUID, seq: int, last: str) -> str:
    """Without the key nobody can cut off the newest events and make the rest look complete."""
    key = decode_key(settings.audit_key, "SIGNET_AUDIT_KEY")
    return hmac.new(key, f"head|{org_id}|{seq}|{last}".encode(), hashlib.sha256).hexdigest()


@contextmanager
def gathered(db: Session) -> Iterator[None]:
    """Hold back events during slow work and append them together at the end of the block.

    Appending locks the organization's chain until the commit. The events still belong to the
    caller's transaction: if the block fails, neither they nor the changes remain.
    """
    if "audit_gathered" in db.info:
        yield
        return
    events: list[AuditEvent] = []
    db.info["audit_gathered"] = events
    try:
        yield
    finally:
        del db.info["audit_gathered"]
    db.flush()
    for event in events:
        _append(db, event)


def record(
    db: Session, actor: Actor, action: str, target_type: str | None = None,
    target_id: Any = None, **data: Any,
) -> None:  # fmt: skip
    """Append an event in the caller's transaction, so an action and its record commit together."""
    event = AuditEvent(
        id=uuid.uuid4(), org_id=actor.org_id, occurred_at=datetime.now(UTC),
        actor_type=actor.type, actor_id=actor.id, actor_label=actor.label, action=action,
        target_type=target_type, target_id=str(target_id) if target_id is not None else None,
        ip=actor.ip, auth_context=actor.auth, correlation_id=correlation_id.get(),
        data=json.loads(json.dumps(data, default=str)),
    )  # fmt: skip
    db.flush()
    if (held := db.info.get("audit_gathered")) is not None:
        held.append(event)
    else:
        _append(db, event)


def _append(db: Session, event: AuditEvent) -> None:
    db.execute(
        insert(AuditHead)
        .values(org_id=event.org_id, seq=0, hash=GENESIS, mac=head_mac(event.org_id, 0, GENESIS))
        .on_conflict_do_nothing()
    )
    head = db.execute(
        select(AuditHead).where(AuditHead.org_id == event.org_id).with_for_update(),
        execution_options={"populate_existing": True},
    ).scalar_one()
    event.seq, event.prev_hash = head.seq + 1, head.hash
    event.hash = event_hash(event)
    head.seq, head.hash = event.seq, event.hash
    head.mac = head_mac(event.org_id, event.seq, event.hash)
    db.add(event)
    db.flush()


def record_view(db: Session, actor: Actor, document_id: uuid.UUID) -> None:
    """Record that somebody opened a document, once per person and half hour.

    An open page asks for news every few seconds. Recording each request would bury the log.
    """
    recent = select(AuditEvent.id).where(
        AuditEvent.org_id == actor.org_id, AuditEvent.target_type == "document",
        AuditEvent.target_id == str(document_id), AuditEvent.action == "document.viewed",
        AuditEvent.actor_id == actor.id,
        AuditEvent.occurred_at > datetime.now(UTC) - VIEW_WINDOW,
    )  # fmt: skip
    if db.scalar(recent.limit(1)) is None:
        record(db, actor, "document.viewed", "document", document_id)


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
    if count and head is None:
        return {"ok": False, "checked": count, "broken_at": expected, "reason": "truncated"}
    if head and (
        head.seq != count
        or head.hash != prev
        or not hmac.compare_digest(head.mac, head_mac(org_id, head.seq, head.hash))
    ):
        return {"ok": False, "checked": count, "broken_at": expected, "reason": "truncated"}
    return {"ok": True, "checked": count, "head": prev}
