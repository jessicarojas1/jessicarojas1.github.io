"""Build CMS signatures from a digest. This module never parses a PDF.

The sandbox returns a document digest and the byte range reserved for the signature. Here the
digest is signed and the hex-encoded CMS object is written into that range.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import UTC, datetime

from asn1crypto import cms as asn1_cms
from asn1crypto import x509 as asn1_x509
from cryptography import x509
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec, padding, rsa
from pyhanko.sign.ades.api import CAdESSignedAttrSpec
from pyhanko.sign.signers.pdf_cms import (
    ExternalSigner,
    PdfCMSSignedAttributes,
    Signer,
)
from pyhanko.sign.timestamps import TimeStamper
from pyhanko_certvalidator.registry import SimpleCertificateStore

from app.core.errors import AppError

RESERVED_BYTES = 32768


@dataclass(frozen=True)
class Placeholder:
    document_digest: bytes
    start: int
    end: int


def to_asn1(cert: x509.Certificate) -> asn1_x509.Certificate:
    from cryptography.hazmat.primitives.serialization import Encoding

    return asn1_x509.Certificate.load(cert.public_bytes(Encoding.DER))


def store_of(certs: list[x509.Certificate]) -> SimpleCertificateStore:
    store = SimpleCertificateStore()
    store.register_multiple([to_asn1(c) for c in certs])
    return store


def embed(pdf: bytes, place: Placeholder, content: asn1_cms.ContentInfo) -> bytes:
    hexed = content.dump().hex().encode()
    room = place.end - place.start - 2  # the range includes the < and > delimiters
    if len(hexed) > room:
        raise AppError(500, "signature_too_large", "The signature did not fit the reserved space.")
    if pdf[place.start : place.start + 1] != b"<" or pdf[place.end - 1 : place.end] != b">":
        raise AppError(500, "signature_placeholder", "The signature placeholder is not valid.")
    return pdf[: place.start + 1] + hexed.ljust(room, b"0") + pdf[place.end - 1 :]


async def sign_digest(
    signer: Signer, digest: bytes, timestamper: TimeStamper | None
) -> asn1_cms.ContentInfo:
    return await signer.async_sign(
        digest, "sha256", use_pades=True, timestamper=timestamper,
        signed_attr_settings=PdfCMSSignedAttributes(cades_signed_attrs=CAdESSignedAttrSpec()),
    )  # fmt: skip


async def signed_attributes(
    cert: x509.Certificate, chain: list[x509.Certificate], digest: bytes
) -> bytes:
    """DER of the attributes an external key has to sign."""
    signer = ExternalSigner(to_asn1(cert), store_of([cert, *chain]))
    attrs = await signer.signed_attrs(
        digest, "sha256", use_pades=True,
        attr_settings=PdfCMSSignedAttributes(cades_signed_attrs=CAdESSignedAttrSpec()),
    )  # fmt: skip
    return attrs.dump()


def verify_raw(cert: x509.Certificate, data: bytes, signature: bytes) -> None:
    """Check the returned signature before it goes anywhere near the document."""
    key = cert.public_key()
    try:
        if isinstance(key, rsa.RSAPublicKey):
            key.verify(signature, data, padding.PKCS1v15(), hashes.SHA256())
        elif isinstance(key, ec.EllipticCurvePublicKey):
            key.verify(signature, data, ec.ECDSA(hashes.SHA256()))
        else:
            raise AppError(422, "key_type", "Only RSA and ECDSA certificates are supported.")
    except InvalidSignature as exc:
        raise AppError(
            422, "signature_invalid", "The signature does not match the certificate."
        ) from exc


async def assemble_external(
    cert: x509.Certificate,
    chain: list[x509.Certificate],
    attrs_der: bytes,
    signature: bytes,
    timestamper: TimeStamper | None,
) -> asn1_cms.ContentInfo:
    verify_raw(cert, attrs_der, signature)
    signer = ExternalSigner(
        to_asn1(cert), store_of([cert, *chain]), signature_value=signature, embed_roots=False
    )
    return await signer.async_sign_prescribed_attributes(
        "sha256", asn1_cms.CMSAttributes.load(attrs_der), timestamper=timestamper
    )


def digest_file(pdf: bytes, place: Placeholder) -> bytes:
    """Recompute the byte-range digest, to check a stored placeholder is unchanged."""
    h = hashlib.sha256()
    h.update(pdf[: place.start])
    h.update(pdf[place.end :])
    return h.digest()


def check_signing_certificate(cert: x509.Certificate, now: datetime | None = None) -> None:
    now = now or datetime.now(UTC)
    if now < cert.not_valid_before_utc or now > cert.not_valid_after_utc:
        raise AppError(422, "certificate_expired", "This certificate is expired or not yet valid.")
    key = cert.public_key()
    if isinstance(key, rsa.RSAPublicKey) and key.key_size < 2048:
        raise AppError(422, "key_size", "RSA keys must be at least 2048 bits.")
    try:
        usage = cert.extensions.get_extension_for_class(x509.KeyUsage).value
    except x509.ExtensionNotFound:
        return
    if not (usage.digital_signature or usage.content_commitment):
        raise AppError(422, "key_usage", "This certificate is not allowed to create signatures.")
