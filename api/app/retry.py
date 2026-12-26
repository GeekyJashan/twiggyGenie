"""Retrying transient failures.

The rule applied throughout: **retry only what is safe to repeat.**

A read can always be retried. A write can be retried only when something makes
the repeat harmless - an idempotency key, or an operation that is naturally
idempotent. So this module retries connection-level failures (the request
never reached the database, or the connection died before a reply) and leaves
everything else to fail loudly.

The database sits behind Supabase's connection pooler, which drops idle
connections; the first query on a stale connection fails even though the
server is perfectly healthy. SQLAlchemy's ``pool_pre_ping`` catches most of
that, and this catches the rest.
"""

from __future__ import annotations

import asyncio
import logging
import random
from collections.abc import Awaitable, Callable
from typing import TypeVar

from sqlalchemy.exc import DBAPIError, DisconnectionError, InterfaceError, OperationalError

logger = logging.getLogger(__name__)

T = TypeVar("T")

#: Failures where the operation provably did not take effect, or where the
#: connection itself is at fault. Anything else propagates.
TRANSIENT_DB_ERRORS: tuple[type[BaseException], ...] = (
    ConnectionRefusedError,
    ConnectionResetError,
    DisconnectionError,
    InterfaceError,
    OperationalError,
    TimeoutError,
    asyncio.TimeoutError,
    OSError,
)


def is_transient(exc: BaseException) -> bool:
    """Whether an exception is worth another attempt."""
    if isinstance(exc, TRANSIENT_DB_ERRORS):
        return True
    if isinstance(exc, DBAPIError):
        # asyncpg signals a dropped pooled connection this way.
        return bool(getattr(exc, "connection_invalidated", False))
    return False


async def with_retries(
    operation: Callable[[], Awaitable[T]],
    *,
    attempts: int = 3,
    base_delay: float = 0.25,
    max_delay: float = 4.0,
    label: str = "operation",
    retry_on: Callable[[BaseException], bool] = is_transient,
) -> T:
    """Run ``operation``, retrying transient failures with jittered backoff.

    Jitter matters: without it, every in-flight request retries at the same
    instant after a blip and knocks the database over again.
    """
    last: BaseException | None = None

    for attempt in range(1, attempts + 1):
        try:
            return await operation()
        except BaseException as exc:  # noqa: BLE001 - re-raised below
            if not retry_on(exc) or attempt == attempts:
                raise
            last = exc
            delay = min(base_delay * 2 ** (attempt - 1), max_delay)
            delay *= 0.5 + random.random()  # noqa: S311 - jitter, not crypto
            logger.warning(
                "%s failed (attempt %d/%d): %s - retrying in %.2fs",
                label, attempt, attempts, exc, delay,
            )
            await asyncio.sleep(delay)

    assert last is not None  # unreachable; the loop either returns or raises
    raise last
