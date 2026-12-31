"""Fourteen starting templates. The wording is an example and needs review before real use."""

from __future__ import annotations

import io
import re
from datetime import UTC, datetime
from typing import Any

from reportlab.lib.pagesizes import A4
from reportlab.pdfgen.canvas import Canvas
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.context import Actor
from app.models import Template, TemplateVersion
from app.pdf import sandbox
from app.pdf.render import FONT, FONT_BOLD, register_fonts, wrap_text

from . import audit, storage

W, H = A4
LEFT, WIDTH = 60, W - 120
# Role lists run in order. A field is (role index, label, type, config).
F = tuple[int, str, str, dict[str, Any]]


def t(name: str, category: str, text: list[str], roles: list[tuple[str, str]], fields: list[F],
      ) -> dict[str, Any]:  # fmt: skip
    return {"name": name, "category": category, "text": text, "roles": roles, "fields": fields}


S, A, K = "sign", "approve", "acknowledge"
SAMPLES = [
    t("Employee onboarding", "Human resources",
      ["Welcome. Please confirm the details below so that we can set up payroll, equipment and "
       "system access before your first day.",
       "By signing, you confirm that the information is correct and that you received the "
       "onboarding materials."],
      [("Employee", S), ("HR representative", S)],
      [(0, "Full legal name", "text", {}), (0, "Home address", "multiline", {}),
       (0, "Start date", "date", {}), (0, "Emergency contact", "text", {})]),
    t("Employee acknowledgment", "Human resources",
      ["I have received the employee handbook. I understand that I am responsible for reading it "
       "and for asking my manager when something is unclear."],
      [("Employee", S)], [(0, "Handbook version", "text", {})]),
    t("Policy acknowledgment", "Compliance",
      ["I have read and understood the policy named below, and I agree to follow it."],
      [("Employee", S)], [(0, "Policy name", "text", {}), (0, "Policy version", "text", {})]),
    t("Non-disclosure agreement", "Legal",
      ["The parties want to share confidential information for the purpose stated below. Each "
       "party will protect the other party's confidential information with reasonable care, use it "
       "only for that purpose, and share it only with people who need it and are bound to protect "
       "it.",
       "These duties do not cover information that is public, already known, independently "
       "developed, or that has to be disclosed by law. They last for the period stated below.",
       "This text is an example. Have your legal counsel review it before use."],
      [("Receiving party", S), ("Disclosing party", S)],
      [(0, "Company", "text", {}), (1, "Purpose", "multiline", {}),
       (1, "Period in years", "number", {"min": 1, "max": 99})]),
    t("Purchase request", "Finance", ["Please approve the purchase described below."],
      [("Requestor", S), ("Budget owner", A), ("Finance", A)],
      [(0, "Supplier", "text", {}), (0, "Item", "multiline", {}),
       (0, "Quantity", "number", {"min": 1}), (0, "Unit price", "currency", {"min": 0}),
       (0, "Total", "calculated", {"formula": "{Quantity} * {Unit price}"})]),
    t("Expense approval", "Finance",
      ["I confirm that these expenses were necessary for business and that receipts are attached."],
      [("Employee", S), ("Manager", A)],
      [(0, "Purpose", "text", {}), (0, "Travel", "currency", {"min": 0}),
       (0, "Meals", "currency", {"min": 0}), (0, "Other", "currency", {"min": 0}),
       (0, "Total", "calculated", {"formula": "{Travel} + {Meals} + {Other}"}),
       (0, "Receipts", "attachment", {})]),
    t("Contract approval", "Legal",
      ["The reviewers below confirm that the contract may be signed on behalf of the organization."],
      [("Contract owner", S), ("Legal", A), ("Executive", A)],
      [(0, "Counterparty", "text", {}), (0, "Contract value", "currency", {"min": 0}),
       (0, "Risk", "dropdown", {"options": ["Low", "Medium", "High"]}),
       (0, "Summary", "multiline", {})]),
    t("Change management request", "IT",
      ["Describe the change, its risk and how it can be undone. Work starts only after approval."],
      [("Change owner", S), ("Technical approver", A), ("Change manager", A)],
      [(0, "System", "text", {}), (0, "Planned date", "date", {}),
       (0, "Risk", "dropdown", {"options": ["Low", "Medium", "High"]}),
       (0, "Description", "multiline", {}), (0, "Rollback plan", "multiline", {})]),
    t("Access authorization", "IT",
      ["Access is limited to what the task requires and ends on the date below. I will not share "
       "my credentials."],
      [("User", S), ("Manager", A), ("System owner", A)],
      [(0, "System", "text", {}), (0, "Role or permission", "text", {}),
       (0, "Reason", "multiline", {}), (0, "Access ends", "date", {})]),
    t("Equipment checkout", "IT",
      ["I received the equipment below in working order. I will take care of it and return it when "
       "asked or when my employment ends."],
      [("Employee", S), ("IT asset manager", S)],
      [(0, "Equipment", "text", {}), (0, "Serial number", "text", {}),
       (0, "Return date", "date", {})]),
    t("Training acknowledgment", "Compliance",
      ["I completed the training below and understood its content."],
      [("Participant", S), ("Trainer", K)],
      [(0, "Course", "text", {}), (0, "Completed on", "date", {})]),
    t("Performance evaluation", "Human resources",
      ["This evaluation was discussed with the employee. The employee's signature confirms the "
       "discussion, not agreement with every point."],
      [("Manager", S), ("Employee", S)],
      [(0, "Period", "text", {}),
       (0, "Rating", "dropdown", {"options": ["Exceeds expectations", "Meets expectations",
                                              "Needs improvement"]}),
       (0, "Strengths", "multiline", {}), (0, "Goals", "multiline", {}),
       (1, "Employee comments", "comments", {})]),
    t("Offer letter", "Human resources",
      ["We are pleased to offer you the position below. This offer depends on the checks described "
       "in your application and on the terms of your employment contract.",
       "This text is an example. Have your legal counsel review it before use."],
      [("Hiring manager", S), ("Candidate", S)],
      [(0, "Position", "text", {}), (0, "Annual salary", "currency", {"min": 0}),
       (0, "Start date", "date", {})]),
    t("Executive approval", "Executive",
      ["Decision requested from the executive team. The summary below contains everything needed "
       "for the decision."],
      [("Sponsor", S), ("Executive", A)],
      [(0, "Subject", "text", {}), (0, "Amount", "currency", {"min": 0}),
       (0, "Summary", "multiline", {})]),
]  # fmt: skip
OPTIONAL = {"Employee comments", "Other", "Return date"}


def _key(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", value.lower()).strip("_")


def layout(sample: dict[str, Any]) -> tuple[bytes, list[dict[str, Any]], list[dict[str, Any]]]:
    """Draw the page and place every field on the box that was drawn for it."""
    register_fonts()
    buf = io.BytesIO()
    c = Canvas(buf, pagesize=A4, invariant=1)
    c.setTitle(sample["name"])
    fields: list[dict[str, Any]] = []
    y, page = H - 80, 0

    def place(role: int, key: str, kind: str, x: float, top: float, w: float, h: float,
              config: dict[str, Any], label: str) -> None:  # fmt: skip
        fields.append({
            "key": key, "label": label, "type": kind, "page": page, "x": x / W, "y": top / H,
            "w": w / W, "h": h / H, "required": label not in OPTIONAL, "config": config,
            "source_name": None, "role": _key(sample["roles"][role][0]),
        })  # fmt: skip

    def room(need: float) -> None:
        nonlocal y, page
        if y - need < 60:
            c.showPage()
            y, page = H - 70, page + 1

    c.setFont(FONT_BOLD, 18)
    c.drawString(LEFT, y, sample["name"])
    y -= 30
    for paragraph in sample["text"]:
        lines = wrap_text(paragraph, FONT, 10, WIDTH)
        room(len(lines) * 15)
        c.setFont(FONT, 10)
        for line in lines:
            c.drawString(LEFT, y, line)
            y -= 15
        y -= 8
    for role, label, kind, config in sample["fields"]:
        h = 54 if kind in ("multiline", "comments") else 22
        room(h + 14)
        c.setFont(FONT, 9)
        c.setFillColorRGB(0.29, 0.33, 0.39)
        c.drawString(LEFT, y - 14, label)
        c.setFillColorRGB(0, 0, 0)
        c.setStrokeColorRGB(0.8, 0.83, 0.87)
        c.rect(LEFT + 150, y - h, WIDTH - 150, h)
        place(role, label, kind, LEFT + 151, H - y + 1, WIDTH - 152, h - 2, config, label)
        y -= h + 10
    y -= 10
    for i, (label, action) in enumerate(sample["roles"]):
        room(84)
        c.setFont(FONT_BOLD, 9)
        c.drawString(LEFT, y - 10, label)
        c.setStrokeColorRGB(0.45, 0.5, 0.56)
        c.line(LEFT, y - 62, LEFT + 220, y - 62)
        c.line(LEFT + 250, y - 62, LEFT + 250 + 140, y - 62)
        c.setFont(FONT, 7)
        c.drawString(LEFT, y - 72, "Signature" if action == S else "Decision")
        c.drawString(LEFT + 250, y - 72, "Date")
        kind = "signature" if action == S else "approval"
        top, h = (H - y + 16, 44) if action == S else (H - y + 40, 20)
        place(i, f"{label} {kind}", kind, LEFT, top, 220, h, {}, f"{label} {kind}")
        place(i, f"{label} date", "date_signed", LEFT + 250, H - y + 40, 140, 20, {},
              f"{label} date")  # fmt: skip
        y -= 86
    c.save()
    roles = [{"key": _key(label), "label": label, "action": action, "position": i,
              "auth_method": "email_otp", "due_days": 7}
             for i, (label, action) in enumerate(sample["roles"], 1)]  # fmt: skip
    return buf.getvalue(), roles, fields


def install(db: Session, actor: Actor) -> int:
    """Add the samples this organization does not have yet, ready to use."""
    have = set(db.scalars(select(Template.name).where(Template.org_id == actor.org_id)))
    added, now = 0, datetime.now(UTC)
    for sample in SAMPLES:
        if sample["name"] in have:
            continue
        pdf, roles, fields = layout(sample)
        info, _ = sandbox.run("inspect", pdf)
        blob = storage.save(db, actor.org_id, pdf, "application/pdf")
        row = Template(org_id=actor.org_id, name=sample["name"], category=sample["category"],
                       owner_id=actor.user_id, description="Example text. Review it before use.")  # fmt: skip
        db.add(row)
        db.flush()
        db.add(TemplateVersion(
            org_id=actor.org_id, template_id=row.id, number=1, status="published",
            blob_id=blob.id, sha256=blob.sha256, pages=info["pages"], roles=roles, fields=fields,
            defaults={"routing": "sequential", "classification": "internal",
                      "doc_type": sample["name"]},
            created_by=actor.user_id, published_by=actor.user_id, published_at=now,
        ))  # fmt: skip
        added += 1
    db.flush()
    audit.record(db, actor, "template.samples_installed", "template", None, count=added)
    return added
