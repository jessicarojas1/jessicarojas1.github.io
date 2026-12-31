"""In-app notifications, email and events for webhooks and Teams."""

from __future__ import annotations

import html
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.crypto import digest, new_token, seal_json
from app.models import Document, Integration, Notification, Organization, Recipient, User, Webhook

from . import jobs, sessions
from .branding import DEFAULT_ACCENT, ink_on

# kind -> (subject, message). An organization can override both.
TEMPLATES: dict[str, tuple[str, str]] = {
    "sign_request": ("{sender} asks you to sign “{title}”",
                     "{sender} sent you “{title}” to sign."),
    "approve_request": ("{sender} asks you to approve “{title}”",
                        "{sender} sent you “{title}” to approve."),
    "review_request": ("{sender} asks you to review “{title}”",
                       "{sender} sent you “{title}” to review."),
    "acknowledge_request": ("{sender} asks you to acknowledge “{title}”",
                            "{sender} sent you “{title}” to read and acknowledge."),
    "reminder": ("Reminder: “{title}” is waiting for you",
                 "“{title}” is still waiting for you. It is due {due}."),
    "overdue": ("Overdue: “{title}”", "“{title}” was due {due} and is still waiting for you."),
    "escalation": ("Escalation: “{title}” is overdue",
                   "{name} has not acted on “{title}”, which was due {due}."),
    "completed": ("Completed: “{title}”", "Everyone has finished “{title}”."),
    "rejected": ("Rejected: “{title}”", "{name} rejected “{title}”. {comment}"),
    "declined": ("Declined: “{title}”", "{name} declined to sign “{title}”. {comment}"),
    "changes_requested": ("Changes requested: “{title}”",
                          "{name} asked for changes to “{title}”. {comment}"),
    "delegated": ("{name} delegated “{title}” to you",
                  "{name} asked you to act on “{title}” in their place."),
    "expired": ("Expired: “{title}”", "“{title}” expired before everyone finished."),
    "cancelled": ("Cancelled: “{title}”",
                  "“{title}” was cancelled. You do not need to do anything."),
    "otp": ("Your code for “{title}”",
            "Your one-time code is {comment}. It works for 10 minutes. Do not share it."),
    "message": ("About “{title}”", "{comment}"),
    "attention": ("Attention needed: “{title}”", "{comment}"),
}  # fmt: skip
PASSWORD_LINK_MINUTES = 24 * 60
TO_SIGNING = {"sign_request", "approve_request", "review_request", "acknowledge_request",
              "reminder", "overdue", "delegated"}  # fmt: skip


def render(org: Organization, kind: str, values: dict[str, Any]) -> tuple[str, str]:
    override = (org.settings.get("email_templates") or {}).get(kind) or {}
    subject, body = TEMPLATES[kind]

    def fill(template: str) -> str:
        for key in ("sender", "title", "name", "due", "comment"):
            template = template.replace("{" + key + "}", str(values.get(key) or ""))
        return template.strip()

    line = fill(override.get("subject") or subject)
    return " ".join(line.split())[:200], fill(override.get("body") or body)


def _values(doc: Document, extra: dict[str, Any]) -> dict[str, Any]:
    return {"title": doc.title, "sender": doc.owner.full_name, **extra}


def to_user(
    db: Session, user: User, kind: str, doc: Document, *, dedupe: str, link: str | None = None,
    **extra: Any,
) -> None:  # fmt: skip
    """Notify one person once per ``dedupe`` key, in the app and by email if they want it."""
    if user.status != "active":
        return
    org = db.get_one(Organization, user.org_id)
    link = link or f"/documents/{doc.id}"
    subject, body = render(org, kind, _values(doc, extra))
    created = db.execute(
        insert(Notification)
        .values(
            id=uuid.uuid4(), org_id=user.org_id, user_id=user.id, kind=kind, title=subject,
            body=body, document_id=doc.id, link=link, dedupe_key=dedupe,
        )
        .on_conflict_do_nothing()
        .returning(Notification.id)
    ).scalar()  # fmt: skip
    if created and kind not in (user.prefs.get("email_muted") or []):
        email(db, org, user.email, subject, body, dedupe=f"{user.id}:{dedupe}",
              link=settings.base_url + link)  # fmt: skip


def alert(db: Session, user: User, title: str, body: str, link: str, *, dedupe: str) -> None:
    """Tell one person about something that is not a document."""
    db.execute(
        insert(Notification)
        .values(id=uuid.uuid4(), org_id=user.org_id, user_id=user.id, kind="attention",
                title=title[:200], body=body, link=link, dedupe_key=dedupe)
        .on_conflict_do_nothing()
    )  # fmt: skip
    org = db.get_one(Organization, user.org_id)
    email(db, org, user.email, title[:200], body, dedupe=f"{user.id}:{dedupe}",
          link=settings.base_url + link)  # fmt: skip


def to_recipient(
    db: Session, r: Recipient, kind: str, doc: Document, *, dedupe: str, **extra: Any
) -> None:
    signing = kind in TO_SIGNING
    if r.user_id:
        link = f"/sign/{r.id}" if signing else None
        to_user(db, db.get_one(User, r.user_id), kind, doc, dedupe=dedupe, link=link, **extra)
        return
    org = db.get_one(Organization, doc.org_id)
    subject, body = render(org, kind, _values(doc, extra))
    email(db, org, r.email, subject, body, dedupe=f"{r.id}:{dedupe}",
          recipient_id=r.id if signing or kind == "completed" else None)  # fmt: skip


def password_link(db: Session, user: User, *, new: bool) -> None:
    """Email a link for choosing a password. It stops working once a password was chosen."""
    org = db.get_one(Organization, user.org_id)
    token = sessions.encode("password", str(user.id), PASSWORD_LINK_MINUTES,
                            state=sessions.password_state(user))  # fmt: skip
    subject = "Choose your password" if new else "Choose a new password"
    lead = "An account was created for you." if new else "An administrator sent you this link."
    email(db, org, user.email, subject,
          f"{lead} Use the button to choose a password. It works once, within 24 hours.",
          dedupe=f"password:{digest(token)[:32]}", link=f"{settings.base_url}/password#{token}")  # fmt: skip


def signing_link(db: Session, r: Recipient, expires: datetime) -> str:
    """Issue a link that replaces the previous one. Only its hash is stored."""
    token = new_token("sl_")
    r.token_hash, r.token_expires_at = digest(token), expires
    db.flush()
    return f"{settings.base_url}/s#{token}"  # a fragment never reaches a server log


def email(
    db: Session, org: Organization, to: str, subject: str, body: str, *, dedupe: str,
    link: str | None = None, recipient_id: uuid.UUID | None = None,
) -> None:  # fmt: skip
    """Queue an email. With ``recipient_id`` the worker creates the signing link when it sends.

    The queued content is encrypted, because it can hold a one-time code.
    """
    sealed = seal_json({"to": to, "subject": subject, "body": body, "link": link}, "email")
    jobs.enqueue(db, "email", org.id, dedupe=f"email:{dedupe}", sealed=sealed,
                 recipient_id=str(recipient_id) if recipient_id else None)  # fmt: skip


def html_email(org: Organization, body: str, link: str | None) -> str:
    brand = org.settings.get("branding") or {}
    name = html.escape(brand.get("display_name") or org.name)
    accent = brand.get("accent") or DEFAULT_ACCENT
    logo = brand.get("logo_url") or ""
    mark = f'<strong style="font-size:18px">{name}</strong>'
    if logo.startswith("https://"):
        mark = f'<img src="{html.escape(logo, quote=True)}" alt="{name}" height="32">'
    action = ""
    if link:
        action = (
            f'<p style="margin:28px 0"><a href="{html.escape(link, quote=True)}" '
            f'style="background:{accent};color:{ink_on(accent)};padding:12px 20px;border-radius:6px;'
            'text-decoration:none;font-weight:600">Open document</a></p>'
        )
    text = "<br>".join(html.escape(body).split("\n"))
    footer = html.escape(
        brand.get("email_footer") or "This message is personal. Do not forward it."
    )
    return (
        '<!doctype html><html><body style="font-family:Segoe UI,Helvetica,Arial,sans-serif;'
        f'color:#111827;max-width:560px;margin:0 auto;padding:24px">{mark}'
        f'<p style="margin-top:24px;line-height:1.5">{text}</p>{action}'
        f'<p style="color:#6b7280;font-size:12px">{footer}</p></body></html>'
    )


def emit(db: Session, org_id: uuid.UUID, event: str, doc: Document, **data: Any) -> None:
    """Publish an event. It carries identifiers and status, never document contents."""
    payload = {
        "id": str(uuid.uuid4()), "event": event, "occurred_at": datetime.now(UTC).isoformat(),
        "document": {"id": str(doc.id), "title": doc.title, "status": doc.status}, "data": data,
    }  # fmt: skip
    for hook in db.scalars(select(Webhook).where(Webhook.org_id == org_id, Webhook.active)):
        if "*" in hook.events or event in hook.events:
            jobs.enqueue(db, "webhook", org_id, dedupe=f"webhook:{hook.id}:{payload['id']}",
                         max_attempts=8, webhook_id=str(hook.id), body=payload)  # fmt: skip
    teams = select(Integration.id).where(
        Integration.org_id == org_id, Integration.kind == "teams", Integration.enabled
    )
    if event.startswith("document.") and db.scalar(teams):
        jobs.enqueue(db, "teams", org_id, dedupe=f"teams:{payload['id']}", body=payload)
