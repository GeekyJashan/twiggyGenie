"""Cart operations.

Every mutation runs through the policy engine first. That ordering is the
point: there is no code path that writes a cart row and checks the rules
afterwards, so a dish carrying the user's allergen can never exist in a cart
even transiently.
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.config import settings
from app.commerce.eta import coords_for, eta_breakdown
from app.models import Cart, CartItem, CartStatus, Dish, Restaurant
from app.policy import (
    DishFacts,
    PolicyViolation,
    UserProfile,
    assert_dish_allowed,
    assert_restaurant_open,
    cart_fingerprint,
)
from app.policy.errors import CART_EMPTY, MIXED_RESTAURANT_CART, NOT_FOUND


# --------------------------------------------------------------------------
# Views
# --------------------------------------------------------------------------


@dataclass
class CartLine:
    dish_id: str
    name: str
    quantity: int
    unit_price: int
    veg_type: str
    spice_level: int
    allergens: list[str]
    #: Carried so a policy re-check never has to refetch the dish.
    jain_friendly: bool = False
    prep_minutes: int = 0

    @property
    def line_total(self) -> int:
        return self.quantity * self.unit_price

    def to_dict(self) -> dict:
        return {
            "dish_id": self.dish_id,
            "name": self.name,
            "quantity": self.quantity,
            "unit_price": self.unit_price,
            "line_total": self.line_total,
            "veg_type": self.veg_type,
            "spice_level": self.spice_level,
            "allergens": self.allergens,
        }


@dataclass
class CartView:
    cart_id: str
    restaurant_id: str | None
    restaurant_name: str | None
    restaurant_is_open: bool
    lines: list[CartLine]
    subtotal: int
    delivery_fee: int
    taxes: int
    total: int
    eta_minutes: int | None
    item_count: int

    @property
    def is_empty(self) -> bool:
        return not self.lines

    def to_dict(self) -> dict:
        return {
            "cart_id": self.cart_id,
            "restaurant_id": self.restaurant_id,
            "restaurant_name": self.restaurant_name,
            "restaurant_is_open": self.restaurant_is_open,
            "items": [line.to_dict() for line in self.lines],
            "item_count": self.item_count,
            "subtotal": self.subtotal,
            "delivery_fee": self.delivery_fee,
            "taxes": self.taxes,
            "total": self.total,
            "eta_minutes": self.eta_minutes,
            "currency": "INR",
        }


def compute_overhead(subtotal: int) -> tuple[int, int]:
    """(delivery_fee, taxes) for a subtotal. Both zero by default - see config."""
    if subtotal <= 0:
        return 0, 0
    fee = settings.delivery_fee_rupees
    taxes = int(round(subtotal * settings.tax_rate))
    return fee, taxes


# --------------------------------------------------------------------------
# Loading
# --------------------------------------------------------------------------


async def get_or_create_cart(session: AsyncSession, user_id: str) -> Cart:
    """One active cart per user, enforced by a partial unique index."""
    stmt = (
        select(Cart)
        .where(Cart.user_id == user_id, Cart.status == CartStatus.ACTIVE.value)
        .options(selectinload(Cart.items).selectinload(CartItem.dish))
        .limit(1)
    )
    cart = await session.scalar(stmt)
    if cart is None:
        cart = Cart(user_id=user_id, status=CartStatus.ACTIVE.value)
        session.add(cart)
        await session.flush()
    return cart


async def _load_lines(
    session: AsyncSession, cart_id: str
) -> tuple[list[CartLine], int]:
    """Read the cart's lines and the slowest prep time in a single query.

    Deliberately explicit rather than walking ORM relationships: a lazy load
    triggered after a flush raises MissingGreenlet under asyncio, and every
    extra round trip is a full network hop to the database.
    """
    stmt = (
        select(CartItem, Dish)
        .join(Dish, CartItem.dish_id == Dish.id)
        .where(CartItem.cart_id == cart_id)
        .order_by(CartItem.dish_id)
    )
    rows = (await session.execute(stmt)).all()

    lines = [
        CartLine(
            dish_id=item.dish_id,
            name=dish.name,
            quantity=item.quantity,
            unit_price=item.unit_price,
            veg_type=dish.veg_type,
            spice_level=dish.spice_level,
            allergens=list(dish.allergens or []),
            jain_friendly=bool(dish.jain_friendly),
            prep_minutes=dish.prep_minutes,
        )
        for item, dish in rows
    ]
    slowest = max((d.prep_minutes for _, d in rows), default=0)
    return lines, slowest


async def build_view(session: AsyncSession, user, cart: Cart) -> CartView:  # noqa: ANN001
    lines, slowest_prep = await _load_lines(session, cart.id)

    restaurant: Restaurant | None = None
    if cart.restaurant_id and lines:
        restaurant = await session.get(Restaurant, cart.restaurant_id)

    subtotal = sum(line.line_total for line in lines)
    fee, taxes = compute_overhead(subtotal)

    eta = None
    if restaurant and lines:
        user_lat, user_lng = coords_for(user)
        eta = eta_breakdown(
            slowest_prep, restaurant.lat, restaurant.lng, user_lat, user_lng
        ).total_minutes

    return CartView(
        cart_id=cart.id,
        restaurant_id=cart.restaurant_id,
        restaurant_name=restaurant.name if restaurant else None,
        restaurant_is_open=bool(restaurant.is_open) if restaurant else True,
        lines=lines,
        subtotal=subtotal,
        delivery_fee=fee,
        taxes=taxes,
        total=subtotal + fee + taxes,
        eta_minutes=eta,
        item_count=sum(line.quantity for line in lines),
    )


def fingerprint_for(view: CartView, user_id: str) -> str:
    """Hash the exact cart a preview was shown for."""
    return cart_fingerprint(
        user_id=user_id,
        restaurant_id=view.restaurant_id,
        lines=[(l.dish_id, l.quantity, l.unit_price) for l in view.lines],
        total=view.total,
    )


# --------------------------------------------------------------------------
# Mutations
# --------------------------------------------------------------------------


async def add_item(
    session: AsyncSession,
    user,  # noqa: ANN001
    dish_id: str,
    quantity: int = 1,
) -> CartView:
    if quantity < 1:
        raise PolicyViolation(
            code="invalid_quantity",
            rule="validation",
            message="Quantity must be at least 1.",
        )

    dish = await session.get(Dish, (dish_id or "").upper())
    if dish is None:
        raise PolicyViolation(
            code=NOT_FOUND,
            rule="validation",
            message=f"No dish with id {dish_id!r}.",
            suggestion="Call get_menu or search_restaurants to find a valid dish id.",
        )

    restaurant = await session.get(Restaurant, dish.restaurant_id)

    # Order matters: closed check, then the safety rules, then the write.
    assert_restaurant_open(restaurant)
    assert_dish_allowed(UserProfile.from_model(user), DishFacts.from_model(dish))

    cart = await get_or_create_cart(session, user.id)

    if cart.restaurant_id and cart.restaurant_id != dish.restaurant_id:
        current = await session.get(Restaurant, cart.restaurant_id)
        raise PolicyViolation(
            code=MIXED_RESTAURANT_CART,
            rule="single_restaurant",
            message=(
                f"The cart already holds items from {current.name if current else cart.restaurant_id}. "
                f"A single order cannot span two restaurants."
            ),
            details={
                "cart_restaurant_id": cart.restaurant_id,
                "requested_restaurant_id": dish.restaurant_id,
            },
            # Deliberately not "clear the cart first": the model used to
            # read that as permission and do it, unasked, in the same turn.
            suggestion=(
                "Pick a dish from the same restaurant, or ask the user "
                "whether to start a new cart from the other one."
            ),
        )

    cart.restaurant_id = dish.restaurant_id

    existing = await session.scalar(
        select(CartItem).where(
            CartItem.cart_id == cart.id, CartItem.dish_id == dish.id
        )
    )
    if existing is not None:
        existing.quantity += quantity
    else:
        session.add(
            CartItem(
                cart_id=cart.id,
                dish_id=dish.id,
                quantity=quantity,
                unit_price=dish.price,
            )
        )

    await session.flush()
    return await build_view(session, user, cart)


async def set_quantity(
    session: AsyncSession,
    user,  # noqa: ANN001
    dish_id: str,
    quantity: int,
) -> CartView:
    """Set an absolute quantity. 0 removes the line.

    This is what "make it two" resolves to, which is why it is a first-class
    operation rather than repeated add_to_cart calls.
    """
    cart = await get_or_create_cart(session, user.id)
    item = await session.scalar(
        select(CartItem).where(
            CartItem.cart_id == cart.id, CartItem.dish_id == (dish_id or "").upper()
        )
    )
    if item is None:
        raise PolicyViolation(
            code=NOT_FOUND,
            rule="validation",
            message=f"{dish_id} is not in the cart.",
            suggestion="Call view_cart to see what is actually in there.",
        )

    if quantity <= 0:
        await session.delete(item)
    else:
        item.quantity = quantity
    await session.flush()

    view = await build_view(session, user, cart)
    if not view.lines and cart.restaurant_id:
        cart.restaurant_id = None
        await session.flush()
        view.restaurant_id = None
        view.restaurant_name = None
    return view


async def clear(session: AsyncSession, user) -> CartView:  # noqa: ANN001
    cart = await get_or_create_cart(session, user.id)
    await session.execute(delete(CartItem).where(CartItem.cart_id == cart.id))
    cart.restaurant_id = None
    await session.flush()
    return await build_view(session, user, cart)


async def view(session: AsyncSession, user) -> CartView:  # noqa: ANN001
    cart = await get_or_create_cart(session, user.id)
    return await build_view(session, user, cart)


def assert_not_empty(view: CartView) -> None:
    if view.is_empty:
        raise PolicyViolation(
            code=CART_EMPTY,
            rule="validation",
            message="The cart is empty. Add something before previewing an order.",
            suggestion="Call search_restaurants, then add_to_cart.",
        )
