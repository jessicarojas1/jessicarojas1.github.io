"""Write docs/DATA_MODEL.md from the models. Run from backend/: python scripts/gen_docs.py"""

from __future__ import annotations

from pathlib import Path

from app.models import Base

GROUPS = {
    "Organization and access": [
        "organizations", "users", "departments", "business_units", "groups", "group_members",
        "roles", "user_roles", "group_roles", "auth_sessions", "login_states", "passkeys", "api_credentials",
    ],
    "Documents": [
        "documents", "document_versions", "document_fields", "document_shares", "blobs",
        "classifications", "attachments", "favorites", "saved_views",
    ],
    "Signing": [
        "recipients", "signature_profiles", "signature_events", "disclosures", "digital_sign_sessions",
        "trusted_certificates", "field_values",
    ],
}  # fmt: skip


def diagram(names: list[str]) -> str:
    tables = Base.metadata.tables
    lines = ["```mermaid", "erDiagram"]
    for name in names:
        for fk in sorted(tables[name].foreign_keys, key=lambda f: f.parent.name):
            target = fk.column.table.name
            if target != "organizations" or name in ("users", "documents"):
                many = "o|" if fk.parent.nullable else "||"
                lines.append(f"  {target} {many}--o{{ {name} : {fk.parent.name}")
    return "\n".join([*lines, "```"])


def main() -> None:
    tables = Base.metadata.tables
    left = set(tables)
    out = [
        "# Data model", "",
        "Generated from `backend/app/models.py` by `scripts/gen_docs.py`. The full definition is in",
        "[`database/schema.sql`](../database/schema.sql). Every table with an `org_id` column also",
        "refers to `organizations` and has a row-level security policy; the diagrams leave that out.",
    ]  # fmt: skip
    for title, names in GROUPS.items():
        names = [n for n in names if n in tables]
        left -= set(names)
        out += ["", f"## {title}", "", diagram(names)]
    out += ["", "## Workflows, templates and operations", "", diagram(sorted(left))]
    out += ["", "## Tables", "", "| Table | Columns | Refers to |", "|---|---|---|"]
    for name, table in sorted(tables.items()):
        refs = sorted({fk.column.table.name for fk in table.foreign_keys})
        cols = ", ".join(c.name for c in table.columns)
        out.append(f"| `{name}` | {cols} | {', '.join(refs)} |")
    Path("../docs/DATA_MODEL.md").write_text("\n".join(out) + "\n")


if __name__ == "__main__":
    main()
