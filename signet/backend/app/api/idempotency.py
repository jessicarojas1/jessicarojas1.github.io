"""Idempotency-Key support, so a client can repeat a POST after a lost response."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import Request, Response
from fastapi.routing import APIRoute
from sqlalchemy import delete, update
from sqlalchemy.dialects.postgresql import insert
from starlette.concurrency import run_in_threadpool

from app.core.db import system_session
from app.core.errors import AppError, invalid
from app.models import IdempotencyKey

from .deps import current_actor

STUCK = timedelta(minutes=5)  # longer than any request; the process handling it has died


def _claim(request: Request, key: str, hashed: str) -> tuple[Any, dict[str, Any] | None]:
    with system_session() as db:
        actor = current_actor(request, db)
        mine = (IdempotencyKey.user_id == actor.user_id) & (IdempotencyKey.key == key)
        db.execute(
            delete(IdempotencyKey).where(
                mine, IdempotencyKey.status_code.is_(None),
                IdempotencyKey.created_at < datetime.now(UTC) - STUCK,
            )
        )  # fmt: skip
        values = {"org_id": actor.org_id, "user_id": actor.user_id, "key": key,
                  "request_hash": hashed}  # fmt: skip
        new = db.execute(
            insert(IdempotencyKey).values(values).on_conflict_do_nothing()
            .returning(IdempotencyKey.key)
        ).scalar()  # fmt: skip
        if new:
            return mine, None
        row = db.query(IdempotencyKey).filter(mine).one()
        if row.request_hash != hashed:
            raise invalid("idempotency_mismatch", "This key was used for a different request.")
        if row.status_code is None:
            raise AppError(409, "in_progress", "The first request with this key is still running.")
        return mine, {"status": row.status_code, "body": row.response}


def _finish(mine: Any, status: int | None, body: Any) -> None:
    with system_session() as db:
        if status is None:
            db.execute(delete(IdempotencyKey).where(mine))
        else:
            db.execute(update(IdempotencyKey).where(mine).values(status_code=status, response=body))


class IdempotentRoute(APIRoute):
    def get_route_handler(self) -> Callable[..., Any]:
        inner = super().get_route_handler()

        async def handler(request: Request) -> Response:
            key = request.headers.get("idempotency-key")
            if request.method != "POST" or not key or request.url.path.endswith("/me/signatures"):
                return await inner(request)
            if len(key) > 200:
                raise invalid("idempotency_key", "Use a key of at most 200 characters.")
            head = f"{request.url.path}?{request.url.query}\n".encode()
            hashed = hashlib.sha256(head + await request.body()).hexdigest()
            mine, earlier = await run_in_threadpool(_claim, request, key, hashed)
            if earlier is not None:
                again = {"Content-Type": "application/json", "Idempotent-Replayed": "true"}
                body = b"" if earlier["body"] is None else json.dumps(earlier["body"]["v"]).encode()
                return Response(body, earlier["status"], again)
            try:
                response = await inner(request)
                raw = getattr(response, "body", b"")
                saved = {"v": json.loads(raw)} if raw else None
            except BaseException:
                await run_in_threadpool(_finish, mine, None, None)  # nothing was changed
                raise
            await run_in_threadpool(_finish, mine, response.status_code, saved)
            return response

        return handler
