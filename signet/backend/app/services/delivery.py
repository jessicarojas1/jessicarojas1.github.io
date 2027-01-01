"""Job handlers that talk to the outside: email, webhooks and Microsoft Teams."""

from __future__ import annotations

import hashlib
import hmac
import json
import smtplib
import uuid
from datetime import UTC, datetime, timedelta
from email.message import EmailMessage
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core import outbound
from app.core.config import settings
from app.core.crypto import open_bytes, open_json
from app.core.errors import AppError
from app.models import (
    GONE,
    Document,
    Integration,
    Job,
    Organization,
    Recipient,
    Webhook,
    WebhookDelivery,
)
from app.workflow.lifecycle import IN_PROGRESS

from . import integrations, jobs, notify


@jobs.handler("email")
def send_email(db: Session, job: Job) -> None:
    mail = open_json(job.payload["sealed"], "email")
    org = db.get_one(Organization, job.org_id)
    link = mail["link"]
    if rid := job.payload["recipient_id"]:
        r = db.get_one(Recipient, uuid.UUID(rid), with_for_update=True)
        doc = db.get_one(Document, r.document_id)
        if r.status in GONE or not (doc.status in IN_PROGRESS or doc.completed_at):
            return  # recalled or reassigned since the email was queued
        link = notify.signing_link(db, r, _link_expiry(org, doc))
    message = EmailMessage()
    message["Subject"], message["From"], message["To"] = (
        mail["subject"],
        settings.mail_from,
        mail["to"],
    )
    message["Message-ID"] = f"<{job.id}@signet>"  # the same on a retry, so clients can merge them
    message["Auto-Submitted"] = "auto-generated"
    message.set_content(mail["body"] + (f"\n\n{link}\n" if link else "\n"))
    message.add_alternative(notify.html_email(org, mail["body"], link), subtype="html")
    transmit(db, org, message)


def transmit(db: Session, org: Organization, message: EmailMessage) -> None:
    if (row := integrations.find(db, org.id, "graph_mail")) is not None:
        integrations.send_mail(row, message.as_bytes())
    else:
        deliver(message)


def _link_expiry(org: Organization, doc: Document) -> datetime:
    now = datetime.now(UTC)
    days = int(org.settings.get("link_days") or 14)
    return now + timedelta(days=days)


def deliver(message: EmailMessage) -> None:
    if settings.mail_dir:
        folder = Path(settings.mail_dir)
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"{datetime.now(UTC):%Y%m%d%H%M%S%f}.eml").write_bytes(message.as_bytes())
        return
    if not settings.smtp_host:
        raise AppError(503, "email_not_configured", "Email is not set up (SIGNET_SMTP_HOST).")
    context = outbound.tls()
    if settings.smtp_security == "tls":
        client: smtplib.SMTP = smtplib.SMTP_SSL(settings.smtp_host, settings.smtp_port, timeout=30,
                                                context=context)  # fmt: skip
    else:
        client = smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=30)
    with client:
        if settings.smtp_security == "starttls":
            client.starttls(context=context)
        if settings.smtp_username:
            client.login(settings.smtp_username, settings.smtp_password)
        client.send_message(message)


def signature_header(secret: str, timestamp: int, body: bytes) -> str:
    """Receivers recompute this and reject old timestamps, which stops replays."""
    mac = hmac.new(secret.encode(), f"{timestamp}.".encode() + body, hashlib.sha256).hexdigest()
    return f"t={timestamp},v1={mac}"


@jobs.handler("webhook")
def send_webhook(db: Session, job: Job) -> None:
    hook = db.get(Webhook, uuid.UUID(job.payload["webhook_id"]))
    if hook is None or not hook.active:
        return
    payload = job.payload["body"]
    body = json.dumps(payload, separators=(",", ":")).encode()
    secret = open_bytes(hook.secret, "webhook").decode()
    status, error = None, None
    try:
        got = outbound.request(
            "POST", hook.url, content=body, timeout=15, max_bytes=100_000,
            headers={"Content-Type": "application/json", "User-Agent": "Signet-Webhook/1",
                     "X-Signet-Event": payload["event"], "X-Signet-Delivery": payload["id"],
                     "X-Signet-Signature":
                         signature_header(secret, int(datetime.now(UTC).timestamp()), body)},
        )  # fmt: skip
        status = got.status_code
        if not 200 <= status < 300:
            error = f"The receiver answered {status}."
    except AppError as exc:
        error = exc.message
    except Exception as exc:  # network errors: the type is enough to troubleshoot
        error = type(exc).__name__
    db.add(WebhookDelivery(
        org_id=hook.org_id, webhook_id=hook.id, event=payload["event"], payload=payload,
        status_code=status, delivered_at=None if error else datetime.now(UTC), error=error,
    ))  # fmt: skip
    if error:
        db.commit()  # keep the record of the failed attempt; the job itself is retried
        raise AppError(502, "webhook_failed", error)


@jobs.handler("teams")
def send_teams(db: Session, job: Job) -> None:
    """Post to a Teams workflow webhook. The address is set by an administrator."""
    row = db.scalars(
        select(Integration).where(Integration.org_id == job.org_id, Integration.kind == "teams")
    ).first()
    if row is None or not row.enabled or not row.secret:
        return
    event: dict[str, Any] = job.payload["body"]
    doc = event["document"]
    title = doc["title"] if row.config.get("include_title") else "A document"
    status = doc["status"].replace("_", " ")
    card = {
        "type": "AdaptiveCard", "version": "1.4",
        "$schema": "http://adaptivecards.io/schemas/adaptive-card.json",
        "body": [{"type": "TextBlock", "wrap": True, "weight": "Bolder", "text": title},
                 {"type": "TextBlock", "wrap": True, "text": f"Status: {status}"}],
        "actions": [{"type": "Action.OpenUrl", "title": "Open in Signet",
                     "url": f"{settings.base_url}/documents/{doc['id']}"}],
    }  # fmt: skip
    body = {"type": "message", "attachments": [
        {"contentType": "application/vnd.microsoft.card.adaptive", "content": card}]}  # fmt: skip
    got = outbound.request("POST", open_bytes(row.secret, "integration").decode(), json=body)
    if got.status_code >= 300:
        row.last_error = f"Teams answered {got.status_code}."
        db.commit()
        raise AppError(502, "teams_failed", row.last_error)
    row.last_ok_at, row.last_error = datetime.now(UTC), None
