"""Idempotency keys for mutating operations.

A retried request must not place a second order or add a dish twice. The
network does not tell a client whether a request that timed out was applied,
so the client has to be able to ask again safely.

The protocol is the familiar one:

* the caller supplies a key (``Idempotency-Key`` header over REST, an
  ``idempotency_key`` argument over MCP),
* the first call executes and its response is stored against that key,
* a later call with the same key and the same request body returns the stored
  response instead of executing again, and
* the same key with a *different* body is a conflict, because that almost
  always means a client bug rather than a retry.

Two phases, so a crash mid-operation cannot leave a key that silently swallows
a retry:

1. reserve the key in its own transaction (``in_progress``),
2. run the operation, then store the response (``complete``).

A concurrent second request sees ``in_progress`` and is told the first is
still in flight rather than racing it. A reservation whose operation failed is
deleted, so the caller may retry properly.

Keys are scoped per user: one user's key can never return another user's data.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import IdempotencyRecord
from app.policy import PolicyViolation

#: How long a key is honoured. Long enough for any sane retry, short enough
#: that a key reused next week is treated as a new request.
RETENTION = timedelta(hours=24)

IN_PROGRESS = "in_progress"
COMPLETE = "complete"

IDEMPOTENCY_CONFLICT = "idempotency_conflict"
IDEMPOTENCY_IN_PROGRESS = "idempotency_in_progress"

MAX_KEY_LENGTH = 200


def fingerprint(endpoint: str, payload: dict[str, Any] | None) -> str:
    """Hash of the operation and its arguments.

    Sorted so that key order in the request cannot make an identical request
    look different.
    """
    body = json.dumps(payload or {}, sort_keys=True, default=str)
    return hashlib.sha256(f"{endpoint}\x00{body}".encode()).hexdigest()


@dataclass(frozen=True)
class Replay:
    """A stored response for a key that has been seen before."""

    payload: dict[str, Any]


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)


async def begin(
    session: AsyncSession,
    *,
    user_id: str,
    key: str | None,
    endpoint: str,
    request: dict[str, Any] | None,
) -> Replay | None:
    """Reserve a key, or return the response stored against it.

    ``None`` means "go ahead and run the operation". A :class:`Replay` means
    the work was already done and its response should be returned verbatim.

    Commits on its own, so the reservation is durable before the operation
    starts.
    """
    if not key:
        return None

    key = key.strip()
    if len(key) > MAX_KEY_LENGTH:
        raise PolicyViolation(
            code="invalid_idempotency_key",
            rule="validation",
            message=f"Idempotency key must be at most {MAX_KEY_LENGTH} characters.",
        )

    digest = fingerprint(endpoint, request)
    now = datetime.now(UTC)

    existing = await _load(session, user_id, key)

    # A key past its retention window is treated as unused.
    if existing is not None and _aware(existing.expires_at) <= now:
        await session.delete(existing)
        await session.commit()
        existing = None

    if existing is not None:
        if existing.request_fingerprint != digest:
            raise PolicyViolation(
                code=IDEMPOTENCY_CONFLICT,
                rule="idempotency",
                message=(
                    "This idempotency key was already used for a different "
                    "request. Use a new key for a new request."
                ),
                details={"key": key, "endpoint": existing.endpoint},
            )
        if existing.status == COMPLETE:
            return Replay(payload=existing.response or {})
        raise PolicyViolation(
            code=IDEMPOTENCY_IN_PROGRESS,
            rule="idempotency",
            message=(
                "An identical request with this key is still being processed. "
                "Retry in a moment."
            ),
            details={"key": key},
        )

    session.add(
        IdempotencyRecord(
            user_id=user_id,
            key=key,
            endpoint=endpoint,
            request_fingerprint=digest,
            status=IN_PROGRESS,
            expires_at=now + RETENTION,
        )
    )
    try:
        await session.commit()
    except IntegrityError:
        # Another request reserved the same key between our read and write.
        await session.rollback()
        other = await _load(session, user_id, key)
        if other is not None and other.status == COMPLETE:
            if other.request_fingerprint != digest:
                raise PolicyViolation(
                    code=IDEMPOTENCY_CONFLICT,
                    rule="idempotency",
                    message="This idempotency key was already used for a different request.",
                ) from None
            return Replay(payload=other.response or {})
        raise PolicyViolation(
            code=IDEMPOTENCY_IN_PROGRESS,
            rule="idempotency",
            message=(
                "An identical request with this key is still being processed. "
                "Retry in a moment."
            ),
            details={"key": key},
        ) from None

    return None


async def complete(
    session: AsyncSession,
    *,
    user_id: str,
    key: str | None,
    response: dict[str, Any],
) -> None:
    """Store the response so a retry can replay it.

    Written in the caller's transaction, so the stored response and the effect
    it describes commit together or not at all.
    """
    if not key:
        return
    record = await _load(session, user_id, key.strip())
    if record is None:
        return
    record.status = COMPLETE
    record.response = response
    await session.flush()


async def release(*, user_id: str, key: str | None) -> None:
    """Drop a reservation whose operation failed, so the caller may retry.

    Without this a transient failure would poison the key: every retry would
    be told the request is still in flight, forever.

    Deliberately uses its own session. This runs after the caller has rolled
    back, and a rolled-back session cannot be reused for fresh IO - under
    asyncio that surfaces as MissingGreenlet rather than anything legible.
    """
    if not key:
        return

    from app.db import SessionLocal

    async with SessionLocal() as session:
        record = await _load(session, user_id, key.strip())
        if record is not None and record.status != COMPLETE:
            await session.delete(record)
            await session.commit()


async def _load(
    session: AsyncSession, user_id: str, key: str
) -> IdempotencyRecord | None:
    stmt = select(IdempotencyRecord).where(
        IdempotencyRecord.user_id == user_id, IdempotencyRecord.key == key
    )
    return await session.scalar(stmt)
