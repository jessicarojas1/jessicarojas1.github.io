"""Second factor for local accounts, directory provisioning, origin of API-started work."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None
TS = sa.DateTime(timezone=True)


def upgrade() -> None:
    op.add_column("users", sa.Column("external_id", sa.Text))
    op.add_column("users", sa.Column("deprovisioned_at", TS))
    op.add_column("users", sa.Column("totp_secret", sa.Text))
    op.add_column("users", sa.Column("totp_enabled_at", TS))
    op.add_column(
        "users", sa.Column("totp_step", sa.BigInteger, nullable=False, server_default="0")
    )
    op.add_column(
        "users",
        sa.Column("recovery_codes", JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")),
    )
    op.create_index("ix_users_external_id", "users", ["external_id"])
    op.add_column(
        "groups",
        sa.Column("provisioned", sa.Boolean, nullable=False, server_default=sa.text("false")),
    )
    for table in ("send_batches", "recurrences"):
        op.add_column(table, sa.Column("credential_id", UUID(as_uuid=True)))
        op.create_foreign_key(
            f"fk_{table}_credential_id", table, "api_credentials", ["credential_id"], ["id"],
            ondelete="SET NULL",
        )  # fmt: skip
        op.create_index(f"ix_{table}_credential_id", table, ["credential_id"])


def downgrade() -> None:
    for table in ("send_batches", "recurrences"):
        op.drop_column(table, "credential_id")
    op.drop_column("groups", "provisioned")
    for name in ("external_id", "deprovisioned_at", "totp_secret", "totp_enabled_at", "totp_step",
                 "recovery_codes"):  # fmt: skip
        op.drop_column("users", name)
