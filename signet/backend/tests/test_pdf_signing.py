"""Certificate signatures: several signers, page rotation, tampering, independent verification."""

from __future__ import annotations

import asyncio
import base64
import io
import re
import shutil
import subprocess
from datetime import UTC, datetime, timedelta

import pypdfium2
import pytest
from app.core.errors import AppError
from app.pdf import cms, sandbox
from cryptography import x509
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec, padding, rsa
from cryptography.hazmat.primitives.serialization import Encoding
from cryptography.x509.oid import NameOID
from tests.conftest import make_pdf


def certificate(name, issuer=None, *, ca=False, ecdsa=False, days=365, email=None):
    key = (
        ec.generate_private_key(ec.SECP256R1())
        if ecdsa
        else rsa.generate_private_key(public_exponent=65537, key_size=2048)
    )
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)])
    parent_key, parent = issuer or (key, None)
    now = datetime.now(UTC)
    builder = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(parent.subject if parent else subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(days=10))
        .not_valid_after(now + timedelta(days=days))
        .add_extension(x509.BasicConstraints(ca, None), True)
        .add_extension(
            x509.KeyUsage(not ca, not ca, False, False, False, ca, ca, False, False), True
        )
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), False)
        .add_extension(
            x509.AuthorityKeyIdentifier.from_issuer_public_key(parent_key.public_key()), False
        )
    )
    if email:
        builder = builder.add_extension(
            x509.SubjectAlternativeName([x509.RFC822Name(email)]), False
        )
    return key, builder.sign(parent_key, hashes.SHA256())


@pytest.fixture(scope="module")
def pki():
    root = certificate("Test Root", ca=True)
    return {
        "root": root,
        "alice": certificate("Alice", root),
        "bob": certificate("Bob", root, ecdsa=True),
        "seal": certificate("Acme Seal", root),
        "stranger": certificate("Stranger", certificate("Other Root", ca=True)),
    }


def raw_sign(key, data):
    if isinstance(key, rsa.RSAPrivateKey):
        return key.sign(data, padding.PKCS1v15(), hashes.SHA256())
    return key.sign(data, ec.ECDSA(hashes.SHA256()))


def sign(pdf, name, who, root, *, fields=(), final=False, new=None):
    key, cert = who
    meta, prepared = sandbox.run(
        "prepare_signature", pdf, field_name=name, signed_at=datetime.now(UTC).isoformat(),
        signer_name=None, reason=None, new_field=new, fields=list(fields), appearance=None,
        final=final, bytes_reserved=cms.RESERVED_BYTES, want_output=True,
    )  # fmt: skip
    place = cms.Placeholder(bytes.fromhex(meta["document_digest"]), meta["start"], meta["end"])
    assert cms.digest_file(prepared, place) == place.document_digest

    async def build():
        attrs = await cms.signed_attributes(cert, [root[1]], place.document_digest)
        return await cms.assemble_external(cert, [root[1]], attrs, raw_sign(key, attrs), None)

    return cms.embed(prepared, place, asyncio.run(build()))


def check(pdf, *roots):
    encoded = [base64.b64encode(r[1].public_bytes(Encoding.DER)).decode() for r in roots]
    got, _ = sandbox.run("validate", pdf, roots=encoded, intermediates=[], ocsps=[], crls=[])
    return {s["field"]: s for s in got["signatures"]}


def layout(pages):
    text = [
        {"pdf_name": f"T{p}", "type": "text", "page": p, "x": 0.1, "y": 0.2, "w": 0.4, "h": 0.05}
        for p in range(pages)
    ]
    sigs = [
        {"pdf_name": n, "type": "digital_signature", "page": 0, "x": x, "y": 0.5, "w": 0.3,
         "h": 0.08}
        for n, x in (("A", 0.1), ("B", 0.5))
    ]  # fmt: skip
    return text, sigs


def signed_by_everyone(pki, source):
    text, sigs = layout(2)
    _, pdf = sandbox.run("prepare", source, fields=text + sigs, title="t", want_output=True)
    pdf = sign(pdf, "A", pki["alice"], pki["root"], fields=[{**text[0], "value": "Álîce"}])
    pdf = sign(pdf, "B", pki["bob"], pki["root"], fields=[{**text[1], "value": "Bob"}])
    return sign(pdf, "Seal", pki["seal"], pki["root"], final=True, new={"page": 0}), text


def test_every_signature_stays_valid_and_later_changes_are_caught(pki, pdf):
    final, text = signed_by_everyone(pki, pdf)
    good = check(final, pki["root"])
    assert set(good) == {"A", "B", "Seal"}
    assert all(s["bottom_line"] and s["trusted"] for s in good.values())
    assert good["Seal"]["covers_whole_file"]

    altered = bytearray(final)
    altered[7] ^= 1
    assert not any(s["intact"] for s in check(bytes(altered), pki["root"]).values())

    _, refilled = sandbox.run(
        "fill", final, fields=[{**text[0], "value": "Mallory"}], want_output=True
    )
    after = check(refilled, pki["root"])
    assert not after["Seal"]["bottom_line"] and not after["Seal"]["changes_allowed"]


def test_an_unknown_issuer_is_intact_but_not_trusted(pki, pdf):
    _, prepared = sandbox.run("prepare", pdf, fields=layout(1)[1], title="t", want_output=True)
    signed = sign(prepared, "A", pki["stranger"], pki["root"])
    got = check(signed, pki["root"])["A"]
    assert got["intact"] and got["valid"] and not got["trusted"] and not got["bottom_line"]


@pytest.mark.skipif(not shutil.which("openssl"), reason="OpenSSL is not installed")
def test_openssl_verifies_the_signatures_without_our_code(pki, pdf, tmp_path):
    final, _ = signed_by_everyone(pki, pdf)
    (tmp_path / "ca.pem").write_bytes(pki["root"][1].public_bytes(Encoding.PEM))
    ranges = re.findall(rb"/ByteRange\s*\[\s*(\d+) (\d+) (\d+) (\d+)", final)
    assert len(ranges) == 3
    for a, b, c, d in (tuple(map(int, r)) for r in ranges):
        raw = bytes.fromhex(final[a + b + 1 : c - 1].decode())
        (tmp_path / "sig").write_bytes(raw[: int.from_bytes(raw[2:4], "big") + 4])
        (tmp_path / "data").write_bytes(final[a : a + b] + final[c : c + d])
        subprocess.run(
            ["openssl", "cms", "-verify", "-inform", "DER", "-in", tmp_path / "sig", "-content",
             tmp_path / "data", "-binary", "-CAfile", tmp_path / "ca.pem", "-purpose", "any",
             "-out", tmp_path / "out"], check=True, capture_output=True,
        )  # fmt: skip


def test_signed_uploads_are_kept_intact_and_cannot_be_edited(pki, pdf, org):
    final, _ = signed_by_everyone(pki, pdf)
    doc = org.admin.upload(final)
    assert len(doc["current_version"]["signatures"]) == 3
    got = org.admin.put(f"/documents/{doc['id']}/pages", json={"pages": [{"index": 0}]})
    assert got.json()["error"]["code"] == "pdf_signed"
    assert org.admin.get(f"/documents/{doc['id']}/versions/1/content").content == final


def test_a_signature_from_another_key_is_refused(pki):
    with pytest.raises(AppError, match="does not match"):
        cms.verify_raw(pki["alice"][1], b"data", raw_sign(pki["seal"][0], b"data"))


def test_unsuitable_certificates_are_refused(pki):
    cms.check_signing_certificate(pki["alice"][1])
    for bad in (certificate("Expired", pki["root"], days=-1), pki["root"]):
        with pytest.raises(AppError):
            cms.check_signing_certificate(bad[1])


@pytest.mark.parametrize("rotate", [0, 90, 180, 270])
@pytest.mark.parametrize("size", [(612, 792), (842, 1191), (400, 300)])
def test_values_appear_where_the_field_was_placed(rotate, size):
    """Render with an independent engine and locate the ink."""
    box = {"pdf_name": "F", "type": "text", "page": 0, "x": 0.55, "y": 0.3, "w": 0.3, "h": 0.1}
    source = make_pdf(1, "", size, rotate)
    _, prepared = sandbox.run("prepare", source, fields=[box], title="t", want_output=True)
    before = render(prepared)
    filled = {**box, "value": "HHHHHHHH", "rotate": rotate, "font_size": 40}
    _, out = sandbox.run("fill", prepared, fields=[filled], want_output=True)
    after = render(out)
    from PIL import ImageChops

    left, top, right, bottom = ImageChops.difference(before, after).getbbox()
    w, h = after.size
    assert left / w + 0.005 >= 0.55 and right / w <= 0.855
    assert top / h + 0.005 >= 0.3 and bottom / h <= 0.405
    assert right - left > bottom - top  # upright: wider than tall


def render(data):
    pdf = pypdfium2.PdfDocument(io.BytesIO(data))
    pdf.init_forms()
    return pdf[0].render(scale=1).to_pil().convert("L")


def test_characters_without_a_glyph_are_reported(pdf):
    box = {**layout(1)[0][0]}
    _, prepared = sandbox.run("prepare", pdf, fields=[box], title="t", want_output=True)
    with pytest.raises(AppError) as error:
        sandbox.run("fill", prepared, fields=[{**box, "value": "契約"}])
    assert error.value.code == "pdf_font"
