"""Document state machine. ``move`` is the only code that changes ``Document.status``."""

from __future__ import annotations

from sqlalchemy.orm import Session

from app.core.context import Actor
from app.core.errors import conflict
from app.models import Document
from app.services import audit
from app.services.documents import EDITABLE

IN_PROGRESS = {
    "sent", "viewed", "pending_review", "pending_approval", "pending_signature",
    "partially_approved", "partially_signed",
}  # fmt: skip
_STOPS = {
    "changes_requested", "returned", "rejected", "expired", "declined", "recalled", "cancelled",
    "voided",
}  # fmt: skip
TRANSITIONS: dict[str, set[str]] = {
    **{s: {"draft", "preparing", "ready_to_send", "sent", "cancelled"} - {s} for s in EDITABLE},
    **{s: (IN_PROGRESS | _STOPS | {"completed"}) - {s, "sent"} for s in IN_PROGRESS},
    "completed": {"archived", "voided", "disposed"},
    "archived": {"completed", "disposed"},
    "rejected": {"archived", "disposed"},
    "expired": {"archived", "disposed"},
    "declined": {"archived", "disposed"},
    "cancelled": {"archived", "disposed"},
    "voided": {"archived", "disposed"},
    "disposed": set(),
}


def move(db: Session, doc: Document, to: str, actor: Actor, reason: str | None = None) -> None:
    if doc.status == to:
        return
    if to not in TRANSITIONS[doc.status]:
        raise conflict(
            "invalid_transition",
            f"A document that is {doc.status.replace('_', ' ')} cannot become "
            f"{to.replace('_', ' ')}.",
        )
    before, doc.status = doc.status, to
    if reason:
        doc.closed_reason = reason
    audit.record(
        db, actor, "document.status", "document", doc.id, before=before, after=to, reason=reason
    )
