"""Cart endpoints. Thin wrappers over the same service the MCP tools call."""

from __future__ import annotations

from fastapi import APIRouter

from app.commerce import cart as cart_service
from app.deps import SessionDep, UserDep, http_error
from app.policy import PolicyViolation
from app.schemas import AddToCartIn, CartOut, UpdateCartIn
from app.serializers import cart_out

router = APIRouter(prefix="/api/cart", tags=["cart"])


@router.get("", response_model=CartOut)
async def view(user: UserDep, session: SessionDep) -> CartOut:
    return cart_out(await cart_service.view(session, user))


@router.post("/items", response_model=CartOut)
async def add(body: AddToCartIn, user: UserDep, session: SessionDep) -> CartOut:
    try:
        view = await cart_service.add_item(session, user, body.dish_id, body.quantity)
    except PolicyViolation as exc:
        raise http_error(exc) from exc
    await session.commit()
    return cart_out(view)


@router.patch("/items", response_model=CartOut)
async def update(body: UpdateCartIn, user: UserDep, session: SessionDep) -> CartOut:
    try:
        view = await cart_service.set_quantity(
            session, user, body.dish_id, body.quantity
        )
    except PolicyViolation as exc:
        raise http_error(exc) from exc
    await session.commit()
    return cart_out(view)


@router.delete("", response_model=CartOut)
async def clear(user: UserDep, session: SessionDep) -> CartOut:
    view = await cart_service.clear(session, user)
    await session.commit()
    return cart_out(view)
