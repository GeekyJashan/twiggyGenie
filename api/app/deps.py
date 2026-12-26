"""FastAPI dependencies."""

from __future__ import annotations

from typing import Annotated

from fastapi import Depends, Header, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_session
from app.models import User
from app.policy import PolicyViolation
from app.security import bearer_from_header, resolve_token

SessionDep = Annotated[AsyncSession, Depends(get_session)]

#: The conventional header. Supplying it makes a mutating request safe to
#: retry: the same key replays the original response instead of applying the
#: change again.
IdempotencyKey = Annotated[
    str | None,
    Header(
        alias="Idempotency-Key",
        description=(
            "Optional. A unique string making this request safe to retry. "
            "The same key replays the original response; a different body "
            "with the same key is rejected as a conflict."
        ),
    ),
]


async def current_user(
    session: SessionDep,
    authorization: Annotated[str | None, Header()] = None,
) -> User:
    user = await resolve_token(session, bearer_from_header(authorization))
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing or invalid bearer token.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return user


UserDep = Annotated[User, Depends(current_user)]


def http_error(violation: PolicyViolation) -> HTTPException:
    """Map a guardrail refusal onto a sensible HTTP status."""
    status_map = {
        "not_found": status.HTTP_404_NOT_FOUND,
        "email_taken": status.HTTP_409_CONFLICT,
        "idempotency_conflict": status.HTTP_409_CONFLICT,
        "idempotency_in_progress": status.HTTP_409_CONFLICT,
        "invalid_idempotency_key": status.HTTP_422_UNPROCESSABLE_ENTITY,
        "invalid_profile": status.HTTP_422_UNPROCESSABLE_ENTITY,
        "invalid_quantity": status.HTTP_422_UNPROCESSABLE_ENTITY,
    }
    code = status_map.get(violation.code, status.HTTP_400_BAD_REQUEST)
    return HTTPException(status_code=code, detail=violation.to_dict())
