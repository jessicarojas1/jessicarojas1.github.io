"""The organization seal, trusted timestamps, and checks on signing certificates."""

from __future__ import annotations

import asyncio
import base64
import logging
import uuid
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from asn1crypto import core as asn1_core
from asn1crypto import crl as asn1_crl
from asn1crypto import ocsp as asn1_ocsp
from asn1crypto import tsp
from cryptography import x509
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.serialization import Encoding
from cryptography.x509 import ocsp
from cryptography.x509.oid import AuthorityInformationAccessOID
from pyhanko.sign.signers.pdf_cms import Signer, SimpleSigner
from pyhanko.sign.timestamps import TimeStamper
from pyhanko_certvalidator import CertificateValidator, ValidationContext
from pyhanko_certvalidator.errors import PathError, RevokedError, ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core import outbound
from app.core.config import settings
from app.core.errors import AppError, invalid
from app.models import TrustedCertificate
from app.pdf import cms, sandbox

log = logging.getLogger("signet.trust")


class GuardedTimeStamper(TimeStamper):
    """RFC 3161 client that uses the outbound guard."""

    async def async_request_tsa_response(self, req: tsp.TimeStampReq) -> tsp.TimeStampResp:
        got = await asyncio.to_thread(
            outbound.request, "POST", settings.tsa_url, trusted=True, schemes=("https", "http"),
            content=req.dump(), headers={"Content-Type": "application/timestamp-query"},
        )  # fmt: skip
        if got.status_code != 200:
            raise AppError(502, "timestamp_failed", "The timestamp service did not respond.")
        return tsp.TimeStampResp.load(got.content)


def timestamper() -> TimeStamper | None:
    return GuardedTimeStamper() if settings.tsa_url else None


class KeyVaultSigner(Signer):
    """Signs with a key that never leaves Azure Key Vault (or a managed HSM)."""

    def __init__(self, chain: list[x509.Certificate]):
        super().__init__(signing_cert=cms.to_asn1(chain[0]), cert_registry=cms.store_of(chain))

    async def async_sign_raw(
        self, data: bytes, digest_algorithm: str, dry_run: bool = False
    ) -> bytes:
        if dry_run:
            return bytes(512)
        import hashlib

        from azure.identity import DefaultAzureCredential
        from azure.keyvault.keys import KeyClient
        from azure.keyvault.keys.crypto import SignatureAlgorithm

        credential = DefaultAzureCredential(authority=settings.azure_authority_host)
        client = KeyClient(settings.seal_keyvault_url, credential)
        crypto = client.get_cryptography_client(settings.seal_keyvault_key)
        digest = hashlib.sha256(data).digest()
        got = await asyncio.to_thread(crypto.sign, SignatureAlgorithm.rs256, digest)
        return got.signature


@lru_cache(maxsize=1)
def seal_signer() -> Signer | None:
    """The organization's own certificate. It never stands for an individual signer."""
    if settings.seal_p12_path:
        signer = SimpleSigner.load_pkcs12(
            settings.seal_p12_path, passphrase=settings.seal_p12_password.encode() or None
        )
        if signer is None:
            raise RuntimeError("The seal certificate file cannot be opened. Check its password.")
        return signer
    if settings.seal_keyvault_url:
        pem = Path(settings.seal_cert_path).read_bytes()
        return KeyVaultSigner(x509.load_pem_x509_certificates(pem))
    return None


def apply_seal(pdf: bytes, reason: str, signed_at: str) -> bytes:
    """Lock the document with the organization seal. Returns the input when none is set up."""
    signer = seal_signer()
    if signer is None:
        return pdf
    meta, prepared = sandbox.run(
        "prepare_signature", pdf, field_name=f"Seal_{uuid.uuid4().hex[:8]}", signed_at=signed_at,
        signer_name=None, reason=reason, new_field={"page": 0}, fields=[], appearance=None,
        final=True, bytes_reserved=cms.RESERVED_BYTES, want_output=True,
    )  # fmt: skip
    assert prepared is not None
    place = cms.Placeholder(bytes.fromhex(meta["document_digest"]), meta["start"], meta["end"])
    content = asyncio.run(cms.sign_digest(signer, place.document_digest, timestamper()))
    return cms.embed(prepared, place, content)


# ------------------------------------------------------------------ trusted certificates


def der64(cert: x509.Certificate) -> str:
    return base64.b64encode(cert.public_bytes(Encoding.DER)).decode()


def addresses(cert: x509.Certificate) -> list[str]:
    """Email addresses and user principal names in the certificate, in lower case."""
    out = [str(a.value) for a in cert.subject.get_attributes_for_oid(x509.NameOID.EMAIL_ADDRESS)]
    try:
        san = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    except x509.ExtensionNotFound:
        return [a.lower() for a in out]
    out += san.get_values_for_type(x509.RFC822Name)
    for other in san.get_values_for_type(x509.OtherName):
        if other.type_id.dotted_string == "1.3.6.1.4.1.311.20.2.3":  # user principal name
            out.append(str(asn1_core.UTF8String.load(other.value).native))
    return [a.lower() for a in out]


def anchors(db: Session, org_id: uuid.UUID) -> tuple[list[x509.Certificate], ...]:
    rows = db.scalars(select(TrustedCertificate).where(TrustedCertificate.org_id == org_id)).all()

    def pick(kind: str) -> list[x509.Certificate]:
        return [x509.load_pem_x509_certificate(r.pem.encode()) for r in rows if r.kind == kind]

    return pick("root"), pick("intermediate")


@dataclass
class Evidence:
    """Validation material embedded with the signature, so it can be checked years later."""

    certs: list[str] = field(default_factory=list)
    ocsps: list[str] = field(default_factory=list)
    crls: list[str] = field(default_factory=list)


def check_signer(
    db: Session, org_id: uuid.UUID, cert: x509.Certificate, chain: list[x509.Certificate]
) -> Evidence:
    """Accept only a valid, unrevoked certificate that leads to a trusted root."""
    cms.check_signing_certificate(cert)
    roots, intermediates = anchors(db, org_id)
    if not roots:
        raise invalid("no_trust", "No trusted certificate authority is set up. Ask a security "
                                  "administrator to add yours.")  # fmt: skip
    others = [*chain, *intermediates]
    context = {
        "trust_roots": [cms.to_asn1(c) for c in roots],
        "other_certs": [cms.to_asn1(c) for c in others], "allow_fetching": False,
    }  # fmt: skip

    def path(**extra: Any) -> Any:
        validator = CertificateValidator(
            cms.to_asn1(cert), validation_context=ValidationContext(**context, **extra)
        )
        return asyncio.run(validator.async_validate_path())

    try:
        found = path(revocation_mode="soft-fail")
    except (PathError, ValidationError) as exc:
        raise invalid(
            "certificate_untrusted", "This certificate does not lead to a trusted authority."
        ) from exc
    certs = [x509.load_der_x509_certificate(c.dump()) for c in found]
    out = Evidence(certs=[der64(c) for c in certs])
    if settings.revocation_mode == "off":
        return out
    # The path is verified first, so only addresses issued by a trusted authority are contacted.
    for child, parent in zip(certs[1:], certs[:-1], strict=True):
        _collect(child, parent, out)
    try:
        path(
            revocation_mode=f"{settings.revocation_mode}-fail",
            ocsps=[asn1_ocsp.OCSPResponse.load(base64.b64decode(o)) for o in out.ocsps],
            crls=[asn1_crl.CertificateList.load(base64.b64decode(c)) for c in out.crls],
        )
    except RevokedError as exc:
        raise invalid("certificate_revoked", "This certificate has been revoked.") from exc
    except (PathError, ValidationError) as exc:
        raise invalid(
            "revocation_unknown", "The revocation status of this certificate is not available."
        ) from exc
    return out


def _collect(child: x509.Certificate, parent: x509.Certificate, out: Evidence) -> None:
    def fetch(method: str, url: str, **kw: Any) -> bytes | None:
        try:
            # The addresses come from certificates, so private hosts need the operator's consent.
            host = (urlsplit(url).hostname or "").lower()
            internal = host in settings.internal_pki_hosts.lower().replace(" ", "").split(",")
            got = outbound.request(method, url, trusted=internal, schemes=("https", "http"),
                                   timeout=10, **kw)  # fmt: skip
        except Exception as exc:  # any failure means unknown; the mode decides what follows
            log.warning("revocation source unavailable", extra={"error": type(exc).__name__})
            return None
        return got.content if got.status_code == 200 else None

    try:
        aia = child.extensions.get_extension_for_class(x509.AuthorityInformationAccess).value
        urls = [a.access_location.value for a in aia
                if a.access_method == AuthorityInformationAccessOID.OCSP]  # fmt: skip
    except x509.ExtensionNotFound:
        urls = []
    if urls:
        query = ocsp.OCSPRequestBuilder().add_certificate(child, parent, hashes.SHA1()).build()
        body = fetch("POST", urls[0], content=query.public_bytes(Encoding.DER),
                     headers={"Content-Type": "application/ocsp-request"})  # fmt: skip
        if body and _parses(ocsp.load_der_ocsp_response, body):
            out.ocsps.append(base64.b64encode(body).decode())
            return
    try:
        points = child.extensions.get_extension_for_class(x509.CRLDistributionPoints).value
    except x509.ExtensionNotFound:
        return
    for name in (n for p in points for n in p.full_name or []):
        if isinstance(name, x509.UniformResourceIdentifier) and name.value.startswith("http"):
            body = fetch("GET", name.value)
            if body and _parses(x509.load_der_x509_crl, body):
                out.crls.append(base64.b64encode(body).decode())
                return


def _parses(load: Any, body: bytes) -> bool:
    try:
        load(body)
    except ValueError:
        return False
    return True


def validate_pdf(db: Session, org_id: uuid.UUID, pdf: bytes) -> dict[str, Any]:
    roots, intermediates = anchors(db, org_id)
    result, _ = sandbox.run(
        "validate", pdf, roots=[der64(c) for c in roots],
        intermediates=[der64(c) for c in intermediates], ocsps=[], crls=[],
    )  # fmt: skip
    return result
