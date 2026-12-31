from alembic import context
from app.core.db import engine
from app.models import Base
from sqlalchemy import text

if context.is_offline_mode():
    raise SystemExit("Offline mode is not supported. Use database/schema.sql instead.")

with engine.connect() as connection:
    context.configure(
        connection=connection,
        target_metadata=Base.metadata,
        compare_type=True,
    )
    with context.begin_transaction():
        # One migration at a time, even when several containers start together.
        connection.execute(text("SELECT pg_advisory_xact_lock(7302119)"))
        context.run_migrations()
