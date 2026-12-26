"""Cart endpoints. Thin wrappers over the same service the MCP tools call."""

from __future__ import annotations

from fastapi import APIRouter

from app.commerce import cart as cart_service
from app import idempotency
from app.deps import IdempotencyKey, SessionDep, UserDep, http_error
from app.policy import PolicyViolation, check_discard_ack
from app.schemas import AddToCartIn, CartOut, UpdateCartIn
from app.serializers import cart_out

router = APIRouter(prefix="/api/cart", tags=["cart"])


@router.get("", response_model=CartOut)
async def view(user: UserDep, session: SessionDep) -> CartOut:
    return cart_out(await cart_service.view(session, user))


@router.post("/items", response_model=CartOut)
async def add(
    body: AddToCartIn,
    user: UserDep,
    session: SessionDep,
    idempotency_key: IdempotencyKey = None,
) -> CartOut:
    return await _idempotent(
        session,
        user,
        idempotency_key,
        "cart.add",
        body.model_dump(),
        lambda: cart_service.add_item(session, user, body.dish_id, body.quantity),
    )


@router.patch("/items", response_model=CartOut)
async def update(
    body: UpdateCartIn,
    user: UserDep,
    session: SessionDep,
    idempotency_key: IdempotencyKey = None,
) -> CartOut:
    return await _idempotent(
        session,
        user,
        idempotency_key,
        "cart.update",
        body.model_dump(),
        lambda: cart_service.set_quantity(session, user, body.dish_id, body.quantity),
    )


async def _idempotent(session, user, key, endpoint, request, run) -> CartOut:
    """Shared wrapper: replay a stored response, or run and store this one."""
    # Read before anything can roll back: a rollback expires ORM instances,
    # and touching one afterwards triggers IO that fails as MissingGreenlet.
    user_id = user.id
    try:
        found = await idempotency.begin(
            session, user_id=user_id, key=key, endpoint=endpoint, request=request
        )
        if found is not None:
            return CartOut.model_validate(found.payload)
        view = await run()
        out = cart_out(view)
        await idempotency.complete(
            session, user_id=user_id, key=key, response=out.model_dump(mode="json")
        )
    except PolicyViolation as exc:
        await session.rollback()
        await idempotency.release(user_id=user_id, key=key)
        raise http_error(exc) from exc
    await session.commit()
    return out


@router.delete("", response_model=CartOut)
async def clear(
    user: UserDep,
    session: SessionDep,
    confirm_discard: bool = False,
) -> CartOut:
    """Empty the cart.

    Same consent rule as the MCP tool, because the rule belongs to the cart
    and not to whichever surface is asking. The web app passes
    ``confirm_discard=true`` since a person pressing "New chat" *is* the
    agreement; an agent has to go and get one.
    """
    current = await cart_service.view(session, user)
    violation = check_discard_ack(current.item_count, confirm_discard)
    if violation is not None:
        raise http_error(violation)
    view = await cart_service.clear(session, user)
    await session.commit()
    return cart_out(view)
