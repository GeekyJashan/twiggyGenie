"""Preference memory derived from past orders (G2).

"Your usual from Meghana's?" needs three facts: what this user orders often,
where from, and how much they normally spend. All three are already in the
orders tables, so nothing new is stored - preferences are *derived*, which
means they cannot drift out of sync with what the user actually ordered and
there is no separate profile to migrate or invalidate.

Two deliberate limits:

* **Cancelled orders do not count.** A cancelled order is usually evidence the
  user did *not* want it.
* **A preference is a suggestion, never a shortcut.** Reordering a favourite
  still goes through ``add_to_cart``, so the allergen, diet and
  closed-restaurant checks run exactly as they would for a new dish. A diet
  that changed since the old order correctly invalidates the old favourite.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Order, OrderItem, OrderStatus, Restaurant

#: Orders older than this tell you little about what someone wants today.
MAX_ORDERS_CONSIDERED = 25


@dataclass
class FavouriteDish:
    dish_id: str
    name: str
    times_ordered: int
    total_quantity: int
    last_price: int
    restaurant_id: str
    restaurant_name: str

    def to_dict(self) -> dict:
        return {
            "dish_id": self.dish_id,
            "name": self.name,
            "times_ordered": self.times_ordered,
            "total_quantity": self.total_quantity,
            "last_price": self.last_price,
            "restaurant_id": self.restaurant_id,
            "restaurant_name": self.restaurant_name,
        }


@dataclass
class FavouriteRestaurant:
    restaurant_id: str
    name: str
    cuisine: str
    times_ordered: int
    is_open: bool

    def to_dict(self) -> dict:
        return {
            "restaurant_id": self.restaurant_id,
            "name": self.name,
            "cuisine": self.cuisine,
            "times_ordered": self.times_ordered,
            "is_open": self.is_open,
        }


@dataclass
class Preferences:
    order_count: int = 0
    favourite_dishes: list[FavouriteDish] = field(default_factory=list)
    favourite_restaurants: list[FavouriteRestaurant] = field(default_factory=list)
    typical_spend: int | None = None
    last_order_id: str | None = None

    @property
    def is_empty(self) -> bool:
        return self.order_count == 0

    def to_dict(self) -> dict:
        return {
            "order_count": self.order_count,
            "favourite_dishes": [d.to_dict() for d in self.favourite_dishes],
            "favourite_restaurants": [r.to_dict() for r in self.favourite_restaurants],
            "typical_spend": self.typical_spend,
            "last_order_id": self.last_order_id,
            "summary": self.summary(),
        }

    def summary(self) -> str:
        """One line the agent can open a conversation with."""
        if self.is_empty:
            return "No past orders yet - nothing to go on."

        bits: list[str] = []
        if self.favourite_dishes:
            top = self.favourite_dishes[0]
            if top.times_ordered > 1:
                bits.append(
                    f"usually orders {top.name} from {top.restaurant_name} "
                    f"({top.times_ordered} times)"
                )
            else:
                bits.append(f"last ordered {top.name} from {top.restaurant_name}")
        if self.typical_spend:
            bits.append(f"typically spends about Rs {self.typical_spend}")
        return f"{self.order_count} past orders: " + ", ".join(bits) + "."


async def load(
    session: AsyncSession, user_id: str, *, limit: int = MAX_ORDERS_CONSIDERED
) -> Preferences:
    """Derive this user's preferences from their order history.

    Three aggregate queries rather than walking orders in Python, so the cost
    does not grow with history length.
    """
    delivered_or_live = select(Order.id).where(
        Order.user_id == user_id,
        Order.status != OrderStatus.CANCELLED.value,
    ).order_by(Order.placed_at.desc()).limit(limit).subquery()

    count_and_spend = (
        select(func.count(Order.id), func.avg(Order.total))
        .where(Order.id.in_(select(delivered_or_live.c.id)))
    )
    row = (await session.execute(count_and_spend)).one()
    order_count = int(row[0] or 0)
    if order_count == 0:
        return Preferences()

    typical_spend = int(row[1]) if row[1] is not None else None

    dish_stmt = (
        select(
            OrderItem.dish_id,
            OrderItem.dish_name,
            func.count(OrderItem.id).label("times"),
            func.sum(OrderItem.quantity).label("qty"),
            func.max(OrderItem.unit_price).label("price"),
            Order.restaurant_id,
            Restaurant.name,
        )
        .join(Order, OrderItem.order_id == Order.id)
        .join(Restaurant, Order.restaurant_id == Restaurant.id)
        .where(Order.id.in_(select(delivered_or_live.c.id)))
        .group_by(
            OrderItem.dish_id, OrderItem.dish_name, Order.restaurant_id, Restaurant.name
        )
        .order_by(func.count(OrderItem.id).desc(), func.sum(OrderItem.quantity).desc())
        .limit(5)
    )
    favourite_dishes = [
        FavouriteDish(
            dish_id=r[0], name=r[1], times_ordered=int(r[2]),
            total_quantity=int(r[3]), last_price=int(r[4]),
            restaurant_id=r[5], restaurant_name=r[6],
        )
        for r in (await session.execute(dish_stmt)).all()
    ]

    restaurant_stmt = (
        select(
            Restaurant.id, Restaurant.name, Restaurant.cuisine, Restaurant.is_open,
            func.count(Order.id).label("times"),
        )
        .join(Order, Order.restaurant_id == Restaurant.id)
        .where(Order.id.in_(select(delivered_or_live.c.id)))
        .group_by(Restaurant.id, Restaurant.name, Restaurant.cuisine, Restaurant.is_open)
        .order_by(func.count(Order.id).desc())
        .limit(3)
    )
    favourite_restaurants = [
        FavouriteRestaurant(
            restaurant_id=r[0], name=r[1], cuisine=r[2],
            is_open=bool(r[3]), times_ordered=int(r[4]),
        )
        for r in (await session.execute(restaurant_stmt)).all()
    ]

    last_order_id = await session.scalar(
        select(Order.id)
        .where(Order.user_id == user_id)
        .order_by(Order.placed_at.desc())
        .limit(1)
    )

    return Preferences(
        order_count=order_count,
        favourite_dishes=favourite_dishes,
        favourite_restaurants=favourite_restaurants,
        typical_spend=typical_spend,
        last_order_id=last_order_id,
    )
