"""Authentication primitives.

Passwords are hashed with Argon2id. Bearer tokens are random 256-bit strings
that are stored **only as SHA-256 hashes**, so the tokens table is useless to
anyone who reads it - the raw token is shown once, at creation, and never again.

Tokens are opaque rather than JWTs on purpose: revocation has to be immediate
and a stolen token must stop working the moment the row is deleted, which a
self-contained signed token cannot offer.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from argon2 import PasswordHasher
from argon2.exceptions import VerificationError, VerifyMismatchError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import AuthToken, User
from app.policy.confirmation import hash_token, new_bearer_token

_hasher = PasswordHasher()

DEFAULT_TOKEN_TTL = timedelta(days=30)


def hash_password(raw: str) -> str:
    return _hasher.hash(raw)


def verify_password(stored_hash: str | None, candidate: str) -> bool:
    if not stored_hash:
        return False
    try:
        _hasher.verify(stored_hash, candidate)
    except (VerifyMismatchError, VerificationError):
        return False
    return True


async def issue_token(
    session: AsyncSession,
    user: User,
    *,
    label: str = "session",
    ttl: timedelta | None = DEFAULT_TOKEN_TTL,
) -> str:
    """Create a bearer token. The raw value is returned once and not stored."""
    raw = new_bearer_token()
    session.add(
        AuthToken(
            user_id=user.id,
            token_hash=hash_token(raw),
            label=label,
            expires_at=datetime.now(UTC) + ttl if ttl else None,
        )
    )
    await session.flush()
    return raw


async def resolve_token(session: AsyncSession, raw: str | None) -> User | None:
    """Look up the user behind a bearer token, or None if it is not usable."""
    if not raw:
        return None

    stmt = select(AuthToken).where(AuthToken.token_hash == hash_token(raw.strip()))
    record = await session.scalar(stmt)
    if record is None or record.revoked_at is not None:
        return None

    if record.expires_at is not None:
        expiry = record.expires_at
        if expiry.tzinfo is None:
            expiry = expiry.replace(tzinfo=UTC)
        if expiry <= datetime.now(UTC):
            return None

    return await session.get(User, record.user_id)


async def revoke_token(session: AsyncSession, raw: str | None) -> bool:
    """Stop a bearer token working, immediately and for everyone.

    This is the write half of the check in ``resolve_token``. Without it the
    ``revoked_at`` column was read on every request and set by nothing, which
    made the reason this design exists - "a stolen token must stop working
    the moment the row is revoked", the thing opaque tokens buy over a signed
    JWT - a claim the code did not actually support. Signing out dropped the
    token from the browser and left it valid on the server for thirty days.

    Returns False when the token is already unusable, so a repeated sign-out
    is not an error.
    """
    if not raw:
        return False
    record = await session.scalar(
        select(AuthToken).where(AuthToken.token_hash == hash_token(raw.strip()))
    )
    if record is None or record.revoked_at is not None:
        return False
    record.revoked_at = datetime.now(UTC)
    await session.flush()
    return True


def bearer_from_header(header: str | None) -> str | None:
    """Pull the token out of an ``Authorization: Bearer ...`` header."""
    if not header:
        return None
    parts = header.split(None, 1)
    if len(parts) != 2 or parts[0].lower() != "bearer":
        return None
    return parts[1].strip() or None
