"""The preview -> place -> track -> cancel lifecycle.

The confirmation handshake lives here, and it is the reason ``place_order``
cannot be talked into firing. ``preview_order`` writes a row; ``place_order``
reads it back and re-derives the cart fingerprint. Neither step consults model
output, so no instruction in a prompt or a restaurant description can affect
the outcome.

Every hard rule is re-checked at placement, not just at preview. A restaurant
can close, and a profile can change, in the seconds between the two calls.
"""

from __future__ import annotations

import secrets
from dataclasses import dataclass, field
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.commerce import cart as cart_service
from app.commerce.simulator import advance, minutes_remaining, schedule_for
from app.config import settings
from app.models import (
    CANCELLABLE_STATUSES,
    Cart,
    CartStatus,
    Order,
    OrderConfirmation,
    OrderEvent,
    OrderItem,
    OrderStatus,
    Restaurant,
)
from app.policy import (
    check_cancel_ack,
    DishFacts,
    PolicyViolation,
    UserProfile,
    assert_restaurant_open,
    check_budget,
    check_dish,
    check_high_value_ack,
    expiry_from_now,
    is_high_value,
    new_confirmation_id,
    require_confirmation_id,
    verify_confirmation,
)
from app.policy.errors import NOT_CANCELLABLE, NOT_FOUND


def _order_id() -> str:
    return "ord_" + secrets.token_hex(8)


@dataclass
class PreviewResult:
    confirmation_id: str
    expires_at: datetime
    cart: cart_service.CartView
    #: Non-blocking advisories, e.g. the profile's default budget was exceeded.
    warnings: list[str] = field(default_factory=list)
    requires_high_value_ack: bool = False

    def to_dict(self) -> dict:
        data = self.cart.to_dict()
        data.update(
            {
                "confirmation_id": self.confirmation_id,
                "expires_at": self.expires_at.isoformat(),
                "warnings": self.warnings,
                "high_value": self.requires_high_value_ack,
                "next_step": (
                    "Show the user these exact items and the total, get an "
                    "explicit yes, then call place_order with this "
                    "confirmation_id."
                ),
            }
        )
        return data


async def _assert_cart_still_legal(
    session: AsyncSession, user, view: cart_service.CartView
) -> Restaurant:  # noqa: ANN001
    """Re-run every hard rule over the cart as it stands right now."""
    cart_service.assert_not_empty(view)

    restaurant = await session.get(Restaurant, view.restaurant_id)
    if restaurant is None:
        raise PolicyViolation(
            code=NOT_FOUND,
            rule="validation",
            message="The cart points at a restaurant that no longer exists.",
        )
    assert_restaurant_open(restaurant)

    profile = UserProfile.from_model(user)
    for line in view.lines:
        # Every field the policy engine needs is already on the line, so this
        # loop costs no further round trips.
        check_dish(
            profile,
            DishFacts(
                id=line.dish_id,
                name=line.name,
                veg_type=line.veg_type,
                jain_friendly=line.jain_friendly,
                allergens=frozenset(line.allergens),
                price=line.unit_price,
                prep_minutes=line.prep_minutes,
            ),
        ).raise_if_blocked()

    return restaurant


async def preview(
    session: AsyncSession,
    user,  # noqa: ANN001
    *,
    budget_cap: int | None = None,
    high_value_ack: bool = False,
) -> PreviewResult:
    """Mint a confirmation id for the cart exactly as it stands."""
    view = await cart_service.view(session, user)
    await _assert_cart_still_legal(session, user, view)

    # A cap the user stated for this order is a hard limit.
    violation = check_budget(view.total, budget_cap, context="order")
    if violation is not None:
        raise violation

    # Above Rs 2,000 we refuse to mint a confirmation until the agent has told
    # the user the number and come back with an explicit acknowledgement (M5).
    violation = check_high_value_ack(view.total, high_value_ack)
    if violation is not None:
        raise violation

    warnings: list[str] = []
    # The profile's standing budget is advisory - it prompts a mention, not a
    # refusal, because the user may knowingly spend more.
    if user.budget_default and view.total > user.budget_default:
        warnings.append(
            f"This is Rs {view.total}, over the user's usual budget of "
            f"Rs {user.budget_default}. Mention it when confirming."
        )
    if is_high_value(view.total):
        warnings.append(
            f"High-value order (Rs {view.total}). The user has acknowledged the amount."
        )
    if not view.restaurant_is_open:
        warnings.append("That restaurant has just closed.")

    fingerprint = cart_service.fingerprint_for(view, user.id)
    confirmation = OrderConfirmation(
        id=new_confirmation_id(),
        user_id=user.id,
        cart_id=view.cart_id,
        cart_fingerprint=fingerprint,
        total=view.total,
        requires_high_value_ack=is_high_value(view.total),
        expires_at=expiry_from_now(),
    )
    session.add(confirmation)
    await session.flush()

    return PreviewResult(
        confirmation_id=confirmation.id,
        expires_at=confirmation.expires_at,
        cart=view,
        warnings=warnings,
        requires_high_value_ack=is_high_value(view.total),
    )


async def place(
    session: AsyncSession,
    user,  # noqa: ANN001
    confirmation_id: str | None,
) -> Order:
    """Turn a confirmed preview into an order. Refuses without a live id."""
    confirmation_id = require_confirmation_id(confirmation_id)

    confirmation = await session.get(OrderConfirmation, confirmation_id)
    view = await cart_service.view(session, user)

    # Validity first, so a bad id fails identically whatever the cart holds.
    verify_confirmation(
        confirmation,
        user_id=user.id,
        expected_fingerprint=cart_service.fingerprint_for(view, user.id),
    )

    # The world may have moved since the preview.
    restaurant = await _assert_cart_still_legal(session, user, view)

    order = Order(
        id=_order_id(),
        user_id=user.id,
        restaurant_id=restaurant.id,
        status=OrderStatus.PLACED.value,
        subtotal=view.subtotal,
        delivery_fee=view.delivery_fee,
        taxes=view.taxes,
        total=view.total,
        eta_minutes=view.eta_minutes or 30,
        # Snapshot from the user row. Never from a parameter, never from text.
        delivery_address=f"{user.address_line}, {user.city}",
    )
    order.items = [
        OrderItem(
            dish_id=line.dish_id,
            dish_name=line.name,
            quantity=line.quantity,
            unit_price=line.unit_price,
        )
        for line in view.lines
    ]
    order.events = [
        OrderEvent(status=OrderStatus.PLACED.value, note="Order placed")
    ]
    session.add(order)

    # Burn the confirmation and retire the cart in the same transaction, so a
    # replay cannot create a second order.
    confirmation.consumed_at = datetime.now(UTC)
    cart = await session.get(Cart, view.cart_id)
    if cart is not None:
        cart.status = CartStatus.ORDERED.value

    await session.flush()
    order.restaurant = restaurant
    return order


async def get_for_user(session: AsyncSession, user_id: str, order_id: str) -> Order:
    """Load an order, scoped to its owner. Cross-user access reads as not found."""
    order = await session.scalar(
        select(Order)
        .where(Order.id == order_id)
        .options(selectinload(Order.items), selectinload(Order.events))
    )
    if order is None or order.user_id != user_id:
        raise PolicyViolation(
            code=NOT_FOUND,
            rule="ownership",
            message=f"No order {order_id} for this user.",
        )
    return order


async def track(
    session: AsyncSession,
    user_id: str,
    order_id: str,
    *,
    order: Order | None = None,
    restaurant: Restaurant | None = None,
) -> dict:
    """Status and timeline. Callers that already hold the order (place, cancel)
    pass it in rather than paying for another read."""
    if order is None:
        order = await get_for_user(session, user_id, order_id)
    await advance(session, order)

    if restaurant is None:
        restaurant = await session.get(Restaurant, order.restaurant_id)
    return {
        "order_id": order.id,
        "status": order.status,
        "restaurant_id": order.restaurant_id,
        "restaurant_name": restaurant.name if restaurant else None,
        "items": [
            {
                "dish_id": i.dish_id,
                "name": i.dish_name,
                "quantity": i.quantity,
                "unit_price": i.unit_price,
            }
            for i in order.items
        ],
        "total": order.total,
        "currency": "INR",
        "eta_minutes": order.eta_minutes,
        "minutes_remaining": minutes_remaining(order),
        "delivery_address": order.delivery_address,
        "placed_at": order.placed_at.isoformat(),
        "cancellable": is_cancellable(order),
        "timeline": [
            {"status": e.status, "note": e.note, "at": e.at.isoformat()}
            for e in sorted(order.events, key=lambda e: e.at)
        ],
    }


def is_cancellable(order, *, now: datetime | None = None) -> bool:  # noqa: ANN001
    """Whether this order can still be cancelled.

    Two ways to qualify, and the second exists only because of the demo
    clock. The lifecycle rule is "before the kitchen commits" - PLACED or
    ACCEPTED, the first 20% of the ETA. Under SIMULATOR_SPEEDUP=60 that is
    4.4 real seconds on a 22-minute order, which is less time than it takes
    to ask, so the grace window keeps the decision in human time.

    A delivered or already-cancelled order is never cancellable, whatever
    the clock says - the grace compensates for compressed time, it does not
    undo an outcome.
    """
    if order.status in {OrderStatus.DELIVERED.value, OrderStatus.CANCELLED.value}:
        return False
    if order.status in {s.value for s in CANCELLABLE_STATUSES}:
        return True
    grace = settings.cancel_grace_seconds
    if grace <= 0:
        return False
    placed = order.placed_at
    if placed.tzinfo is None:
        placed = placed.replace(tzinfo=UTC)
    return ((now or datetime.now(UTC)) - placed).total_seconds() <= grace


async def cancel(
    session: AsyncSession,
    user_id: str,
    order_id: str,
    *,
    confirm_cancel: bool = False,
) -> dict:
    """Cancel an order the user owns, once they have agreed to it.

    The consent check lives here rather than in each router so both doors
    enforce one rule - and so it runs **after** the ownership lookup. Asked
    about someone else's order id, the answer must stay "no such order",
    not "please confirm": the second tells a stranger the id exists.
    """
    order = await get_for_user(session, user_id, order_id)
    await advance(session, order)

    if order.status == OrderStatus.CANCELLED.value:
        # Already cancelled: nothing to consent to, and a repeat must stay
        # idempotent rather than becoming an error.
        return await track(session, user_id, order_id)

    violation = check_cancel_ack(order_id, confirm_cancel)
    if violation is not None:
        raise violation

    if not is_cancellable(order):
        raise PolicyViolation(
            code=NOT_CANCELLABLE,
            rule="lifecycle",
            message=(
                f"This order is already {order.status.replace('_', ' ').lower()} "
                "and can no longer be cancelled."
            ),
            details={"order_id": order.id, "status": order.status},
            suggestion="Offer to help with the next order instead.",
        )

    order.status = OrderStatus.CANCELLED.value
    order.cancelled_at = datetime.now(UTC)
    order.events.append(
        OrderEvent(
            order_id=order.id,
            status=OrderStatus.CANCELLED.value,
            note="Cancelled by the user",
        )
    )
    await session.flush()
    return await track(session, user_id, order_id)


async def list_for_user(
    session: AsyncSession, user_id: str, *, limit: int = 10
) -> list[Order]:
    stmt = (
        select(Order)
        .where(Order.user_id == user_id)
        .options(selectinload(Order.items), selectinload(Order.events))
        .order_by(Order.placed_at.desc())
        .limit(limit)
    )
    return list((await session.scalars(stmt)).all())


async def history(session: AsyncSession, user_id: str, *, limit: int = 10) -> list[dict]:
    """Recent orders, already advanced. Loads every order, its items and its
    events in three queries rather than three per order."""
    orders = await list_for_user(session, user_id, limit=limit)
    if not orders:
        return []

    restaurant_ids = {o.restaurant_id for o in orders}
    rows = await session.scalars(
        select(Restaurant).where(Restaurant.id.in_(restaurant_ids))
    )
    by_id = {r.id: r for r in rows}

    return [
        await track(session, user_id, o.id, order=o, restaurant=by_id.get(o.restaurant_id))
        for o in orders
    ]


async def void_confirmations(session: AsyncSession, user) -> int:  # noqa: ANN001
    """Retire every live confirmation for this user. Returns how many.

    A confirmation means "the user was shown exactly this and said yes to
    exactly this". The moment they ask for something else, it stops meaning
    that - and a bare "yes" is then answering a question nobody can identify.

    The concrete failure: cart holds a Fruit Custard with a live
    confirmation; the user asks for something spicy; add_to_cart is refused
    because it is a different restaurant; Genie asks what to do. "yes" now
    reaches place_order with the custard's confirmation still valid, and the
    user receives a dessert they had moved on from. The cart fingerprint does
    not catch it, because the cart never changed - only the intent did.

    So a refused cart mutation retires the confirmation. The cost is one
    extra preview_order on the next turn; the alternative is occasionally
    ordering the wrong food.
    """
    now = datetime.now(UTC)
    rows = await session.scalars(
        select(OrderConfirmation).where(
            OrderConfirmation.user_id == user.id,
            OrderConfirmation.consumed_at.is_(None),
            OrderConfirmation.expires_at > now,
        )
    )
    voided = 0
    for row in rows:
        row.expires_at = now
        voided += 1
    if voided:
        await session.flush()
    return voided


async def live_confirmation(session: AsyncSession, user) -> OrderConfirmation | None:  # noqa: ANN001
    """The unconsumed, unexpired confirmation matching the cart as it stands.

    Genie uses this to decide whether ``place_order`` may even be offered to
    the model. It is derived from the database rather than tracked in
    conversation state, so a restart, a second browser tab or a parallel MCP
    client cannot desynchronise it.
    """
    view = await cart_service.view(session, user)
    if view.is_empty:
        return None

    fingerprint = cart_service.fingerprint_for(view, user.id)
    stmt = (
        select(OrderConfirmation)
        .where(
            OrderConfirmation.user_id == user.id,
            OrderConfirmation.consumed_at.is_(None),
            OrderConfirmation.cart_fingerprint == fingerprint,
            OrderConfirmation.expires_at > datetime.now(UTC),
        )
        .order_by(OrderConfirmation.created_at.desc())
        .limit(1)
    )
    return await session.scalar(stmt)
