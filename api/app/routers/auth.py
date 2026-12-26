"""Signup, login and profile (M1)."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Header, HTTPException, status
from sqlalchemy import func, select

from app.accounts import create_user, update_profile
from app.deps import SessionDep, UserDep, http_error
from app.models import User
from app.policy import PolicyViolation
from app.schemas import LoginIn, ProfileOut, ProfileUpdateIn, SignupIn, TokenOut
from app.security import bearer_from_header, issue_token, revoke_token, verify_password
from app.serializers import profile_out

router = APIRouter(prefix="/api/auth", tags=["auth"])


@router.post("/signup", response_model=TokenOut, status_code=status.HTTP_201_CREATED)
async def signup(body: SignupIn, session: SessionDep) -> TokenOut:
    try:
        user = await create_user(
            session,
            email=body.email,
            password=body.password,
            display_name=body.display_name,
            city=body.city,
            address_line=body.address_line,
            diet=body.diet,
            allergens=body.allergens,
            budget=body.budget,
        )
    except PolicyViolation as exc:
        raise http_error(exc) from exc

    token = await issue_token(session, user, label="signup")
    await session.commit()
    return TokenOut(token=token, user_id=user.id, profile=profile_out(user))


@router.post("/login", response_model=TokenOut)
async def login(body: LoginIn, session: SessionDep) -> TokenOut:
    user = await session.scalar(
        select(User).where(func.lower(User.email) == body.email.strip().lower())
    )
    # One generic message for both branches, so the endpoint does not confirm
    # which emails exist.
    if user is None or not verify_password(user.password_hash, body.password):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect email or password.",
        )

    token = await issue_token(session, user, label="login")
    await session.commit()
    return TokenOut(token=token, user_id=user.id, profile=profile_out(user))


@router.post("/logout", status_code=status.HTTP_200_OK)
async def logout(
    session: SessionDep,
    authorization: Annotated[str | None, Header()] = None,
) -> dict[str, bool]:
    """Revoke the presented bearer token.

    Deliberately not behind UserDep: an expired or already-revoked token
    should get a calm "already signed out" rather than a 401, because the
    caller's intent is satisfied either way.
    """
    revoked = await revoke_token(session, bearer_from_header(authorization))
    await session.commit()
    return {"revoked": revoked}


@router.get("/me", response_model=ProfileOut)
async def me(user: UserDep) -> ProfileOut:
    return profile_out(user)


@router.patch("/me", response_model=ProfileOut)
async def patch_me(
    body: ProfileUpdateIn, user: UserDep, session: SessionDep
) -> ProfileOut:
    try:
        await update_profile(session, user, **body.model_dump(exclude_none=True))
    except PolicyViolation as exc:
        raise http_error(exc) from exc
    await session.commit()
    return profile_out(user)
