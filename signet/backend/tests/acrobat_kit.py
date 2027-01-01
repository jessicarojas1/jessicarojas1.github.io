"""Make the files for docs/ACROBAT_COMPATIBILITY.md, and check them with other programs.

SIGNET_KIT_DIR=/some/folder python -m pytest tests/acrobat_kit.py

Everything in them is made up. The signing keys are thrown away. The timestamp file needs the
internet: a public service receives a hash. If ``pdfsig`` (Poppler) is installed, it has to accept
the signatures too. That is a second, unrelated implementation, but it is not Acrobat.
"""

from __future__ import annotations

import base64
import io
import os
import shutil
import subprocess
from pathlib import Path

import pikepdf
import pytest
from app.core.config import settings
from app.services import trust
from cryptography.hazmat.primitives.serialization import (
    BestAvailableEncryption,
    Encoding,
    pkcs12,
)
from pyhanko.pdf_utils.incremental_writer import IncrementalPdfFileWriter
from pyhanko.sign import signers
from tests.conftest import make_pdf
from tests.flow import Draft, Signer, field, ok, person, work
from tests.test_journey import trust_root
from tests.test_pdf_signing import certificate, raw_sign

KIT = Path(os.environ.get("SIGNET_KIT_DIR", "var/acrobat-kit"))


def p12(pair, root) -> bytes:
    return pkcs12.serialize_key_and_certificates(
        b"k", pair[0], pair[1], [root[1]], BestAvailableEncryption(b"test-only")
    )


@pytest.fixture(scope="module")
def root():
    KIT.mkdir(parents=True, exist_ok=True)
    made = certificate("Signet test authority - only for the Acrobat test", ca=True)
    (KIT / "test-authority.cer").write_bytes(made[1].public_bytes(Encoding.DER))
    return made


@pytest.fixture(autouse=True)
def seal(root, org, tmp_path, monkeypatch):
    path = tmp_path / "seal.p12"
    path.write_bytes(p12(certificate("Example Company, organization seal", root), root))
    monkeypatch.setattr(settings, "seal_p12_path", str(path))
    monkeypatch.setattr(settings, "seal_p12_password", "test-only")
    monkeypatch.setattr(settings, "revocation_mode", "off")
    trust.seal_signer.cache_clear()
    trust_root(org, root[1])
    yield
    trust.seal_signer.cache_clear()


def result(draft: Draft, name: str, signatures: int) -> bytes:
    work()
    doc = draft.get()
    assert doc["status"] == "completed"
    path = f"/documents/{draft.id}/versions/{doc['current_version']['number']}/content"
    data = draft.owner.get(path).content
    checked = ok(draft.owner.get(f"/documents/{draft.id}/validate"))["signatures"]
    assert len(checked) == signatures and all(s["intact"] and s["trusted"] for s in checked)
    (KIT / name).write_bytes(data)
    independent(KIT / name, signatures)
    return data


def independent(path: Path, valid: int) -> None:
    if tool := shutil.which("pdfsig"):
        got = subprocess.run([tool, "-nocert", path], capture_output=True, text=True)  # noqa: S603
        print(path.name, got.stdout, sep="\n")
        assert got.stdout.count("Signature is Valid.") == valid, got.stdout


def by_certificate(draft: Draft, client, pair) -> None:
    signer = Signer.internal(client, draft)
    signer.consent()
    der = base64.b64encode(pair[1].public_bytes(Encoding.DER)).decode()
    body = signer.body(signature=None, initials=None, certificate=der)
    ready = ok(signer.call("POST", "/certificate/prepare", json=body))
    raw = raw_sign(pair[0], base64.b64decode(ready["to_be_signed"]))
    body = {"session_id": ready["session_id"], "signature": base64.b64encode(raw).decode()}
    ok(signer.call("POST", "/certificate/complete", json=body), 204)


def electronic(org, data: bytes, **patch) -> Draft:
    owner = org.user(name="Olivia Owner")
    draft = Draft(owner, data, [person(owner)], **patch)
    me = draft.by_email[owner.user.email]
    last = draft.get()["current_version"]["pages"]
    draft.set_fields([
        *(field(f"s{i}", "signature", me, page=i, y=0.2) for i in range(len(last))),
        field("name", "full_name", me, y=0.3), field("when", "date_signed", me, y=0.38),
        field("sure", "checkbox", me, y=0.46, required=False),
    ])  # fmt: skip
    draft.send()
    Signer.internal(owner, draft).done()
    return draft


def test_1_and_8_electronic_signature_and_certificate_of_completion(org):
    (KIT / "1-original.pdf").write_bytes(make_pdf())
    draft = electronic(org, make_pdf(), title="Service agreement")
    result(draft, "1-electronic-and-seal.pdf", 1)
    versions = draft.get()["versions"]
    number = next(v["number"] for v in versions if v["kind"] == "certificate")
    got = draft.owner.get(f"/documents/{draft.id}/versions/{number}/content")
    (KIT / "8-certificate-of-completion.pdf").write_bytes(got.content)
    independent(KIT / "8-certificate-of-completion.pdf", 1)


def test_2_and_4_two_certificates_and_a_changed_copy(org, root):
    a, b = org.user(name="Alice"), org.user(name="Bob")
    draft = Draft(a, make_pdf(), [person(a, 1), person(b, 2)], title="Two certificates")
    draft.set_fields([field("a", "digital_signature", draft.by_email[a.user.email], y=0.2),
                      field("b", "digital_signature", draft.by_email[b.user.email], y=0.4)])  # fmt: skip
    draft.send()
    by_certificate(draft, a, certificate("Alice Example", root))
    by_certificate(draft, b, certificate("Bob Example", root))
    data = bytearray(result(draft, "2-two-certificates-and-seal.pdf", 3))
    at = data.index(b"/MediaBox") + len(b"/MediaBox [ ")  # inside what everybody signed
    at = next(i for i in range(at, at + 40) if chr(data[i]) in "123456789")
    data[at] = data[at] - 1 if data[at] > ord("1") else ord("2")
    (KIT / "4-changed-after-signing.pdf").write_bytes(data)
    independent(KIT / "4-changed-after-signing.pdf", 0)


def test_6_document_that_arrives_signed(org, root):
    outside = certificate("Partner Company", root)
    signer = signers.SimpleSigner.load_pkcs12_data(p12(outside, root), [], b"test-only")
    writer = IncrementalPdfFileWriter(io.BytesIO(make_pdf()))
    meta = signers.PdfSignatureMetadata(field_name="Partner")
    data = signers.sign_pdf(writer, meta, signer=signer).getvalue()
    me = org.user(name="Alice")
    draft = Draft(me, data, [person(me)], title="Arrived signed")
    draft.set_fields([field("a", "digital_signature", draft.by_email[me.user.email], y=0.3)])
    draft.send()
    by_certificate(draft, me, certificate("Alice Example", root))
    result(draft, "6-arrived-signed.pdf", 3)


def test_7_turned_and_mixed_pages(org):
    merged, out = pikepdf.new(), io.BytesIO()
    for size, turn in (((595, 842), 0), ((612, 792), 90), ((842, 1191), 270), ((612, 792), 180)):
        page = pikepdf.open(io.BytesIO(make_pdf(1, f"Turned by {turn} degrees,", size=size)))
        page.pages[0].rotate(turn, relative=False)
        merged.pages.extend(page.pages)
    merged.save(out)
    (KIT / "7-original.pdf").write_bytes(out.getvalue())
    result(electronic(org, out.getvalue(), title="Mixed pages"), "7-mixed-pages.pdf", 1)


def test_9_timestamp(org, monkeypatch):
    monkeypatch.setattr(settings, "tsa_url", "http://timestamp.digicert.com")
    draft = electronic(org, make_pdf(), title="With a timestamp")
    result(draft, "9-with-timestamp.pdf", 1)
