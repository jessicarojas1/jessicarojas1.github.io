"""Exact wording of legal texts, and permissions for legal and privacy administration."""

import hashlib
import json

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None

NEW = ("compliance.legal", "compliance.privacy")
ROLES = ("super_administrator", "compliance_administrator")
# The default up to this version. Consent given until now refers to it by hash only.
OLD_DEFAULT = (
    "I agree to use electronic records and signatures for this document. I can open and keep a "
    "copy of it. I can decline and ask the sender for a paper copy instead."
)


def upgrade() -> None:
    op.create_table(
        "disclosures",
        sa.Column("id", UUID(as_uuid=True), server_default=sa.text("gen_random_uuid()"),
                  nullable=False),
        sa.Column("org_id", UUID(as_uuid=True), nullable=False),
        sa.Column("kind", sa.Text, nullable=False),
        sa.Column("sha256", sa.Text, nullable=False),
        sa.Column("text", sa.Text, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_disclosures"),
        sa.ForeignKeyConstraint(["org_id"], ["organizations.id"], ondelete="RESTRICT",
                                name="fk_disclosures_org_id"),
        sa.UniqueConstraint("org_id", "kind", "sha256", name="uq_disclosures_org_id_kind_sha256"),
        sa.CheckConstraint("kind IN ('consent', 'privacy')", name="ck_disclosures_kind"),
    )  # fmt: skip
    op.create_index("ix_disclosures_org_id", "disclosures", ["org_id"])

    db = op.get_bind()
    db.execute(sa.text("SELECT set_config('app.system', 'on', true)"))
    orgs = db.execute(sa.text("SELECT id, settings->>'consent_text' FROM organizations")).all()
    for org_id, custom in orgs:
        for text in {OLD_DEFAULT, custom or OLD_DEFAULT}:
            db.execute(
                sa.text("INSERT INTO disclosures (org_id, kind, sha256, text, created_at) "
                        "VALUES (:org, 'consent', :sha, :text, now())"),
                {"org": org_id, "sha": hashlib.sha256(text.encode()).hexdigest(), "text": text},
            )  # fmt: skip
    for name in NEW:
        db.execute(
            sa.text("UPDATE roles SET permissions = permissions || CAST(:add AS jsonb) "
                    "WHERE system AND key = ANY(:keys) AND NOT permissions @> CAST(:add AS jsonb)"),
            {"add": json.dumps([name]), "keys": list(ROLES)},
        )  # fmt: skip

    op.execute("""
        ALTER TABLE disclosures ENABLE ROW LEVEL SECURITY;
        ALTER TABLE disclosures FORCE ROW LEVEL SECURITY;
        CREATE POLICY tenant ON disclosures USING (
          current_setting('app.system', true) = 'on'
          OR org_id = nullif(current_setting('app.org_id', true), '')::uuid);
        CREATE TRIGGER append_only BEFORE UPDATE OR DELETE ON disclosures
          FOR EACH ROW EXECUTE FUNCTION signet_append_only();
        CREATE TRIGGER no_truncate BEFORE TRUNCATE ON disclosures
          FOR EACH STATEMENT EXECUTE FUNCTION signet_append_only();
    """)


def downgrade() -> None:
    db = op.get_bind()
    db.execute(sa.text("SELECT set_config('app.system', 'on', true)"))
    for name in NEW:
        db.execute(
            sa.text("UPDATE roles SET permissions = permissions - CAST(:name AS text) "
                    "WHERE system AND key = ANY(:keys)"),
            {"name": name, "keys": list(ROLES)},
        )  # fmt: skip
    op.drop_table("disclosures")
