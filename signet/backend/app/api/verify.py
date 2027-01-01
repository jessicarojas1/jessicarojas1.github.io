"""Verification portal. The public part confirms a code and a hash, and names nobody."""

from __future__ import annotations

import hashlib
import uuid
from datetime import UTC, datetime
from typing import Annotated, Any

from cryptography import x509
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.serialization import Encoding
from fastapi import APIRouter, Depends, File, Query, Request, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from app.core.db import scope_to_org
from app.core.errors import AppError, invalid, not_found
from app.models import Document, DocumentVersion, Organization, SignatureEvent, TrustedCertificate
from app.services import access, audit, scanning, trust

from .deps import CurrentActor, Db, client_ip, needs_scope, rate_limit, requires
from .signing import branding

router = APIRouter(prefix="/api/v1", tags=["verification"])


@router.get("/verify/{code}")
def verify(
    code: str, request: Request, db: Db,
    sha256: Annotated[str | None, Query(pattern="^[0-9a-f]{64}$")] = None,
) -> dict[str, Any]:  # fmt: skip
    """The browser hashes the file itself, so the document never leaves the reader's computer."""
    rate_limit(f"verify:{client_ip(request)}", 30)
    doc = db.scalars(select(Document).where(Document.verification_code == code.upper())).first()
    org = db.get(Organization, doc.org_id) if doc else None
    if doc is None or org is None or not org.settings.get("public_verification", True):
        raise AppError(404, "unknown_code", "No document matches this code.")
    scope_to_org(db, org.id)
    match = None
    if sha256:
        kinds = {v.sha256: v for v in doc.versions}
        found = kinds.get(sha256)
        match = "none" if found is None else (
            "final" if found.id == doc.current_version_id and doc.completed_at
            else "certificate" if found.id == doc.certificate_version_id else "earlier_version"
        )  # fmt: skip
    signed = db.scalar(
        select(func.count()).select_from(SignatureEvent).where(
            SignatureEvent.document_id == doc.id, SignatureEvent.round == doc.round,
            SignatureEvent.action.in_(["sign", "approve", "review", "acknowledge"]),
        )
    )  # fmt: skip
    state = "voided" if doc.status == "voided" else (
        "completed" if doc.completed_at else "not_completed"
    )  # fmt: skip
    return {"organization": branding(org), "state": state, "completed_at": doc.completed_at,
            "completed_steps": signed if doc.completed_at else None, "match": match}  # fmt: skip


@router.post("/verify-file", dependencies=[Depends(needs_scope("documents:read"))])
def verify_file(file: Annotated[UploadFile, File()], actor: CurrentActor, db: Db) -> dict[str, Any]:
    """Check any PDF: its signatures, and whether it is a version this organization holds."""
    data = file.file.read()
    scanning.check_size(data)
    scanning.malware(data)
    result = trust.validate_pdf(db, actor.org_id, data)
    sha = hashlib.sha256(data).hexdigest()
    known = db.scalars(
        select(Document).join(DocumentVersion, DocumentVersion.document_id == Document.id)
        .where(DocumentVersion.sha256 == sha, access.visible(actor))
    ).first()  # fmt: skip
    audit.record(db, actor, "file.verified", sha256=sha)
    return {"sha256": sha, "document": {"id": known.id, "title": known.title} if known else None,
            **result}  # fmt: skip


# ------------------------------------------------------------------ trusted certificates


class CertificateBody(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    pem: str = Field(max_length=20_000)


CanTrust = Annotated[Any, Depends(requires("security.certificates"))]


@router.get("/trusted-certificates")
def trusted(actor: CanTrust, db: Db) -> dict[str, Any]:
    rows = db.scalars(select(TrustedCertificate).order_by(TrustedCertificate.name))
    signer = trust.seal_signer()
    seal = None
    if signer is not None and signer.signing_cert is not None:
        cert = x509.load_der_x509_certificate(signer.signing_cert.dump())
        seal = {"subject": cert.subject.rfc4514_string(), "issuer": cert.issuer.rfc4514_string(),
                "not_after": cert.not_valid_after_utc}  # fmt: skip
    return {
        "seal": seal, "timestamps": trust.timestamper() is not None,
        "items": [{"id": c.id, "name": c.name, "kind": c.kind, "fingerprint": c.fingerprint,
                   "not_after": c.not_after} for c in rows],
    }  # fmt: skip


@router.post("/trusted-certificates", status_code=201)
def add_trusted(body: CertificateBody, actor: CanTrust, db: Db) -> dict[str, Any]:
    try:
        cert = x509.load_pem_x509_certificate(body.pem.encode())
        ca = cert.extensions.get_extension_for_class(x509.BasicConstraints).value.ca
    except (ValueError, x509.ExtensionNotFound) as exc:
        raise invalid("certificate", "Paste the PEM certificate of a certificate authority."
                      ) from exc  # fmt: skip
    if not ca:
        raise invalid("not_ca", "This certificate does not belong to a certificate authority.")
    if cert.not_valid_after_utc < datetime.now(UTC):
        raise invalid("certificate_expired", "This certificate has expired.")
    row = TrustedCertificate(
        org_id=actor.org_id, name=body.name, added_by=actor.user_id,
        kind="root" if cert.subject == cert.issuer else "intermediate",
        fingerprint=cert.fingerprint(hashes.SHA256()).hex(), not_after=cert.not_valid_after_utc,
        pem=cert.public_bytes(Encoding.PEM).decode(),
    )  # fmt: skip
    db.add(row)
    db.flush()
    audit.record(db, actor, "trust.certificate_added", "certificate", row.id,
                 fingerprint=row.fingerprint, subject=cert.subject.rfc4514_string())  # fmt: skip
    return {"id": row.id, "kind": row.kind}


@router.delete("/trusted-certificates/{item_id}", status_code=204)
def remove_trusted(item_id: uuid.UUID, actor: CanTrust, db: Db) -> None:
    row = db.get(TrustedCertificate, item_id)
    if row is None or row.org_id != actor.org_id:
        raise not_found("Certificate")
    db.delete(row)
    audit.record(db, actor, "trust.certificate_removed", "certificate", row.id,
                 fingerprint=row.fingerprint)  # fmt: skip
