"""Sending documents, acting on them, and completing them."""

from __future__ import annotations

import asyncio
import base64
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from cryptography import x509
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.context import Actor, system_actor
from app.core.crypto import digest
from app.core.errors import AppError, conflict, forbidden, invalid
from app.models import (
    GONE,
    DigitalSignSession,
    Document,
    DocumentAttachment,
    DocumentField,
    Job,
    Organization,
    Recipient,
    RetentionPolicy,
    SignatureEvent,
    SignatureProfile,
    User,
    WorkflowInstance,
    WorkflowTask,
    WorkflowVersion,
)
from app.pdf import cms, sandbox
from app.workflow import engine
from app.workflow.engine import Engine
from app.workflow.graph import Graph, simple, validate
from app.workflow.lifecycle import IN_PROGRESS, move

from . import (
    audit,
    certificate,
    documents,
    integrations,
    jobs,
    legal,
    notify,
    storage,
    trust,
    values,
)
from .branding import uploaded_logo

DIGITAL_MINUTES = 15


def pdf_name(field: DocumentField) -> str:
    return f"Signet_{field.id.hex}"


def as_pdf_field(doc: Document, f: DocumentField, **extra: Any) -> dict[str, Any]:
    assert doc.current_version is not None
    return {
        "pdf_name": pdf_name(f), "type": f.type, "page": f.page, "x": f.x, "y": f.y, "w": f.w,
        "h": f.h, "label": f.label or f.key, "source_name": f.source_name,
        "rotate": doc.current_version.pages[f.page]["rotate"],
        "font_size": f.config.get("font_size"), "color": f.config.get("color"),
        "align": f.config.get("align"), **extra,
    }  # fmt: skip


# ------------------------------------------------------------------ sending


def _check_recipients(db: Session, doc: Document, actor: Actor) -> None:
    org = db.get_one(Organization, doc.org_id)
    policy = doc.classification.policy
    outside = [r for r in doc.recipients if r.user_id is None and r.status not in GONE]
    if outside:
        actor.require("document.external")
        if not org.settings.get("external_signing", True):
            raise forbidden("Your organization does not allow external recipients.")
        if not policy.get("allow_external"):
            raise forbidden(f"“{doc.classification.name}” documents cannot be sent outside.")
    for r in outside:
        if r.auth_method == "account":
            raise invalid("auth_method", f"Choose how {r.name} proves who they are.")
        if r.auth_method == "link" and not policy.get("allow_link_auth"):
            raise invalid("auth_method", f"{r.name} needs a one-time code or an access code for "
                                         f"“{doc.classification.name}” documents.")  # fmt: skip
        if r.auth_method == "access_code" and not r.access_code_hash:
            raise invalid("access_code", f"Set an access code for {r.name}.")
    for r in doc.recipients:
        if r.user_id and (r.user is None or r.user.status != "active"):
            raise invalid("recipient_disabled", f"{r.name} no longer has an active account.")


def _check_fields(doc: Document) -> None:
    assert doc.current_version is not None
    signed = doc.current_version.signatures
    if any(s["docmdp"] == 1 for s in signed):
        raise invalid("pdf_certified_locked", "The author certified this PDF with no changes "
                                              "allowed, so nobody can sign it.")  # fmt: skip
    for f in doc.fields:
        if signed and f.type != "digital_signature":
            raise invalid(
                "pdf_signed", "This PDF is already digitally signed. Only certificate signature "
                "fields can be added, because any other field would break the signature.",
            )  # fmt: skip
        if f.recipient_id is None and f.type not in ("readonly", "stamp"):
            raise invalid("field_recipient", f"Choose who fills “{f.label or f.key}”.")
        for name in ("visible_if", "required_if"):
            values.logic_of(f.config, name)
    for r in doc.recipients:
        mine = [f.type for f in doc.fields if f.recipient_id == r.id]
        if r.action == "sign" and not {"signature", "digital_signature", "initials"} & set(mine):
            raise invalid("signature_missing", f"Place a signature field for {r.name}.")
        if mine.count("digital_signature") > 1:
            raise invalid("one_certificate", f"{r.name} can have one certificate signature field.")
        if mine and r.action in ("cc", "observe"):
            raise invalid(
                "field_recipient", f"{r.name} only receives a copy and cannot fill fields."
            )


def graph_for(db: Session, doc: Document) -> Graph:
    if doc.workflow_version_id:
        version = db.get_one(WorkflowVersion, doc.workflow_version_id)
        if version.status != "published" or not version.definition.active:
            raise conflict(
                "workflow_inactive", "This workflow is no longer active. Choose another."
            )
        return Graph.model_validate(version.graph)
    people = [
        {"role_key": r.role_key, "label": r.name, "action": r.action, "position": r.position,
         "due_days": r.due_days}
        for r in doc.recipients if r.status not in GONE
    ]  # fmt: skip
    return simple(people, doc.routing)


def _match_workflow(doc: Document, graph: Graph) -> None:
    """Everybody's task follows from the workflow. Nobody who should act may be left out.

    Without this check a document could complete although a signature was never asked for.
    """
    steps: dict[str, list[str]] = {}
    for n in graph.nodes:
        if n.type in engine.HUMAN:
            for key in n.config.participants:
                steps.setdefault(key, []).append(engine.ACTION[n.type])
    for r in doc.recipients:
        if r.status in GONE or r.action in ("cc", "observe") and r.role_key not in steps:
            continue
        tasks = steps.get(r.role_key)
        if not tasks:
            raise invalid("participant_unused", f"The workflow has no task for {r.name}. Choose "
                                                "their place in it, or let them get a copy.")  # fmt: skip
        r.action = "sign" if "sign" in tasks else tasks[0]
        signs = any(f.recipient_id == r.id and f.type in documents.SIGN_TYPES for f in doc.fields)
        if signs and r.action != "sign":
            raise invalid("participant_signature", f"{r.name} has a signature field but does not "
                                                   "sign in this workflow.")  # fmt: skip


def send(db: Session, doc: Document, actor: Actor, mode: legal.Mode = "ask") -> None:
    """Freeze the prepared document and start its workflow. The caller holds the lock."""
    actor.require("document.send")
    documents.require_editable(doc)
    org = db.get_one(Organization, doc.org_id)
    warned = legal.check_type(org, doc, mode)
    now = values.utcnow()
    graph = graph_for(db, doc)
    engine.resolve_participants(db, doc, graph)
    if doc.workflow_version_id:
        _match_workflow(doc, graph)
    acting = [r for r in doc.recipients if r.action not in ("cc", "observe")]
    if not acting:
        raise invalid("no_recipients", "Add at least one person who signs or approves.")
    if doc.due_at and doc.due_at <= now:
        raise invalid("due_at", "The deadline has already passed.")
    if doc.expiration_date and doc.expiration_date < now.date():
        raise invalid("expiration_date", "The expiration date has already passed.")
    _check_recipients(db, doc, actor)
    _check_fields(doc)
    if problems := validate(graph):
        raise invalid("workflow_invalid", problems[0]["message"], problems)
    version = doc.current_version
    assert version is not None
    if doc.fields and not version.signatures:
        items = [as_pdf_field(doc, f) for f in doc.fields]
        _, data = sandbox.run("prepare", storage.load(version.blob), fields=items,
                              title=doc.title, want_output=True)  # fmt: skip
        assert data is not None
        fixed = [f for f in doc.fields if f.recipient_id is None]
        filled = []
        for f in fixed:
            f.value = f.config.get("default") or (
                f"{org.name} {now:%Y-%m-%d}" if f.type == "stamp" else None
            )
            f.filled_at = now
            filled.append(as_pdf_field(doc, f, value=f.value, image=_stamp(org, f)))
        if filled:
            _, data = sandbox.run("fill", data, fields=filled, want_output=True)
            assert data is not None
        documents.add_version(db, doc, data, "prepared", actor, pages=version.pages,
                              note="Prepared for signing")  # fmt: skip
    doc.sent_at = doc.sent_at or now
    move(db, doc, "sent", actor)
    if warned:
        audit.record(db, actor, "document.legal_warning", "document", doc.id,
                     rules=[w["name"] for w in warned], confirmed=mode == "confirmed")  # fmt: skip
    for r in doc.recipients:
        if r.action in ("cc", "observe"):
            r.status = "active"
    engine.start(db, doc, graph, actor)
    notify.emit(db, doc.org_id, "document.sent", doc)


def _stamp(org: Organization, f: DocumentField) -> str | None:
    logo = uploaded_logo(org) if f.type == "stamp" else None
    return base64.b64encode(logo).decode() if logo else None


def reopen(db: Session, doc: Document, actor: Actor) -> None:
    """After a recall or a change request: back to the clean file, ready for a new round.

    What people already signed stays in the earlier versions and events.
    """
    clean = [v for v in doc.versions if v.kind in ("original", "edited")][-1]
    doc.current_version_id = clean.id
    doc.round += 1
    for f in doc.fields:
        f.value = f.filled_at = None
    for r in reversed(doc.recipients):  # newest first, so a chain of delegations unwinds
        if r.status == "removed":
            continue
        if r.delegated_from_id:
            for f in doc.fields:
                if f.recipient_id == r.id:
                    f.recipient_id = r.delegated_from_id
            r.status = "delegated"
        else:
            r.status = "waiting"
        r.viewed_at = r.completed_at = r.consent_at = r.consent_hash = None
    db.flush()
    db.expire(doc, ["current_version", "fields", "recipients"])
    audit.record(db, actor, "document.round_started", "document", doc.id, round=doc.round)


def stop(db: Session, doc: Document, actor: Actor, status: str, reason: str) -> None:
    """Recall, cancel or void a document that is in progress."""
    if doc.finalizing:
        raise conflict("finalizing", "Everyone has finished. The document is being sealed.")
    if doc.status in IN_PROGRESS:
        Engine.load(db, doc, actor).stop(status, reason)
        if status == "recalled":
            reopen(db, doc, actor)
    elif status == "voided" and doc.status == "completed":
        move(db, doc, "voided", actor, reason)
        notify.emit(db, doc.org_id, "document.voided", doc)
    elif status == "cancelled" and doc.status in documents.EDITABLE:
        move(db, doc, "cancelled", actor, reason)
    else:
        raise conflict(
            "invalid_transition", "This is not possible in the document's current state."
        )


# ------------------------------------------------------------------ acting


@dataclass
class Signer:
    recipient: Recipient
    actor: Actor
    auth_method: str


@dataclass
class Submission:
    values: dict[str, Any]
    images: dict[str, tuple[str, bytes]]  # "signature" / "initials" -> (method, png)
    timezone: str | None
    version_sha256: str
    comment: str | None = None


def open_task(db: Session, r: Recipient) -> WorkflowTask:
    task = db.scalars(
        select(WorkflowTask).where(WorkflowTask.recipient_id == r.id, WorkflowTask.status == "open")
        .order_by(WorkflowTask.opened_at)
    ).first()  # fmt: skip
    if task is None:
        raise conflict(
            "nothing_to_do", "There is nothing for you to do on this document right now."
        )
    return task


def lock(db: Session, doc_id: uuid.UUID) -> Document:
    doc = db.get_one(Document, doc_id, with_for_update=True, populate_existing=True)
    if doc.status not in IN_PROGRESS:
        raise conflict("not_running", "This document is not in progress.")
    return doc


def profile_image(db: Session, actor: Actor, profile_id: uuid.UUID, kind: str) -> bytes:
    """A saved signature can only be used by the person it belongs to."""
    row = db.get(SignatureProfile, profile_id)
    if row is None or actor.user_id is None or row.user_id != actor.user_id or row.kind != kind:
        raise forbidden("This saved signature belongs to somebody else.")
    return storage.load(row.blob)


def _collect(
    db: Session, doc: Document, s: Signer, sub: Submission, now: datetime
) -> tuple[list[dict[str, Any]], str | None, DocumentField | None]:
    """Check the submission. Returns PDF values, the signature method and the certificate field."""
    r = s.recipient
    assert doc.current_version is not None
    if r.consent_at is None:
        raise conflict("consent_required", "Agree to sign electronically first.")
    if sub.version_sha256 != doc.current_version.sha256:
        raise conflict(
            "document_changed", "Someone else acted on this document. Review the latest version."
        )
    org = db.get_one(Organization, doc.org_id)
    mine = [f for f in doc.fields if f.recipient_id == r.id and f.filled_at is None]
    files = {
        str(a.field_id): a.filename
        for a in db.scalars(
            select(DocumentAttachment).where(DocumentAttachment.recipient_id == r.id)
        )
    }
    done = values.collect(
        mine, {f.key: f.value for f in doc.fields}, sub.values, r, org, now,
        signed={*sub.images, "digital_signature"}, attached=files,
    )  # fmt: skip
    drawn, digital, methods = [], None, set()
    for f in mine:
        value = done[str(f.id)]
        if f.type == "digital_signature":
            digital = f
            continue
        f.value, f.filled_at = value, now
        if value is None:
            continue
        extra: dict[str, Any] = {"value": value}
        if f.type in ("signature", "initials"):
            method, image = sub.images[f.type]
            methods.add(method)
            extra |= {
                "image": base64.b64encode(image).decode(),
                "pdf_value": f"Signed electronically by {r.name}, {now:%Y-%m-%d %H:%M:%S} UTC",
                "caption": [f"Electronically signed by {r.name}", f"{now:%Y-%m-%d %H:%M:%S} UTC"]
                if f.type == "signature" else [],
            }  # fmt: skip
        elif f.type == "stamp":
            extra["image"] = _stamp(org, f)
            if extra["image"] is None:
                extra |= {"caption": [value]}
        drawn.append(as_pdf_field(doc, f, **extra))
    db.flush()
    return drawn, methods.pop() if methods else None, digital


def act(db: Session, doc: Document, s: Signer, sub: Submission) -> None:
    """Sign electronically, approve, review or acknowledge."""
    task, now = open_task(db, s.recipient), values.utcnow()
    drawn, method, digital = _collect(db, doc, s, sub, now)
    if digital is not None:
        raise conflict("certificate_needed", "This document needs your certificate signature.")
    before = doc.current_version
    assert before is not None
    after = before.sha256
    if drawn:
        _, data = sandbox.run("fill", storage.load(before.blob), fields=drawn, want_output=True)
        assert data is not None
        after = _revision(db, doc, s, data, before.pages, before.signatures)
    _finish(db, doc, s, task, engine.ACTION[task.kind], method, sub, before.sha256, after, now)


def _revision(db: Session, doc: Document, s: Signer, data: bytes, pages: list[Any],
              signatures: list[Any]) -> str:  # fmt: skip
    note = f"{s.recipient.name} completed their part"
    version = documents.add_version(db, doc, data, "revision", s.actor, pages=pages,
                                    signatures=signatures, note=note)  # fmt: skip
    return version.sha256


def _finish(
    db: Session, doc: Document, s: Signer, task: WorkflowTask, action: str, method: str | None,
    sub: Submission, before: str, after: str, now: datetime,
    cert: dict[str, Any] | None = None, outcome: str = "done",
) -> None:  # fmt: skip
    r, a = s.recipient, s.actor
    event = SignatureEvent(
        org_id=doc.org_id, document_id=doc.id, recipient_id=r.id, task_id=task.id,
        user_id=a.user_id, occurred_at=now, round=doc.round, action=action, comment=sub.comment,
        signer_name=r.name, signer_email=r.email, auth_method=s.auth_method, method=method,
        ip=a.ip, user_agent=a.user_agent, timezone=sub.timezone, consent_hash=r.consent_hash,
        sha256_before=before, sha256_after=after, certificate=cert,
    )  # fmt: skip
    db.add(event)
    db.flush()
    audit.record(db, a, f"document.{action}", "document", doc.id, event=event.id,
                 recipient=r.email, method=method, before=before, sha256=after,
                 comment=sub.comment)  # fmt: skip
    Engine.load(db, doc, a).decide(task, outcome, sub.comment)
    if doc.status in documents.EDITABLE:
        reopen(db, doc, a)
    notify.emit(db, doc.org_id, f"recipient.{action}", doc, recipient=r.email)


DECISIONS = {"reject": "rejected", "decline": "declined", "request_changes": "changes_requested"}


def refuse(db: Session, doc: Document, s: Signer, action: str, comment: str,
           timezone: str | None) -> None:  # fmt: skip
    """Reject, decline, request changes, or return to the previous step."""
    task, now = open_task(db, s.recipient), values.utcnow()
    allowed = {"signature": {"decline", "request_changes", "return"},
               "approval": {"reject", "request_changes", "return"},
               "review": {"reject", "request_changes", "return"},
               "acknowledge": {"decline"}}[task.kind]  # fmt: skip
    if action not in allowed:
        raise conflict("action_not_allowed", "This action is not possible at this step.")
    assert doc.current_version is not None
    sha = doc.current_version.sha256
    if action == "return":
        Engine.load(db, doc, s.actor).return_to_previous(task, comment)
        audit.record(db, s.actor, "document.return", "document", doc.id, comment=comment,
                     recipient=s.recipient.email)  # fmt: skip
        return
    sub = Submission({}, {}, timezone, sha, comment)
    _finish(db, doc, s, task, action, None, sub, sha, sha, now, outcome=DECISIONS[action])


def legal_request(db: Session, doc: Document, s: Signer, kind: str, note: str) -> None:
    """Withdraw consent, or ask for paper. The owner is told and decides how to go on."""
    r = s.recipient
    if kind == "withdraw_consent":
        open_task(db, r)
        if r.consent_at is None:
            raise conflict("no_consent", "You have not agreed to sign electronically.")
        r.consent_at = r.consent_hash = None
        started = db.scalars(
            select(DigitalSignSession).where(
                DigitalSignSession.recipient_id == r.id, DigitalSignSession.used_at.is_(None)
            )
        )
        for row in started:
            row.expires_at = values.utcnow() - timedelta(seconds=1)
        action, text = "signer.consent_withdrawn", "withdrew their consent to sign electronically."
    else:
        action, text = "signer.paper_requested", "asks for a paper copy."
    audit.record(db, s.actor, action, "document", doc.id, recipient=r.email, comment=note)
    notify.to_user(db, doc.owner, "attention", doc, dedupe=f"legal:{uuid.uuid4()}",
                   comment=f"{r.name} ({r.email}) {text} {note}".strip())  # fmt: skip


def is_mandated(db: Session, doc: Document, r: Recipient) -> bool:
    """True when the workflow, and not the sender, chose this person."""
    graph = Engine.load(db, doc, system_actor(doc.org_id)).graph
    return any(p.key == r.role_key and p.resolve != "ask" for p in graph.participants)


def delegate(db: Session, doc: Document, r: Recipient, to: User, actor: Actor, reason: str) -> None:
    """Hand an open task to a colleague, who signs in their own name."""
    task = open_task(db, r)
    if to.org_id != doc.org_id or to.status != "active":
        raise invalid("delegate_target", "Choose an active colleague.")
    if any(o.user_id == to.id and o.status not in GONE for o in doc.recipients):
        raise conflict("already_recipient", f"{to.full_name} is already part of this document.")
    new = Recipient(
        org_id=doc.org_id, document_id=doc.id, role_key=r.role_key, name=to.full_name,
        email=to.email, user_id=to.id, position=r.position, action=r.action, status="active",
        auth_method="account", due_days=r.due_days, delegated_from_id=r.id,
    )  # fmt: skip
    db.add(new)
    db.flush()
    for f in doc.fields:
        if f.recipient_id == r.id and f.filled_at is None:
            f.recipient_id = new.id
    task.recipient_id = new.id
    r.status, r.token_hash, r.session_epoch = "delegated", None, r.session_epoch + 1
    db.flush()
    db.expire(doc, ["recipients", "fields"])
    db.expire(task, ["recipient"])
    notify.to_recipient(db, new, "delegated", doc, name=r.name, dedupe=f"delegate:{new.id}")
    audit.record(db, actor, "document.delegated", "document", doc.id, sender=r.email, to=to.email,
                 reason=reason)  # fmt: skip


# ------------------------------------------------------------------ certificate signatures


def digital_prepare(
    db: Session, doc: Document, s: Signer, sub: Submission, cert: x509.Certificate,
    chain: list[x509.Certificate],
) -> dict[str, Any]:  # fmt: skip
    """Build the PDF up to the signature and return the bytes the signer's key has to sign.

    Nothing is saved to the document yet: values are only kept once the signature arrives.
    """
    open_task(db, s.recipient)
    now = values.utcnow()
    evidence = trust.check_signer(db, doc.org_id, cert, chain)
    match = _certificate_match(db, doc, s.recipient, cert)
    with db.begin_nested() as undo:
        drawn, method, field = _collect(db, doc, s, sub, now)
        filled = {str(f.id): f.value for f in doc.fields if f.filled_at == now}
        undo.rollback()
    if field is None:
        raise conflict("no_certificate_field", "This document does not ask for a certificate.")
    version = doc.current_version
    assert version is not None
    subject = cert.subject.rfc4514_string()
    item = as_pdf_field(doc, field, image=None, caption=None, type="multiline")
    item |= {"value": f"Digitally signed by {_common_name(cert)}\n{now:%Y-%m-%d %H:%M:%S} UTC"}
    name = pdf_name(field)
    meta, prepared = sandbox.run(
        "prepare_signature", storage.load(version.blob), field_name=name,
        signed_at=now.isoformat(), signer_name=None, reason=sub.comment, fields=drawn,
        new_field=item if version.signatures and not _prepared(doc) else None, appearance=item,
        final=False, bytes_reserved=cms.RESERVED_BYTES, want_output=True,
    )  # fmt: skip
    assert prepared is not None
    attrs = asyncio.run(cms.signed_attributes(cert, chain, bytes.fromhex(meta["document_digest"])))
    blob = storage.save(db, doc.org_id, prepared, "application/pdf")
    row = DigitalSignSession(
        org_id=doc.org_id, document_id=doc.id, recipient_id=s.recipient.id,
        base_version_id=version.id, blob_id=blob.id,
        expires_at=now + timedelta(minutes=DIGITAL_MINUTES),
        state={
            "digest": meta["document_digest"], "start": meta["start"], "end": meta["end"],
            "attrs": base64.b64encode(attrs).decode(), "certificate": trust.der64(cert),
            "chain": [trust.der64(c) for c in chain], "values": filled, "now": now.isoformat(),
            "method": method, "timezone": sub.timezone, "comment": sub.comment, "field": name,
            "evidence": vars(evidence),
            "info": {"subject": subject, "issuer": cert.issuer.rfc4514_string(),
                     "serial": format(cert.serial_number, "x"),
                     "not_after": cert.not_valid_after_utc.isoformat(), "email_match": match},
            "attachments": _attached(db, s.recipient),
        },
    )  # fmt: skip
    db.add(row)
    db.flush()
    return {"session_id": row.id, "to_be_signed": base64.b64encode(attrs).decode(),
            "hash_algorithm": "SHA-256", "expires_at": row.expires_at}  # fmt: skip


def _attached(db: Session, r: Recipient) -> dict[str, str]:
    rows = db.scalars(select(DocumentAttachment).where(DocumentAttachment.recipient_id == r.id))
    return {str(a.field_id): str(a.blob_id) for a in rows}


def _certificate_match(db: Session, doc: Document, r: Recipient, cert: x509.Certificate) -> str:
    """Compare the addresses in the certificate with the person who was asked to sign.

    A trusted authority says who owns the certificate, not that this is the invited person.
    """
    names = trust.addresses(cert)
    if not names:
        return "not_stated"
    if r.email.lower() in names:
        return "same"
    org = db.get_one(Organization, doc.org_id)
    if org.settings.get("certificate_email_must_match", True):
        raise invalid(
            "certificate_other_person",
            f"This certificate belongs to {names[0]}, but {r.email} was asked to sign.",
        )
    return "different"


def _prepared(doc: Document) -> bool:
    return any(v.kind == "prepared" for v in doc.versions)


def _common_name(cert: x509.Certificate) -> str:
    names = cert.subject.get_attributes_for_oid(x509.NameOID.COMMON_NAME)
    return str(names[0].value) if names else cert.subject.rfc4514_string()


def digital_complete(
    db: Session, doc: Document, s: Signer, session_id: uuid.UUID, signature: bytes
) -> None:
    row = db.get(DigitalSignSession, session_id, with_for_update=True)
    now = values.utcnow()
    if row is None or row.recipient_id != s.recipient.id or row.used_at or row.expires_at < now:
        raise conflict("session_expired", "This signing session has ended. Start again.")
    if s.recipient.consent_at is None:
        raise conflict("consent_required", "Agree to sign electronically first.")
    base = doc.current_version
    assert base is not None
    if row.base_version_id != base.id:
        raise conflict("document_changed", "Someone else signed in the meantime. Start again.")
    st = row.state
    if st["attachments"] != _attached(db, s.recipient):
        raise conflict("document_changed", "An attachment was changed meanwhile. Start again.")
    place = cms.Placeholder(bytes.fromhex(st["digest"]), st["start"], st["end"])
    prepared = storage.load(row.blob)
    if cms.digest_file(prepared, place) != place.document_digest:
        raise AppError(500, "integrity", "The prepared document failed its integrity check.")

    def load(value: str) -> x509.Certificate:
        return x509.load_der_x509_certificate(base64.b64decode(value))

    content = asyncio.run(
        cms.assemble_external(
            load(st["certificate"]), [load(c) for c in st["chain"]], base64.b64decode(st["attrs"]),
            signature, trust.timestamper(),
        )
    )  # fmt: skip
    signed = cms.embed(prepared, place, content)
    evidence = st["evidence"]
    if evidence["ocsps"] or evidence["crls"]:
        _, with_dss = sandbox.run("add_dss", signed, want_output=True, **evidence)
        assert with_dss is not None
        signed = with_dss
    when = datetime.fromisoformat(st["now"])
    for f in doc.fields:
        if str(f.id) in st["values"]:
            f.value, f.filled_at = st["values"][str(f.id)], when
        elif pdf_name(f) == st["field"]:
            f.value, f.filled_at = "Signed", when
    row.used_at = now
    task = open_task(db, s.recipient)
    entry = {"field": st["field"], "timestamp_only": False, "docmdp": None}
    after = _revision(db, doc, s, signed, base.pages, [*base.signatures, entry])
    sub = Submission({}, {}, st["timezone"], base.sha256, st["comment"])
    _finish(db, doc, s, task, engine.ACTION[task.kind], "certificate", sub, base.sha256, after, now,
            cert=st["info"])  # fmt: skip


# ------------------------------------------------------------------ completion


@jobs.handler("finalize")
def finalize(db: Session, job: Job) -> None:
    """Seal the document, write the certificate of completion and tell everyone."""
    doc = db.get_one(Document, uuid.UUID(job.payload["document_id"]), with_for_update=True)
    if doc.completed_at is not None or not doc.finalizing:
        return
    actor, now = system_actor(doc.org_id), values.utcnow()
    last = doc.current_version
    assert last is not None
    sealed = trust.apply_seal(storage.load(last.blob), "Completed", now.isoformat())
    note = "Sealed by the organization" if trust.seal_signer() else "Completed without a seal"
    final = documents.add_version(db, doc, sealed, "final", actor, pages=last.pages, note=note,
                                  signatures=last.signatures, record=False)  # fmt: skip
    proof = trust.apply_seal(certificate.build(db, doc, final, now), "Evidence", now.isoformat())
    info, _ = sandbox.run("inspect", proof)
    documents.record_version(db, actor, final)
    cert = documents.add_version(db, doc, proof, "certificate", actor, pages=info["pages"],
                                 note="Certificate of Completion", current=False)  # fmt: skip
    policy = db.get(RetentionPolicy, doc.retention_policy_id) if doc.retention_policy_id else None
    if policy:
        doc.retain_until = now.date() + timedelta(days=policy.retain_days)
    # Set together with the status: a database trigger freezes the row from here on.
    doc.completed_at, doc.certificate_version_id, doc.finalizing = now, cert.id, False
    move(db, doc, "completed", actor)
    db.flush()
    seen = {doc.owner_id}
    notify.to_user(db, doc.owner, "completed", doc, dedupe=f"completed:{doc.id}")
    for r in doc.recipients:
        if r.status in GONE or (r.user_id and r.user_id in seen):
            continue
        seen.add(r.user_id or r.id)
        if r.status == "waiting":
            r.status = "skipped"  # their step was never reached
            continue
        notify.to_recipient(db, r, "completed", doc, dedupe=f"completed:{doc.id}")
    notify.emit(db, doc.org_id, "document.completed", doc, sha256=final.sha256)
    integrations.after_completion(db, doc)
    archive = db.scalar(
        select(WorkflowInstance.context["archive_on_completion"].as_boolean()).where(
            WorkflowInstance.document_id == doc.id, WorkflowInstance.round == doc.round
        )
    )
    if archive:
        move(db, doc, "archived", actor)
        doc.archived_at = now


def recipient_by_token(db: Session, token: str) -> Recipient:
    r = db.scalars(select(Recipient).where(Recipient.token_hash == digest(token))).first()
    if r is None:
        raise AppError(404, "link_invalid", "This link is not valid. Open the newest email, or ask "
                                            "the sender for a new link.")  # fmt: skip
    if r.token_expires_at is None or r.token_expires_at < values.utcnow():
        raise AppError(410, "link_expired", "This link has expired. Ask the sender for a new one.")
    return r
