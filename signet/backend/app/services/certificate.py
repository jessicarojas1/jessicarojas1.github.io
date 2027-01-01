"""The Certificate of Completion: a separate PDF, so it never touches the signed document."""

from __future__ import annotations

import io
from datetime import UTC, datetime
from typing import Any
from xml.sax.saxutils import escape
from zoneinfo import ZoneInfo

import qrcode
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import Image, KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models import AuditEvent, Document, DocumentVersion, Organization, SignatureEvent
from app.pdf.render import FONT, FONT_BOLD, register_fonts
from app.workflow.calendar import org_zone

from .branding import DEFAULT_ACCENT, heading_on_white, pdf_logo

METHODS = {
    "account": "Signed in to an account", "password": "Password sign-in", "sso": "Single sign-on",
    "password+totp": "Password and authenticator app",
    "emergency+totp": "Emergency account and authenticator app",
    "passkey": "Passkey", "emergency+passkey": "Emergency account and passkey",
    "emergency": "Emergency account", "link": "Personal emailed link only",
    "email_otp": "Emailed link and one-time code", "access_code": "Emailed link and access code",
}  # fmt: skip
ACTIONS = {
    "sign": "Signed", "approve": "Approved", "review": "Reviewed", "acknowledge": "Acknowledged",
    "reject": "Rejected", "decline": "Declined", "request_changes": "Requested changes",
    "return": "Returned to the previous step",
}  # fmt: skip


LABELS = {
    "document.created": "Created", "document.viewed": "Opened", "document.sign": "Signed",
    "document.approve": "Approved", "document.review": "Reviewed",
    "document.acknowledge": "Acknowledged", "document.delegated": "Delegated",
    "document.reject": "Rejected", "document.decline": "Declined",
    "document.request_changes": "Changes requested", "document.return": "Returned a step",
    "document.downloaded": "Downloaded", "document.reminded": "Reminder sent",
    "document.shared": "Shared", "document.transferred": "Ownership transferred",
    "document.attachment_added": "Attachment added", "document.round_started": "New round started",
    "document.recipient_corrected": "Recipient corrected",
    "signer.code_sent": "One-time code sent", "signer.code_rejected": "Wrong code entered",
    "signer.authenticated": "Identity confirmed", "signer.consented": "Agreed to sign electronically",
    "signer.consent_withdrawn": "Withdrew consent to sign electronically",
    "signer.paper_requested": "Asked for a paper copy",
    "signer.certificate_presented": "Certificate presented", "sign.requested": "Signature requested",
    "approve.requested": "Approval requested", "review.requested": "Review requested",
    "acknowledge.requested": "Acknowledgement requested", "workflow.escalated": "Escalated",
}  # fmt: skip


MATCHES = {
    "same": "The certificate names the invited email address",
    "different": "The certificate names another email address than the invited one",
    "not_stated": "The certificate names no email address",
}


def build(db: Session, doc: Document, final: DocumentVersion, completed: datetime) -> bytes:
    register_fonts()
    org = db.get_one(Organization, doc.org_id)
    zone = org_zone(org)
    brand = org.settings.get("branding") or {}
    accent = colors.HexColor(heading_on_white(brand.get("accent") or DEFAULT_ACCENT))
    base = ParagraphStyle("b", fontName=FONT, fontSize=8, leading=11)
    small = ParagraphStyle("s", parent=base, fontSize=7, leading=9.5)
    head = ParagraphStyle("h", parent=base, fontName=FONT_BOLD, fontSize=10.5, leading=15,
                          textColor=accent, spaceBefore=9, spaceAfter=3)  # fmt: skip
    title = ParagraphStyle("t", parent=base, fontName=FONT_BOLD, fontSize=17, leading=22)

    def p(text: Any, style: ParagraphStyle = base) -> Paragraph:
        return Paragraph(escape(str(text if text not in (None, "") else "Not recorded")), style)

    def rows(items: list[tuple[str, Any]]) -> Table:
        table = Table([[p(k), p(v)] for k, v in items], colWidths=[42 * mm, 132 * mm])
        table.setStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("TOPPADDING", (0, 0), (-1, -1), 1.5),
                        ("BOTTOMPADDING", (0, 0), (-1, -1), 1.5),
                        ("LINEBELOW", (0, 0), (-1, -1), 0.25, colors.HexColor("#e5e7eb"))])  # fmt: skip
        return table

    def when(value: datetime, tz: ZoneInfo = zone) -> str:
        local = value.astimezone(tz)
        return f"{value.astimezone(UTC):%Y-%m-%d %H:%M:%S} UTC ({local:%H:%M:%S %Z}, {tz.key})"

    original = next(v for v in doc.versions if v.kind == "original")
    verify = f"{settings.base_url}/verify/{doc.verification_code}"
    qr = io.BytesIO()
    qrcode.make(verify, box_size=6, border=1).save(qr, "PNG")
    qr.seek(0)
    name = brand.get("display_name") or org.name
    logo = pdf_logo(org, 60 * mm, 12 * mm)
    top = Table([[p("Certificate of Completion", title), Image(qr, 24 * mm, 24 * mm)],
                 [[*([logo, Spacer(1, 4)] if logo else []), p(name)], ""]],
                colWidths=[148 * mm, 26 * mm])  # fmt: skip
    top.setStyle([("SPAN", (1, 0), (1, 1)), ("VALIGN", (0, 0), (-1, -1), "TOP")])
    story: list[Any] = [
        top, p("Document", head),
        rows([
            ("Name", doc.title), ("Document ID", doc.id), ("Workflow round", doc.round),
            ("Sent by", f"{doc.owner.full_name} <{doc.owner.email}>"),
            ("Completed", when(completed)), ("Pages", len(final.pages)),
            ("Original SHA-256", original.sha256), ("Final SHA-256", final.sha256),
        ]),
        p("Participants", head),
    ]  # fmt: skip
    events = db.scalars(
        select(SignatureEvent)
        .where(SignatureEvent.document_id == doc.id, SignatureEvent.round == doc.round)
        .order_by(SignatureEvent.occurred_at)
    )
    for e in events:
        items: list[tuple[str, Any]] = [
            (ACTIONS.get(e.action, e.action), when(e.occurred_at, _zone(e.timezone, zone))),
            ("Identity check", METHODS.get(e.auth_method, e.auth_method)),
        ]
        if e.method:
            items.append(("Signature type", _method(e)))
        if e.certificate:
            items += [("Certificate", e.certificate["subject"]),
                      ("Issued by", e.certificate["issuer"])]  # fmt: skip
            if (match := e.certificate.get("email_match")) in MATCHES:
                items.append(("Address check", MATCHES[match]))
        if e.consent_hash:
            items.append(("Electronic consent", f"Given. Disclosure SHA-256 {e.consent_hash}"))
        if e.comment:
            items.append(("Comment", e.comment))
        if e.ip:
            items.append(("IP address", e.ip))
        items += [("Document before", e.sha256_before), ("Document after", e.sha256_after),
                  ("Event ID", e.id)]  # fmt: skip
        story.append(KeepTogether([p(f"{e.signer_name} <{e.signer_email}>"), rows(items),
                                   Spacer(1, 6)]))  # fmt: skip
    story.append(p("Activity", head))
    log = db.scalars(
        select(AuditEvent).where(AuditEvent.org_id == doc.org_id, AuditEvent.target_id == str(doc.id),
                                 AuditEvent.action.in_([*LABELS, "document.status"]))
        .order_by(AuditEvent.seq)
    ).all()  # fmt: skip
    for e in log[-250:]:
        if e.action == "document.status":
            what = f"Status changed to {str(e.data.get('after')).replace('_', ' ')}"
        else:
            what = LABELS[e.action]
        who = e.data.get("recipient") if e.action.endswith(".requested") else e.actor_label
        story.append(p(f"{e.occurred_at:%Y-%m-%d %H:%M:%S} UTC   {what}   {who or e.actor_type}",
                       small))  # fmt: skip
    story += [
        p("How to verify", head),
        p(f"Open {verify} or scan the code, then compare the SHA-256 of your file with the final "
          "SHA-256 above. Any PDF reader that supports digital signatures can also check the seal "
          "without this service, once it trusts the certificate that made it."),
        p("This certificate records what the system observed. It is not legal advice, and an "
          "electronic signature is not the same as a certificate-based digital signature."),
    ]  # fmt: skip
    out = io.BytesIO()
    SimpleDocTemplate(out, pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm, topMargin=16 * mm,
                      bottomMargin=16 * mm, title=f"Certificate of Completion: {doc.title}",
                      author=name).build(story)  # fmt: skip
    return out.getvalue()


def _method(e: SignatureEvent) -> str:
    kind = {"typed": "Electronic, typed", "drawn": "Electronic, drawn",
            "uploaded": "Electronic, uploaded image", "saved": "Electronic, saved signature",
            "certificate": "Certificate-based digital signature"}  # fmt: skip
    return kind.get(e.method or "", e.method or "")


def _zone(name: str | None, default: ZoneInfo) -> ZoneInfo:
    try:
        return ZoneInfo(name) if name else default
    except (KeyError, ValueError):
        return default
