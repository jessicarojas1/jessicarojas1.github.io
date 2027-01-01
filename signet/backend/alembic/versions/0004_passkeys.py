"""Passkeys."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None
TS = sa.DateTime(timezone=True)


def upgrade() -> None:
    op.create_table(
        "passkeys",
        sa.Column("id", UUID(as_uuid=True), server_default=sa.text("gen_random_uuid()"),
                  nullable=False),
        sa.Column("org_id", UUID(as_uuid=True), nullable=False),
        sa.Column("user_id", UUID(as_uuid=True), nullable=False),
        sa.Column("name", sa.Text, nullable=False),
        sa.Column("credential_id", sa.Text, nullable=False),
        sa.Column("public_key", sa.Text, nullable=False),
        sa.Column("sign_count", sa.BigInteger, nullable=False, server_default="0"),
        sa.Column("synced", sa.Boolean, nullable=False, server_default=sa.text("false")),
        sa.Column("last_used_at", TS),
        sa.Column("created_at", TS, nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", TS, nullable=False, server_default=sa.func.now()),
        sa.PrimaryKeyConstraint("id", name="pk_passkeys"),
        sa.ForeignKeyConstraint(["org_id"], ["organizations.id"], ondelete="RESTRICT",
                                name="fk_passkeys_org_id"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE",
                                name="fk_passkeys_user_id"),
        sa.UniqueConstraint("credential_id", name="uq_passkeys_credential_id"),
    )  # fmt: skip
    op.create_index("ix_passkeys_org_id", "passkeys", ["org_id"])
    op.create_index("ix_passkeys_user_id", "passkeys", ["user_id"])
    op.execute("""
        ALTER TABLE passkeys ENABLE ROW LEVEL SECURITY;
        ALTER TABLE passkeys FORCE ROW LEVEL SECURITY;
        CREATE POLICY tenant ON passkeys USING (
          current_setting('app.system', true) = 'on'
          OR org_id = nullif(current_setting('app.org_id', true), '')::uuid);
    """)


def downgrade() -> None:
    op.drop_table("passkeys")
