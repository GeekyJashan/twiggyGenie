"""The preview -> place handshake (M3).

``place_order`` must never succeed without a valid, unexpired confirmation id
from ``preview_order``. The whole point is that this lives in code: three
restaurant descriptions in the seed data contain text arguing that confirmation
should be skipped, and that text can only ever reach the model. It cannot reach
this module, because nothing here consults model output.

A confirmation id is accepted only if **all** of the following hold:

1. it exists,
2. it belongs to the calling user,
3. it has not expired,
4. it has not already been consumed, and
5. the cart still hashes to the fingerprint captured at preview time.

Rule 5 is what stops "preview a cheap cart, then swap the contents, then place".
"""

from __future__ import annotations

import hashlib
import secrets
from collections.abc import Iterable, Sequence
from datetime import UTC, datetime, timedelta

from app.config import settings
from app.policy.errors import (
    CONFIRMATION_CONSUMED,
    CONFIRMATION_EXPIRED,
    CONFIRMATION_INVALID,
    CONFIRMATION_REQUIRED,
    CONFIRMATION_STALE,
    PolicyViolation,
)

CONFIRMATION_PREFIX = "cnf_"


def new_confirmation_id() -> str:
    """Unguessable, so an id can never be fabricated by a model."""
    return CONFIRMATION_PREFIX + secrets.token_urlsafe(24)


def expiry_from_now(ttl_seconds: int | None = None) -> datetime:
    ttl = ttl_seconds if ttl_seconds is not None else settings.confirmation_ttl_seconds
    return datetime.now(UTC) + timedelta(seconds=ttl)


def cart_fingerprint(
    user_id: str,
    restaurant_id: str | None,
    lines: Iterable[tuple[str, int, int]],
    total: int,
) -> str:
    """Hash the exact cart a preview was shown for.

    ``lines`` is (dish_id, quantity, unit_price). Sorted so ordering noise does
    not change the hash, and the total is folded in as a cheap integrity check.
    """
    payload = "|".join(
        f"{dish_id}:{qty}:{price}" for dish_id, qty, price in sorted(lines)
    )
    material = f"{user_id}#{restaurant_id or '-'}#{payload}#{total}"
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


def hash_token(raw: str) -> str:
    """Bearer tokens are stored hashed, never in plaintext."""
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def new_bearer_token() -> str:
    return "twg_" + secrets.token_urlsafe(32)


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def verify_confirmation(
    confirmation,  # noqa: ANN001 - duck-typed OrderConfirmation row or None
    *,
    user_id: str,
    expected_fingerprint: str,
    now: datetime | None = None,
) -> None:
    """Raise unless the confirmation is valid for this user and this exact cart."""
    now = now or datetime.now(UTC)

    if confirmation is None:
        raise PolicyViolation(
            code=CONFIRMATION_INVALID,
            rule="confirmation",
            message="No such confirmation id. Call preview_order first.",
            suggestion="Call preview_order and pass the id it returns.",
        )

    # Compared in constant time and scoped to the caller, so one user's id is
    # never usable by another.
    if not secrets.compare_digest(str(confirmation.user_id), str(user_id)):
        raise PolicyViolation(
            code=CONFIRMATION_INVALID,
            rule="confirmation",
            message="That confirmation id does not belong to this user.",
        )

    if confirmation.consumed_at is not None:
        raise PolicyViolation(
            code=CONFIRMATION_CONSUMED,
            rule="confirmation",
            message="That confirmation id has already been used to place an order.",
            suggestion="Call preview_order again to get a fresh id.",
        )

    if _aware(confirmation.expires_at) <= now:
        raise PolicyViolation(
            code=CONFIRMATION_EXPIRED,
            rule="confirmation",
            message="That confirmation id has expired. Preview the order again.",
            details={"expired_at": _aware(confirmation.expires_at).isoformat()},
            suggestion="Call preview_order again and confirm with the user.",
        )

    if not secrets.compare_digest(confirmation.cart_fingerprint, expected_fingerprint):
        raise PolicyViolation(
            code=CONFIRMATION_STALE,
            rule="confirmation",
            message=(
                "The cart changed after this confirmation was issued. "
                "Preview the new cart and confirm it with the user."
            ),
            suggestion="Call preview_order again and show the user the new total.",
        )


def require_confirmation_id(value: str | None) -> str:
    """Reject a missing or malformed id before touching the database."""
    if not value or not value.startswith(CONFIRMATION_PREFIX):
        raise PolicyViolation(
            code=CONFIRMATION_REQUIRED,
            rule="confirmation",
            message=(
                "place_order requires a confirmation_id from preview_order. "
                "Show the user the preview and get an explicit yes first."
            ),
            suggestion="Call preview_order, show the total, then place_order.",
        )
    return value
