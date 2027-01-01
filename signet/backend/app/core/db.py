"""Database engine, sessions and the row-level security context."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import Session, sessionmaker

from .config import settings

engine = create_engine(
    settings.database_url, pool_size=settings.db_pool_size, max_overflow=5, pool_pre_ping=True,
    hide_parameters=True,  # errors must not carry document data into logs
    # Plans made for the actual values: a reused generic plan made searches 15 times slower.
    connect_args={"options": "-c timezone=UTC -c lock_timeout=15000 -c statement_timeout=60000 "
                             "-c plan_cache_mode=force_custom_plan -c jit=off"},
)  # fmt: skip
SessionLocal = sessionmaker(engine, expire_on_commit=False)


@event.listens_for(Session, "after_begin")
def _apply_context(session: Session, _tx: object, connection) -> None:  # type: ignore[no-untyped-def]
    """Row-level security reads these. With neither set, every tenant table looks empty."""
    connection.execute(
        text("SELECT set_config('app.org_id', :o, true), set_config('app.system', :s, true)"),
        {"o": str(session.info.get("org_id") or ""), "s": session.info.get("system", "off")},
    )


def scope_to_org(session: Session, org_id: uuid.UUID) -> None:
    session.info.update(org_id=org_id, system="off")
    if session.in_transaction():
        _apply_context(session, None, session.connection())


@contextmanager
def system_session() -> Iterator[Session]:
    """For sign-in, token lookup and the worker, which start before the tenant is known."""
    with SessionLocal() as db:
        db.info["system"] = "on"
        try:
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise


def get_db() -> Iterator[Session]:
    """Request session. Commits before the response is sent (function-scoped dependency)."""
    with system_session() as db:
        yield db
