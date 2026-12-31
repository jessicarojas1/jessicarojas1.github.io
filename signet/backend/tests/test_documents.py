"""Uploads, hostile PDFs, page operations, fields, ranges and signature images."""

from __future__ import annotations

import base64
import io

import pikepdf
import pytest
from pikepdf import Array, Dictionary, Name, String
from PIL import Image, ImageDraw
from tests.conftest import make_pdf


def rewrite(data: bytes, change) -> bytes:
    with pikepdf.open(io.BytesIO(data)) as pdf:
        change(pdf)
        out = io.BytesIO()
        pdf.save(out)
        return out.getvalue()


def field(**kw):
    base = {"key": "Name", "type": "text", "page": 0, "x": 0.1, "y": 0.1, "w": 0.3, "h": 0.04}
    return {**base, **kw}


def test_upload_keeps_the_original_bytes(org, pdf):
    user = org.user()
    doc = user.upload(pdf, name="../../etc/Vendor contract.pdf")
    assert doc["title"] == "Vendor contract" and doc["status"] == "draft"
    got = user.get(f"/documents/{doc['id']}/versions/1/content?download=true")
    assert got.content == pdf
    assert "attachment" in got.headers["content-disposition"]


def test_byte_ranges(org, pdf):
    user = org.user()
    path = f"/documents/{user.upload(pdf)['id']}/versions/1/content"
    got = user.get(path, headers={"Range": "bytes=10-19"})
    assert got.status_code == 206 and got.content == pdf[10:20]
    assert got.headers["content-range"] == f"bytes 10-19/{len(pdf)}"
    assert user.get(path, headers={"Range": "bytes=-5"}).content == pdf[-5:]
    assert user.get(path, headers={"Range": "bytes=999999999-"}).content == pdf


@pytest.mark.parametrize("data, code", [
    (b"", "empty_file"),
    (b"<html>not a pdf</html>", "pdf_malformed"),
    (b"%PDF-1.7\n" + b"garbage" * 200, "pdf_malformed"),
])  # fmt: skip
def test_bad_files_get_an_actionable_error(org, data, code):
    assert org.admin.upload(data, expect=422)["code"] == code


def javascript(pdf):
    pdf.Root.OpenAction = Dictionary(S=Name.JavaScript, JS=String("app.alert(1)"))


def launch(pdf):
    link = Dictionary(Type=Name.Annot, Subtype=Name.Link, Rect=Array([0, 0, 9, 9]),
                      A=Dictionary(S=Name.Launch, F=String("cmd.exe")))  # fmt: skip
    pdf.pages[0].obj["/Annots"] = Array([pdf.make_indirect(link)])


def chained(pdf):
    nested = Dictionary(S=Name.JavaScript, JS=String("x"))
    first = Dictionary(S=Name.GoTo, D=Array([pdf.pages[0].obj, Name.Fit]), Next=nested)
    pdf.Root.OpenAction = first


def page_event(pdf):
    pdf.pages[0].obj["/AA"] = Dictionary(O=Dictionary(S=Name.JavaScript, JS=String("x")))


def embedded(pdf):
    pdf.attachments["evil.exe"] = b"MZ"


def named_script(pdf):
    entry = pdf.make_indirect(Dictionary(S=Name.JavaScript, JS=String("x")))
    pdf.Root["/Names"] = Dictionary(JavaScript=Dictionary(Names=Array([String("a"), entry])))


ACTIVE = [javascript, launch, chained, page_event, embedded, named_script]


@pytest.mark.parametrize("change", ACTIVE)
def test_active_content_is_refused_or_removed_on_request(org, pdf, change):
    bad = rewrite(pdf, change)
    assert org.admin.upload(bad, expect=422)["code"] == "pdf_active_content"
    doc = org.admin.upload(bad, remove_active_content="true")
    assert "Removed" in doc["current_version"]["note"]
    clean = org.admin.get(f"/documents/{doc['id']}/versions/1/content").content
    again = org.admin.upload(clean)
    assert again["current_version"]["note"] is None


def test_password_protected_files(org, pdf):
    def lock(user, owner):
        out = io.BytesIO()
        with pikepdf.open(io.BytesIO(pdf)) as p:
            p.save(out, encryption=pikepdf.Encryption(user=user, owner=owner))
        return out.getvalue()

    locked = lock("open", "own")
    assert org.admin.upload(locked, expect=422)["code"] == "pdf_password"
    assert org.admin.upload(locked, expect=422, password="nope")["code"] == "pdf_password"
    assert org.admin.upload(locked, expect=422, password="open")["code"] == "pdf_restricted"
    assert org.admin.upload(lock("", "own"), expect=422)["code"] == "pdf_restricted"
    doc = org.admin.upload(locked, password="own")
    assert doc["current_version"]["note"] == "Removed password protection"


def test_merge_split_reorder_and_rotate(org):
    files = [("files", (f"{n}.pdf", make_pdf(2, n), "application/pdf")) for n in ("one", "two")]
    got = org.admin.post("/documents", files=files, data={"merge": "true"}).json()["items"]
    assert len(got) == 1 and len(got[0]["current_version"]["pages"]) == 4
    doc = got[0]["id"]
    layout = [field(key=k, page=p) for k, p in (("keep", 3), ("turned", 1), ("gone", 0))]
    org.admin.put(f"/documents/{doc}/fields", json=layout)
    pages = {"pages": [{"index": 3}, {"index": 1, "rotate": 90}]}
    after = org.admin.put(f"/documents/{doc}/pages", json=pages).json()
    assert [p["rotate"] for p in after["current_version"]["pages"]] == [0, 90]
    assert [(f["key"], f["page"]) for f in after["fields"]] == [("keep", 0)]
    assert [v["kind"] for v in after["versions"]] == ["original", "edited"]
    split = org.admin.post(f"/documents/{doc}/extract", json={"pages": [{"index": 0}]})
    assert split.status_code == 201 and len(split.json()["current_version"]["pages"]) == 1
    for bad in ([{"index": 9}], [{"index": 0}, {"index": 0}], []):
        got = org.admin.put(f"/documents/{doc}/pages", json={"pages": bad})
        assert got.status_code == 422


def test_existing_form_fields_are_detected(org, pdf):
    from reportlab.pdfgen.canvas import Canvas

    buf = io.BytesIO()
    c = Canvas(buf, pagesize=(612, 792))
    c.acroForm.textfield(name="full_name", x=100, y=600, width=200, height=20)
    c.acroForm.checkbox(name="agree", x=100, y=500, size=20)
    c.showPage()
    c.save()
    found = {f["source_name"]: f for f in org.admin.upload(buf.getvalue())["form_fields"]}
    assert found["full_name"]["type"] == "text" and found["agree"]["type"] == "checkbox"
    assert abs(found["full_name"]["x"] - 100 / 612) < 0.01
    assert abs(found["full_name"]["y"] - (792 - 620) / 792) < 0.01


@pytest.mark.parametrize("bad, code", [
    ({"page": 7}, "field_page"), ({"x": 0.9}, "field_bounds"), ({"w": 0}, "field_bounds"),
    ({"type": "nonsense"}, "field_type"), ({"type": "dropdown"}, "field_options"),
    ({"config": {"pattern": "(a+)+$"}}, "field_pattern"),
    ({"config": {"pattern": "("}}, "field_pattern"),
    ({"recipient_id": "00000000-0000-0000-0000-000000000000"}, "field_recipient"),
])  # fmt: skip
def test_field_layout_is_checked_on_the_server(org, pdf, bad, code):
    doc = org.admin.upload(pdf)["id"]
    got = org.admin.put(f"/documents/{doc}/fields", json=[field(**bad)])
    assert got.status_code == 422 and got.json()["error"]["code"] == code


def test_field_ids_survive_autosave(org, pdf):
    doc = org.admin.upload(pdf)["id"]
    first = org.admin.put(f"/documents/{doc}/fields", json=[field(), field(key="B", y=0.5)]).json()
    first[0]["x"] = 0.2
    second = org.admin.put(f"/documents/{doc}/fields", json=[first[0]]).json()
    assert [f["id"] for f in second] == [first[0]["id"]] and second[0]["x"] == 0.2


def test_deleting_a_draft_destroys_content_and_keeps_history(org, pdf):
    doc = org.admin.upload(pdf)["id"]
    hold = org.admin.post("/admin/holds", json={"document_id": doc, "reason": "case 12"}).json()
    assert org.admin.delete(f"/documents/{doc}").json()["error"]["code"] == "legal_hold"
    org.admin.post(f"/admin/holds/{hold['id']}/release")
    assert org.admin.delete(f"/documents/{doc}").status_code == 204
    assert org.admin.get(f"/documents/{doc}/versions/1/content").status_code == 410
    log = org.admin.get(f"/admin/audit?target_id={doc}").json()["items"]
    assert log[0]["action"] == "document.deleted" and log[-1]["action"] == "document.created"


def png(draw=True):
    img = Image.new("RGBA", (300, 100), (0, 0, 0, 0))
    if draw:
        ImageDraw.Draw(img).line((10, 80, 290, 20), fill=(0, 0, 90, 255), width=5)
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return base64.b64encode(buf.getvalue()).decode()


def test_signature_profiles_belong_to_one_person(org):
    a, b = org.user(), org.user()
    body = {"kind": "signature", "method": "drawn", "image": png()}
    saved = a.post("/me/signatures", json=body).json()
    assert len(saved) == 1 and saved[0]["is_default"]
    assert b.get("/me/signatures").json() == []
    assert b.delete(f"/me/signatures/{saved[0]['id']}").status_code == 404
    blank = a.post("/me/signatures", json={**body, "image": png(draw=False)})
    assert blank.json()["error"]["code"] == "image_blank"
    svg = base64.b64encode(b"<svg onload='x'/>").decode()
    refused = a.post("/me/signatures", json={**body, "image": svg})
    assert refused.json()["error"]["code"] == "image_type"


@pytest.mark.parametrize("logo, ok", [
    ("https://example.com/logo.png", True), ("data:image/png;base64,iVBORw0KGgo=", True),
    ("javascript:alert(1)", False), ("data:text/html;base64,PHNjcmlwdD4=", False),
    ('https://x.com/"onerror="x', False),
])  # fmt: skip
def test_branding_rejects_unsafe_logo_urls(org, logo, ok):
    got = org.admin.patch("/admin/settings", json={"branding": {"logo_url": logo}})
    assert got.status_code == (200 if ok else 422)


def test_security_headers_and_error_shape(org):
    got = org.admin.get("/documents/not-a-uuid")
    assert got.status_code == 422 and set(got.json()["error"]) == {
        "code", "message", "details", "correlation_id"}  # fmt: skip
    csp = got.headers["content-security-policy"]
    assert "'unsafe-inline'" not in csp and "frame-ancestors 'none'" in csp
    assert got.headers["cache-control"] == "no-store"
