"""Legal texts, document-type rules, limits on signer data, and requests about personal data.

The texts and rules shipped here are starting points, not legal advice. The organization records
who reviewed them (``review``), and a change to a text makes that review count as outdated.
"""

from __future__ import annotations

import hashlib
import ipaddress
import re
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from sqlalchemy import delete, func, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.models import (
    AuditEvent,
    AuthSession,
    Disclosure,
    Document,
    Notification,
    Organization,
    Passkey,
    Recipient,
    SignatureEvent,
    SignatureProfile,
    User,
)

Mode = Literal["ask", "confirmed", "unattended"]

DEFAULT_CONSENT = """{organization} asks you to read and sign this document electronically.

If you agree, your electronic signature is meant to have the same effect as one on paper, and \
{organization} may give you this document and notices about it electronically.

Your choices
- You do not have to agree. You can decline, or ask for a paper copy, on the signing page.
- You can withdraw your agreement at any time before you sign, from the menu there. \
What you signed before stays valid.
- Your agreement covers this document only.

Paper copies and contact
To get a paper copy, to withdraw your agreement or to correct your email address, contact {contact}. \
Ask there whether a paper copy costs anything.

What you need
A current web browser, an internet connection, an email address that you can read, and a program \
that opens PDF files. To keep the document, you need to be able to save or print it.

By agreeing, you confirm that you can open and read this text on your device, and that you can \
open, save or print PDF files."""

DRAFT_PRIVACY = """{organization} is responsible for the personal data used when you read and sign \
this document.

What is recorded
{recorded}

Why
To show who signed what and when, to keep the document safe from changes, and to prevent misuse.

How long
The evidence is kept together with the document for the retention period that {organization} has set. \
It cannot be changed or removed on its own, because it protects the document.

Who sees it
People at {organization} who are allowed to open the document, and the other people taking part in it. \
They can see your name, your email address and your actions in the document and its certificate.

Your rights
Depending on where you live, you may ask for a copy of your data, for corrections or for deletion, \
or object to its use. Contact {contact}. You may also complain to your data protection authority."""

# Starting points taken from the exceptions in the US ESIGN Act, 15 U.S.C. 7003.
DEFAULT_RULES: list[dict[str, Any]] = [
    {"name": "Wills and trusts", "action": "warn",
     "words": ["last will", "will and testament", "codicil", "testamentary trust"],
     "note": "Wills, codicils and testamentary trusts often need ink and witnesses."},
    {"name": "Family law", "action": "warn",
     "words": ["adoption agreement", "adoption papers", "divorce", "child custody", "prenuptial"],
     "note": "Adoption, divorce and other family matters often have their own rules."},
    {"name": "Court documents", "action": "warn",
     "words": ["court order", "court filing", "affidavit", "subpoena", "pleading"],
     "note": "Court orders, notices and filings often need the form that the court sets."},
    {"name": "Notices about a home", "action": "warn",
     "words": ["eviction", "foreclosure", "repossession", "notice of default", "right to cure"],
     "note": "Notices about losing a primary residence may have to be on paper."},
    {"name": "Ending utilities or insurance", "action": "warn",
     "words": ["utility shutoff", "utility termination", "cancellation of health insurance",
               "cancellation of life insurance", "termination of health insurance"],
     "note": "Notices that end utilities, health or life insurance may have to be on paper."},
    {"name": "Recalls and dangerous goods", "action": "warn",
     "words": ["product recall", "recall notice", "hazardous materials", "dangerous goods"],
     "note": "Safety recalls and papers that travel with dangerous goods may have to be on paper."},
]  # fmt: skip


def options(org: Organization) -> dict[str, Any]:
    """The stored settings with every default filled in."""
    got = org.settings.get("legal") or {}
    return {
        "contact": got.get("contact") or "", "privacy_notice": got.get("privacy_notice") or "",
        "ip": got.get("ip") or "full", "device": got.get("device") is not False,
        "session_days": got.get("session_days"),
        "rules": DEFAULT_RULES if got.get("rules") is None else got["rules"],
        "review": got.get("review"),
    }  # fmt: skip


# ------------------------------------------------------------------ texts


def _fill(org: Organization, text: str) -> str:
    brand = (org.settings.get("branding") or {}).get("display_name") or org.name
    o = options(org)
    kept = ["your name and email address", "how your identity was checked",
            "the time and time zone of your actions"]  # fmt: skip
    if o["ip"] != "none":
        kept.append("your IP address" if o["ip"] == "full" else "a shortened IP address")
    if o["device"]:
        kept.append("the type of your browser")
    kept.append("what you enter, and your signature")
    values = {"organization": brand, "contact": o["contact"] or "the person who sent it to you",
              "recorded": ", ".join(kept)[0].upper() + ", ".join(kept)[1:] + "."}  # fmt: skip
    # One pass, so a name that looks like a placeholder is not filled in again.
    return re.sub(r"\{(organization|contact|recorded)\}", lambda m: values[m[1]], text)


def consent_text(org: Organization) -> str:
    return _fill(org, org.settings.get("consent_text") or DEFAULT_CONSENT)


def privacy_text(org: Organization) -> str | None:
    """Only a notice that the organization published is shown. The draft is never used silently."""
    text = options(org)["privacy_notice"]
    return _fill(org, text) if text else None


def fingerprint(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def keep(db: Session, org: Organization, kind: str, text: str) -> str:
    """Store the exact wording once. Evidence refers to it by its hash."""
    sha = fingerprint(text)
    db.execute(
        insert(Disclosure)
        .values(id=uuid.uuid4(), org_id=org.id, kind=kind, sha256=sha, text=text,
                created_at=datetime.now(UTC))
        .on_conflict_do_nothing()
    )  # fmt: skip
    return sha


def texts_hash(org: Organization) -> str:
    """What a legal review covers: both texts as people see them, and the document rules."""
    o = options(org)
    rules = repr([[r[k] for k in ("name", "action", "words", "note")] for r in o["rules"]])
    return fingerprint("\0".join([consent_text(org), privacy_text(org) or "", rules]))


# ------------------------------------------------------------------ document types


def _plain(text: str) -> str:
    return " ".join(text.casefold().split())


def matches(org: Organization, *texts: str | None) -> list[dict[str, Any]]:
    """Rules whose words occur as whole words in the type or title."""
    hay = [_plain(t) for t in texts if t]
    return [
        r for r in options(org)["rules"]
        if any(re.search(rf"(?<!\w){re.escape(_plain(w))}(?!\w)", h) for w in r["words"]
               for h in hay)
    ]  # fmt: skip


def check_type(org: Organization, doc: Document, mode: Mode) -> list[dict[str, Any]]:
    """Stop blocked types. A person has to confirm a warning; automated sending is recorded."""
    found = matches(org, doc.doc_type, doc.title)
    brief = [{"name": r["name"], "note": r["note"]} for r in found]
    for r in found:
        if r["action"] == "block":
            raise AppError(422, "legal_blocked",
                           f"“{r['name']}” may not be sent for electronic signature. {r['note']}",
                           brief)  # fmt: skip
    if found and mode == "ask":
        raise AppError(409, "legal_warning", "This kind of document may need a signature on paper. "
                       "Confirm that electronic signing is allowed.", brief)  # fmt: skip
    return brief


# ------------------------------------------------------------------ signer data


def shorten(ip: str | None) -> str | None:
    """Keep the network, drop the device: /24 for IPv4, /48 for IPv6."""
    try:
        address = ipaddress.ip_address(ip or "")
    except ValueError:
        return None
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
        address = address.ipv4_mapped
    bits = 24 if address.version == 4 else 48
    return str(ipaddress.ip_network(f"{address}/{bits}", strict=False))


def origin(
    db: Session, org_id: uuid.UUID, ip: str | None, device: str | None
) -> tuple[str | None, str | None]:
    """Reduce address and browser to what the organization allows, before anything is stored."""
    o = options(db.get_one(Organization, org_id))
    kept = {"full": ip, "short": shorten(ip), "none": None}[o["ip"]]
    return kept, device if o["device"] else None


def purge_sessions(db: Session, now: datetime) -> None:
    """Delete records of ended sign-in sessions after the period each organization set."""
    for org in db.scalars(select(Organization)):
        if days := options(org)["session_days"]:
            ended = func.coalesce(AuthSession.revoked_at, AuthSession.expires_at)
            db.execute(
                delete(AuthSession).where(
                    AuthSession.org_id == org.id, ended < now - timedelta(days=days)
                )
            )


# ------------------------------------------------------------------ requests about a person

LIMIT = 5000


def person(db: Session, org_id: uuid.UUID, email: str) -> dict[str, Any]:
    """What is stored about one email address. Document contents and field values are left out."""
    email = email.strip().lower()
    user = db.scalars(
        select(User).where(User.org_id == org_id, func.lower(User.email) == email)
    ).first()
    who = [func.lower(Recipient.email) == email]
    if user:
        who.append(Recipient.user_id == user.id)
    parts = db.execute(
        select(Recipient, Document).join(Document, Document.id == Recipient.document_id)
        .where(Recipient.org_id == org_id, or_(*who)).order_by(Recipient.created_at).limit(LIMIT)
    ).all()  # fmt: skip
    signed = db.scalars(
        select(SignatureEvent).where(
            SignatureEvent.org_id == org_id,
            or_(func.lower(SignatureEvent.signer_email) == email,
                SignatureEvent.user_id == (user.id if user else None)),
        ).order_by(SignatureEvent.occurred_at).limit(LIMIT)
    ).all()  # fmt: skip
    ids = [str(r.id) for r, _ in parts] + ([str(user.id)] if user else [])
    log = db.scalars(
        select(AuditEvent).where(
            AuditEvent.org_id == org_id,
            or_(AuditEvent.actor_id.in_(ids), func.lower(AuditEvent.actor_label) == email),
        ).order_by(AuditEvent.seq).limit(LIMIT)
    ).all()  # fmt: skip
    out: dict[str, Any] = {
        "email": email, "created_at": datetime.now(UTC),
        "account": None, "sign_in_sessions": [], "saved_signatures": [], "passkeys": [],
        "taken_part_in": [
            {"document_id": d.id, "title": d.title, "status": d.status, "name": r.name,
             "email": r.email, "task": r.action, "result": r.status, "viewed_at": r.viewed_at,
             "consent_at": r.consent_at, "completed_at": r.completed_at,
             "retain_until": d.retain_until}
            for r, d in parts
        ],
        "signatures_and_decisions": [
            {"document_id": e.document_id, "at": e.occurred_at, "action": e.action,
             "name": e.signer_name, "email": e.signer_email, "identity_check": e.auth_method,
             "method": e.method, "ip": e.ip, "browser": e.user_agent, "time_zone": e.timezone,
             "comment": e.comment}
            for e in signed
        ],
        "activity": [
            {"at": e.occurred_at, "action": e.action, "target_type": e.target_type,
             "target_id": e.target_id, "ip": e.ip}
            for e in log
        ],
        "incomplete": max(len(parts), len(signed), len(log)) >= LIMIT,
        "not_included": "Contents of documents and attachments, values entered in fields, lists "
                        "for bulk sending, backups, and mentions of the person by others.",
    }  # fmt: skip
    if user:
        rows = db.scalars(select(AuthSession).where(AuthSession.user_id == user.id))
        saved = db.scalars(select(SignatureProfile).where(SignatureProfile.user_id == user.id))
        out["account"] = {
            "name": user.full_name, "status": user.status, "created_at": user.created_at,
            "last_login_at": user.last_login_at,
            "notifications": db.scalar(select(func.count()).select_from(Notification)
                                       .where(Notification.user_id == user.id)),
        }  # fmt: skip
        out["sign_in_sessions"] = [
            {"started_at": s.created_at, "last_seen_at": s.last_seen_at, "ip": s.ip,
             "browser": s.user_agent} for s in rows
        ]  # fmt: skip
        out["saved_signatures"] = [
            {"kind": p.kind, "method": p.method, "created_at": p.created_at} for p in saved
        ]
        keys = db.scalars(select(Passkey).where(Passkey.user_id == user.id))
        out["passkeys"] = [
            {"name": k.name, "created_at": k.created_at, "last_used_at": k.last_used_at}
            for k in keys
        ]
    return out
