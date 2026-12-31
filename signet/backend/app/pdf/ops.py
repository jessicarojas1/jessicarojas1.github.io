"""PDF operations that run inside the sandbox process.

Every function takes a scratch directory and JSON-safe arguments and returns JSON-safe data.
Nothing here receives a private key, a credential or network access.
"""

from __future__ import annotations

import asyncio
import base64
import io
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pikepdf
from asn1crypto import crl as asn1_crl
from asn1crypto import ocsp as asn1_ocsp
from asn1crypto import x509 as asn1_x509
from pikepdf import Array, Dictionary, Name, String
from pyhanko.pdf_utils import generic
from pyhanko.pdf_utils.incremental_writer import IncrementalPdfFileWriter
from pyhanko.pdf_utils.reader import PdfFileReader
from pyhanko.sign import fields as sig_fields
from pyhanko.sign.diff_analysis import ModificationLevel
from pyhanko.sign.signers.cms_embedder import (
    PdfCMSEmbedder,
    SigIOSetup,
    SigMDPSetup,
    SigObjSetup,
)
from pyhanko.sign.signers.pdf_byterange import BuildProps, SignatureObject
from pyhanko.sign.validation import async_validate_pdf_signature
from pyhanko.sign.validation.dss import DocumentSecurityStore
from pyhanko_certvalidator import ValidationContext

from .geometry import APPEARANCE_MATRIX, Box, display_size, from_user_rect, to_user_rect
from .render import appearance_pdf, check_glyphs

ACTIVE_ACTIONS = {
    "/JavaScript", "/Launch", "/SubmitForm", "/ImportData", "/RichMediaExecute", "/Rendition",
    "/Movie", "/Sound", "/GoToE",
}  # fmt: skip
ACTIVE_ANNOTS = {"/RichMedia", "/Movie", "/Screen", "/3D", "/FileAttachment", "/Sound"}


class PdfProblem(Exception):
    """A problem with the document that the user can act on."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code, self.message = code, message


def _open(path: Path, password: str = "") -> pikepdf.Pdf:
    try:
        return pikepdf.open(path, password=password)
    except pikepdf.PasswordError as exc:
        raise PdfProblem(
            "pdf_password", "This PDF is password protected. Enter its password to upload it."
        ) from exc
    except pikepdf.PdfError as exc:
        raise PdfProblem(
            "pdf_malformed", "This file is damaged or is not a valid PDF. Re-export it and retry."
        ) from exc


def _crop(page: pikepdf.Page) -> tuple[Box, int]:
    raw = [float(v) for v in page.cropbox]
    media = [float(v) for v in page.mediabox]
    crop = (
        max(min(raw[0], raw[2]), min(media[0], media[2])),
        max(min(raw[1], raw[3]), min(media[1], media[3])),
        min(max(raw[0], raw[2]), max(media[0], media[2])),
        min(max(raw[1], raw[3]), max(media[1], media[3])),
    )
    if crop[2] - crop[0] < 1 or crop[3] - crop[1] < 1:
        raise PdfProblem("pdf_page_size", "A page in this PDF has no visible area.")
    node: Any = page.obj
    rotate = 0
    for _ in range(64):  # /Rotate is inheritable
        if "/Rotate" in node:
            rotate = int(node["/Rotate"]) % 360
            break
        if "/Parent" not in node:
            break
        node = node["/Parent"]
    return crop, rotate if rotate in (0, 90, 180, 270) else 0


def _is_dict(obj: Any) -> bool:
    return isinstance(obj, (pikepdf.Dictionary, pikepdf.Stream))


def _find_active(pdf: pikepdf.Pdf, remove: bool = False) -> list[str]:
    found: set[str] = set()

    def bad_action(value: Any) -> bool:
        return _is_dict(value) and str(value.get("/S", "")) in ACTIVE_ACTIONS

    def visit(obj: Any, depth: int) -> None:
        if depth > 40:
            return
        if isinstance(obj, pikepdf.Array):
            for item in list(obj):
                if not getattr(item, "is_indirect", False):
                    visit(item, depth + 1)
            return
        if not _is_dict(obj):
            return
        if bad_action(obj):
            found.add(str(obj["/S"])[1:])
        for key in ("/OpenAction", "/A", "/Next"):
            value = obj.get(key)
            if bad_action(value):
                found.add(str(value["/S"])[1:])
                if remove:
                    del obj[key]
        if "/AA" in obj:
            found.add("AdditionalActions")
            if remove:
                del obj["/AA"]
        for key in ("/EmbeddedFiles", "/JavaScript"):
            if key in obj and (key != "/JavaScript" or not bad_action(obj)):
                found.add(key[1:])
                if remove:
                    del obj[key]
        if "/EF" in obj:  # a file specification with contents, wherever it hangs
            found.add("EmbeddedFiles")
            if remove:
                del obj["/EF"]
        if "/XFA" in obj:
            found.add("XFA")
            if remove:
                del obj["/XFA"]
        if "/Annots" in obj and isinstance(obj["/Annots"], pikepdf.Array):
            keep = []
            for annot in obj["/Annots"]:
                sub = str(annot.get("/Subtype", "")) if _is_dict(annot) else ""
                if sub in ACTIVE_ANNOTS:
                    found.add(sub[1:])
                else:
                    keep.append(annot)
            if remove and len(keep) != len(obj["/Annots"]):
                obj["/Annots"] = Array(keep)
        for key in list(obj.keys()):
            value = obj.get(key)
            if value is not None and not getattr(value, "is_indirect", False):
                visit(value, depth + 1)

    for obj in pdf.objects:
        visit(obj, 0)
    return sorted(found)


def _signature_info(path: Path) -> list[dict[str, Any]]:
    out = []
    with path.open("rb") as fh:
        reader = PdfFileReader(fh, strict=False)
        for sig in reader.embedded_signatures:
            perm = sig.docmdp_level
            out.append(
                {
                    "field": sig.field_name,
                    "timestamp_only": str(sig.sig_object_type) == "/DocTimeStamp",
                    "docmdp": perm.value if perm is not None else None,
                }
            )
    return out


def _walk_fields(pdf: pikepdf.Pdf) -> list[tuple[str, Any, Any]]:
    """Return (full name, field dictionary, widget) for every terminal field widget."""
    out: list[tuple[str, Any, Any]] = []
    form = pdf.Root.get("/AcroForm")
    if form is None:
        return out

    def walk(node: Any, prefix: str, depth: int) -> None:
        if depth > 32 or not _is_dict(node):
            return
        name = str(node["/T"]) if "/T" in node else ""
        full = f"{prefix}.{name}" if prefix and name else (name or prefix)
        kids = list(node.get("/Kids", []))
        if any("/T" in k for k in kids if _is_dict(k)):
            for kid in kids:
                walk(kid, full, depth + 1)
        elif kids:
            out.extend((full, node, kid) for kid in kids)
        else:
            out.append((full, node, node))

    for item in form.get("/Fields", []):
        walk(item, "", 0)
    return out


def _inherited(node: Any, key: str) -> Any:
    for _ in range(32):
        if key in node:
            return node[key]
        if "/Parent" not in node:
            return None
        node = node["/Parent"]
    return None


def _form_fields(pdf: pikepdf.Pdf) -> list[dict[str, Any]]:
    pages: dict[tuple[int, int], int] = {}
    boxes = []
    for i, page in enumerate(pdf.pages):
        boxes.append(_crop(page))
        for annot in page.obj.get("/Annots", []):
            if getattr(annot, "is_indirect", False):
                pages[annot.objgen] = i
    out = []
    for name, node, widget in _walk_fields(pdf):
        page = pages.get(widget.objgen)
        if page is None or "/Rect" not in widget:
            continue
        ft, flags = str(_inherited(node, "/FT") or ""), int(_inherited(node, "/Ff") or 0)
        kind, options = "text", None
        if ft == "/Btn":
            if flags & (1 << 16):
                continue  # push buttons only trigger actions
            kind = "radio" if flags & (1 << 15) else "checkbox"
        elif ft == "/Ch":
            kind = "dropdown"
            options = [
                str(o[0]) if isinstance(o, pikepdf.Array) else str(o)
                for o in (_inherited(node, "/Opt") or [])
            ]
        elif ft == "/Sig":
            kind = "digital_signature"
        elif flags & (1 << 12):
            kind = "multiline"
        rect = tuple(float(v) for v in widget["/Rect"])
        x, y, w, h = from_user_rect(*boxes[page], rect)  # type: ignore[arg-type]
        if w <= 0 or h <= 0:
            continue
        out.append(
            {
                "source_name": name, "type": kind, "page": page, "options": options,
                "x": x, "y": y, "w": w, "h": h, "required": bool(flags & 2),
                "max_length": int(_inherited(node, "/MaxLen") or 0) or None,
                "tooltip": str(node.get("/TU", "")) or None,
                "filled": ft == "/Sig" and "/V" in node,
            }
        )  # fmt: skip
    return out


def inspect(
    d: Path, *, password: str = "", remove_active: bool = False, max_pages: int = 5000
) -> dict[str, Any]:
    """Examine an upload. Writes ``out.pdf`` only when the bytes had to change."""
    src = d / "in.pdf"
    head = src.open("rb").read(1024)
    if b"%PDF-" not in head:
        raise PdfProblem("pdf_malformed", "This file is not a PDF.")
    changed: list[str] = []
    with _open(src, password) as pdf:
        encrypted = pdf.is_encrypted
        if len(pdf.pages) == 0:
            raise PdfProblem("pdf_empty", "This PDF has no pages.")
        if len(pdf.pages) > max_pages:
            raise PdfProblem("pdf_pages", f"This PDF has more than {max_pages} pages.")
        if encrypted and not password:
            raise PdfProblem(
                "pdf_restricted",
                "The author restricted changes to this PDF. Upload it with the owner password, "
                "or ask the author for an unrestricted copy.",
            )
        if encrypted and not pdf.owner_password_matched:
            raise PdfProblem(
                "pdf_restricted", "That password opens the PDF but does not allow changes. "
                "Use the owner password.",
            )  # fmt: skip
        try:
            signatures = _signature_info(src) if not encrypted else []
        except Exception as exc:
            raise PdfProblem(
                "pdf_signature_unreadable",
                "The existing signatures in this PDF cannot be read safely.",
            ) from exc
        if encrypted and any(str(_inherited(n, "/FT")) == "/Sig" and "/V" in n
                             for _, n, _ in _walk_fields(pdf)):  # fmt: skip
            raise PdfProblem(
                "pdf_signed_encrypted",
                "This PDF is both signed and encrypted. Removing the encryption would break its "
                "signatures. Upload an unencrypted signed copy.",
            )
        active = _find_active(pdf)
        if active and signatures:
            raise PdfProblem(
                "pdf_active_signed",
                f"This signed PDF has active content ({', '.join(active)}). It cannot be removed "
                "without breaking the signature, so the file was refused.",
            )
        if active and not remove_active:
            raise PdfProblem(
                "pdf_active_content",
                f"This PDF has active content ({', '.join(active)}). Choose to remove it, "
                "or upload a clean copy.",
            )
        if active:
            _find_active(pdf, remove=True)
            changed.append("active_content_removed")
        if encrypted:
            changed.append("encryption_removed")
        pages = []
        for page in pdf.pages:
            crop, rotate = _crop(page)
            w, h = display_size(crop, rotate)
            pages.append({"width": round(w, 3), "height": round(h, 3), "rotate": rotate})
        form = _form_fields(pdf)
        info = {str(k)[1:]: str(v)[:500] for k, v in pdf.docinfo.items()} if pdf.docinfo else {}
        if changed:
            pdf.save(d / "out.pdf", encryption=False)
    if active:
        # Check the saved file: saving drops the objects that were just detached.
        with _open(d / "out.pdf") as saved:
            left = _find_active(saved)
        if left:
            raise PdfProblem(
                "pdf_active_content",
                f"Active content could not be removed completely ({', '.join(left)}).",
            )
    return {
        "pages": pages, "signatures": signatures, "form_fields": form, "metadata": info,
        "changes": changed, "active_removed": active,
    }  # fmt: skip


def _require_unsigned(path: Path) -> None:
    if _signature_info(path):
        raise PdfProblem(
            "pdf_signed",
            "This PDF already has digital signatures. Changing its pages would invalidate them.",
        )


def edit_pages(d: Path, *, pages: list[dict[str, int]]) -> dict[str, Any]:
    """Rebuild the page list. Each entry is {"index": source page, "rotate": extra degrees}."""
    _require_unsigned(d / "in.pdf")
    if not pages:
        raise PdfProblem("pdf_empty", "A document needs at least one page.")
    with _open(d / "in.pdf") as pdf:
        total = len(pdf.pages)
        order = [p["index"] for p in pages]
        if any(i < 0 or i >= total for i in order) or len(set(order)) != len(order):
            raise PdfProblem("pdf_page_range", "The page selection is not valid.")
        objs = [pdf.pages[i].obj for i in order]
        crops = [_crop(pdf.pages[i])[1] for i in order]
        if len(order) != total and "/Outlines" in pdf.Root:
            del pdf.Root["/Outlines"]  # bookmarks would point at removed pages
        kept = {o.objgen for o in objs}
        for page in list(pdf.pages):
            if page.obj.objgen not in kept:
                _drop_widgets(pdf, page)
        while len(pdf.pages):
            del pdf.pages[0]
        for obj, spec, base in zip(objs, pages, crops, strict=True):
            extra = int(spec.get("rotate", 0))
            if extra % 90:
                raise PdfProblem("pdf_rotation", "Pages can only be rotated by 90 degrees.")
            obj["/Rotate"] = (base + extra) % 360
            pdf.pages.append(pikepdf.Page(obj))
        pdf.remove_unreferenced_resources()
        pdf.save(d / "out.pdf")
    return {}


def _drop_widgets(pdf: pikepdf.Pdf, page: pikepdf.Page) -> None:
    gone = {a.objgen for a in page.obj.get("/Annots", []) if getattr(a, "is_indirect", False)}
    form = pdf.Root.get("/AcroForm")
    if form is not None and "/Fields" in form:
        form["/Fields"] = Array([f for f in form["/Fields"] if f.objgen not in gone])


def merge(d: Path, *, count: int) -> dict[str, Any]:
    with pikepdf.new() as out:
        for i in range(count):
            path = d / f"in{i}.pdf"
            _require_unsigned(path)
            with _open(path) as pdf:
                out.pages.extend(pdf.pages)
        out.remove_unreferenced_resources()
        out.save(d / "out.pdf")
    return {}


def prepare(d: Path, *, fields: list[dict[str, Any]], title: str) -> dict[str, Any]:
    """Create one read-only form field per Signet field, before anything is signed.

    Filling an existing form field is a change that DocMDP and Acrobat permit after a signature;
    adding page content is not. Creating every field up front is what lets later signers fill
    theirs without invalidating earlier signatures.
    """
    _require_unsigned(d / "in.pdf")
    with _open(d / "in.pdf") as pdf:
        form = pdf.Root.get("/AcroForm")
        if form is None:
            form = pdf.make_indirect(Dictionary(Fields=Array([])))
            pdf.Root["/AcroForm"] = form
        if "/Fields" not in form:
            form["/Fields"] = Array([])
        if "/NeedAppearances" in form:
            del form["/NeedAppearances"]  # would let viewers redraw values after signing
        replaced = {f["source_name"] for f in fields if f.get("source_name")}
        if replaced:
            _remove_named(pdf, form, replaced)
        if "/DR" not in form:
            form["/DR"] = Dictionary(Font=Dictionary())
        if "/DA" not in form:
            form["/DA"] = String("/Helv 0 Tf 0 g")
        dr = form["/DR"]
        if "/Font" not in dr:
            dr["/Font"] = Dictionary()
        if "/Helv" not in dr["/Font"]:
            dr["/Font"]["/Helv"] = pdf.make_indirect(
                Dictionary(Type=Name.Font, Subtype=Name.Type1, BaseFont=Name.Helvetica,
                           Encoding=Name.WinAnsiEncoding)
            )  # fmt: skip
        for f in fields:
            page = pdf.pages[f["page"]]
            crop, rotate = _crop(page)
            rect = to_user_rect(crop, rotate, f["x"], f["y"], f["w"], f["h"])
            digital = f["type"] == "digital_signature"
            widget = Dictionary(
                Type=Name.Annot, Subtype=Name.Widget, T=String(f["pdf_name"]),
                TU=String((f.get("label") or f["type"])[:200]),
                Rect=Array([round(v, 3) for v in rect]), F=132, P=page.obj,
                FT=Name.Sig if digital else Name.Tx,
            )  # fmt: skip
            if not digital:
                widget["/Ff"] = 1  # read-only: only Signet fills these
                widget["/DA"] = String("/Helv 0 Tf 0 g")
            ref = pdf.make_indirect(widget)
            form["/Fields"].append(ref)
            if "/Annots" not in page.obj:
                page.obj["/Annots"] = pdf.make_indirect(Array([]))
            page.obj["/Annots"].append(ref)
        with pdf.open_metadata(set_pikepdf_as_editor=False) as meta:
            if not meta.get("dc:title"):
                meta["dc:title"] = title
        version = max(pdf.pdf_version, "1.7")
        pdf.save(d / "out.pdf", min_version=version)
    return {}


def _remove_named(pdf: pikepdf.Pdf, form: Any, names: set[str]) -> None:
    gone: set[tuple[int, int]] = set()
    for name, node, widget in _walk_fields(pdf):
        if name in names:
            gone.update({node.objgen, widget.objgen})
    gone.discard((0, 0))
    for page in pdf.pages:
        if "/Annots" in page.obj:
            page.obj["/Annots"] = Array([a for a in page.obj["/Annots"] if a.objgen not in gone])

    def prune(items: Any) -> Any:
        keep = []
        for item in items:
            if item.objgen in gone:
                continue
            if "/Kids" in item:
                item["/Kids"] = prune(item["/Kids"])
                if len(item["/Kids"]) == 0:
                    continue
            keep.append(item)
        return Array(keep)

    form["/Fields"] = prune(form["/Fields"])


def _fill_into(writer: IncrementalPdfFileWriter, fields: list[dict[str, Any]]) -> None:
    index = {}
    for item in writer.root["/AcroForm"]["/Fields"]:
        obj = item.get_object()
        if "/T" in obj:
            index[str(obj["/T"])] = item
    for f in fields:
        ref = index.get(f["pdf_name"])
        if ref is None:
            raise PdfProblem("pdf_field_missing", "A form field is missing from the document.")
        _apply_appearance(writer, ref, f)


def _apply_appearance(writer: Any, ref: Any, f: dict[str, Any]) -> None:
    widget = ref.get_object()
    rect = [float(v) for v in widget["/Rect"]]
    rotate = int(f.get("rotate") or 0)
    w, h = abs(rect[2] - rect[0]), abs(rect[3] - rect[1])
    if rotate % 180:
        w, h = h, w
    drawn = PdfFileReader(io.BytesIO(appearance_pdf(f, w, h)))
    xref = writer.import_page_as_xobject(drawn, 0)
    xobj = xref.get_object()
    xobj["/Matrix"] = generic.ArrayObject(
        generic.NumberObject(v) for v in APPEARANCE_MATRIX[rotate]
    )
    widget["/AP"] = generic.DictionaryObject({generic.pdf_name("/N"): xref})
    if str(widget.get("/FT", "")) == "/Tx":
        value = f.get("pdf_value", f.get("value"))
        widget["/V"] = generic.pdf_string("" if value is None else str(value))
    writer.update_container(widget)


def fill(d: Path, *, fields: list[dict[str, Any]]) -> dict[str, Any]:
    """Append field values as an incremental update. The original bytes stay as a prefix."""
    with (d / "in.pdf").open("rb") as fh, (d / "out.pdf").open("wb") as out:
        writer = IncrementalPdfFileWriter(fh, strict=False)
        _fill_into(writer, fields)
        writer.write(out)
    return {}


def check_text(d: Path, *, values: list[str]) -> dict[str, Any]:
    for value in values:
        check_glyphs(value)
    return {}


def prepare_signature(
    d: Path,
    *,
    field_name: str,
    signed_at: str,
    signer_name: str | None,
    reason: str | None,
    new_field: dict[str, Any] | None,
    fields: list[dict[str, Any]],
    appearance: dict[str, Any] | None,
    final: bool,
    bytes_reserved: int,
) -> dict[str, Any]:
    """Write a signature placeholder and return the digest that has to be signed.

    ``final`` locks the document: as a certification signature when it is the first signature,
    otherwise as an approval signature with a FieldMDP lock on all fields.
    """
    with (d / "in.pdf").open("rb") as fh, (d / "out.pdf").open("w+b") as out:
        writer = IncrementalPdfFileWriter(fh, strict=False)
        existing = list(writer.prev.embedded_signatures)
        for sig in existing:
            if sig.docmdp_level is not None and sig.docmdp_level.value == 1:
                raise PdfProblem(
                    "pdf_certified_locked",
                    "The author certified this PDF with no changes allowed, so it cannot be "
                    "signed again.",
                )
        if fields:
            _fill_into(writer, fields)
        spec = None
        if new_field is not None:
            page_ix = new_field.get("page", 0)
            box = None
            if "x" in new_field:
                crop, rotate = _pyhanko_crop(writer, page_ix)
                rect = to_user_rect(
                    crop, rotate, new_field["x"], new_field["y"], new_field["w"], new_field["h"]
                )
                box = tuple(round(v) for v in rect)
                if appearance is not None:
                    appearance["rotate"] = rotate
            spec = sig_fields.SigFieldSpec(field_name, on_page=page_ix, box=box)
        embedder = PdfCMSEmbedder(new_field_spec=spec).write_cms(
            field_name=field_name, writer=writer, existing_fields_only=spec is None
        )
        ref = next(embedder)
        if appearance is not None:
            _apply_appearance(writer, ref, appearance)
        placeholder = SignatureObject(
            timestamp=datetime.fromisoformat(signed_at),
            subfilter=sig_fields.SigSeedSubFilter.PADES,
            name=signer_name, reason=reason, bytes_reserved=bytes_reserved,
            app_build_props=BuildProps(name="Signet"),
        )  # fmt: skip
        certify = final and not existing
        lock = None
        if final and existing:
            lock = sig_fields.FieldMDPSpec(sig_fields.FieldMDPAction.ALL)
        embedder.send(
            SigObjSetup(
                sig_placeholder=placeholder,
                mdp_setup=SigMDPSetup(
                    md_algorithm="sha256",
                    certify=certify,
                    field_lock=lock,
                    docmdp_perms=sig_fields.MDPPerm.NO_CHANGES if final else None,
                ),
            )
        )
        digest, _ = embedder.send(SigIOSetup(md_algorithm="sha256", output=out))
    return {
        "document_digest": digest.document_digest.hex(),
        "start": digest.reserved_region_start,
        "end": digest.reserved_region_end,
        "certified": certify,
    }


def _pyhanko_crop(writer: Any, page_ix: int) -> tuple[Box, int]:
    page = writer.find_page_for_modification(page_ix)[0].get_object()

    def inherited(key: str) -> Any:
        node = page
        for _ in range(64):
            if key in node:
                return node[key]
            if "/Parent" not in node:
                return None
            node = node["/Parent"]
        return None

    raw = inherited("/CropBox") or inherited("/MediaBox")
    b = [float(v) for v in raw]
    rotate = int(inherited("/Rotate") or 0) % 360
    return (min(b[0], b[2]), min(b[1], b[3]), max(b[0], b[2]), max(b[1], b[3])), rotate


def add_dss(d: Path, *, certs: list[str], ocsps: list[str], crls: list[str]) -> dict[str, Any]:
    """Append validation material (PAdES B-LT) for the newest signature."""
    path = d / "in.pdf"
    data = path.read_bytes()
    reader = PdfFileReader(io.BytesIO(data), strict=False)
    contents = reader.embedded_signatures[-1].pkcs7_content
    buf = io.BytesIO(data)
    DocumentSecurityStore.add_dss(
        buf, contents,
        certs=[asn1_x509.Certificate.load(base64.b64decode(c)) for c in certs],
        ocsps=[asn1_ocsp.OCSPResponse.load(base64.b64decode(o)) for o in ocsps],
        crls=[asn1_crl.CertificateList.load(base64.b64decode(c)) for c in crls],
    )  # fmt: skip
    (d / "out.pdf").write_bytes(buf.getvalue())
    return {}


async def _validate(path: Path, vc: ValidationContext) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    with path.open("rb") as fh:
        reader = PdfFileReader(fh, strict=False)
        for sig in reader.embedded_signatures:
            cert = sig.signer_cert
            row: dict[str, Any] = {
                "field": sig.field_name,
                "subject": cert.subject.human_friendly if cert else None,
                "issuer": cert.issuer.human_friendly if cert else None,
                "serial": format(cert.serial_number, "x") if cert else None,
                "not_before": cert.not_valid_before.isoformat() if cert else None,
                "not_after": cert.not_valid_after.isoformat() if cert else None,
                "docmdp": sig.docmdp_level.value if sig.docmdp_level is not None else None,
                "timestamp_only": str(sig.sig_object_type) == "/DocTimeStamp",
            }
            if row["timestamp_only"]:
                results.append({**row, "intact": None, "error": "Document timestamp"})
                continue
            try:
                st = await async_validate_pdf_signature(
                    sig, signer_validation_context=vc, ts_validation_context=vc
                )
                ts = st.timestamp_validity
                row |= {
                    "intact": st.intact, "valid": st.valid, "trusted": st.trusted,
                    "revoked": st.revoked, "digest_algorithm": st.md_algorithm,
                    "covers_whole_file": st.coverage.name == "ENTIRE_FILE",
                    "changes_allowed": st.docmdp_ok is not False
                    and st.modification_level is not ModificationLevel.OTHER,
                    "modification": st.modification_level.name if st.modification_level else None,
                    "claimed_time": st.signer_reported_dt.isoformat()
                    if st.signer_reported_dt else None,
                    "timestamp": {
                        "time": ts.timestamp.isoformat(), "valid": ts.valid, "trusted": ts.trusted,
                    } if ts else None,
                    "bottom_line": st.bottom_line,
                }  # fmt: skip
            except Exception as exc:  # one unreadable signature must not hide the others
                row |= {"intact": False, "valid": False, "trusted": False,
                        "error": f"{type(exc).__name__}: {exc}"[:300]}  # fmt: skip
            results.append(row)
    return results


def validate(
    d: Path, *, roots: list[str], intermediates: list[str], ocsps: list[str], crls: list[str]
) -> dict[str, Any]:
    vc = ValidationContext(
        trust_roots=[asn1_x509.Certificate.load(base64.b64decode(c)) for c in roots],
        other_certs=[asn1_x509.Certificate.load(base64.b64decode(c)) for c in intermediates],
        ocsps=[asn1_ocsp.OCSPResponse.load(base64.b64decode(o)) for o in ocsps],
        crls=[asn1_crl.CertificateList.load(base64.b64decode(c)) for c in crls],
        allow_fetching=False,
    )
    try:
        sigs = asyncio.run(_validate(d / "in.pdf", vc))
    except Exception as exc:
        raise PdfProblem("pdf_malformed", "This file could not be read as a PDF.") from exc
    return {"signatures": sigs, "checked_at": datetime.now(UTC).isoformat()}


def flatten(d: Path) -> dict[str, Any]:
    """Draw form fields into the page content. Only for documents without signatures."""
    _require_unsigned(d / "in.pdf")
    with _open(d / "in.pdf") as pdf:
        pdf.flatten_annotations("all")
        if "/AcroForm" in pdf.Root:
            del pdf.Root["/AcroForm"]
        pdf.save(d / "out.pdf")
    return {}


def extract_text(d: Path, *, max_chars: int = 400_000) -> dict[str, Any]:
    import pypdfium2

    parts: list[str] = []
    total = 0
    pdf = pypdfium2.PdfDocument(d / "in.pdf")
    for page in pdf:
        text = re.sub(r"\s+", " ", page.get_textpage().get_text_range())
        parts.append(text)
        total += len(text)
        if total > max_chars:
            break
    return {"text": " ".join(parts)[:max_chars].replace("\x00", "")}


def clean_image(d: Path) -> None:
    """Decode and re-encode a picture, which drops metadata and anything hidden in the file."""
    from PIL import Image

    try:
        with Image.open(d / "in.pdf", formats=["PNG", "JPEG"]) as img:
            if img.width > 4000 or img.height > 4000 or img.width < 10 or img.height < 5:
                raise PdfProblem("image_size", "Use an image between 10 and 4000 pixels wide.")
            rgba = img.convert("RGBA")
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError) as exc:
        raise PdfProblem("image_type", "Use a PNG or JPEG image.") from exc
    colors = rgba.convert("RGB").getextrema()
    if rgba.getchannel("A").getextrema()[1] == 0 or (
        rgba.getchannel("A").getextrema()[0] == 255 and all(lo == hi for lo, hi in colors)
    ):
        raise PdfProblem("image_blank", "The image is blank.")
    # Cut the empty margin, so the mark fills its field instead of printing tiny.
    ink = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
    ink.alpha_composite(rgba)
    box = ink.convert("L").point(lambda v: 255 if v < 245 else 0).getbbox()
    if box is None:
        raise PdfProblem("image_blank", "The image is blank.")
    rgba = rgba.crop(box)
    rgba.thumbnail((1200, 600))
    rgba.save(d / "out.pdf", "PNG")


OPERATIONS = {
    f.__name__: f
    for f in (
        inspect, edit_pages, merge, prepare, fill, check_text, prepare_signature, add_dss,
        validate, flatten, extract_text, clean_image,
    )
}  # fmt: skip
