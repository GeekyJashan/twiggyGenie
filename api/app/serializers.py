"""Converting internal objects into the wire schemas.

One conversion layer shared by REST and MCP, so the two surfaces cannot
disagree about what a cart or an order looks like.
"""

from __future__ import annotations

from app.commerce.cart import CartView
from app.commerce.search import RestaurantResult, SearchOutcome
from app.policy import DishFacts
from app.schemas import (
    CartOut,
    DishOut,
    MenuOut,
    OrderOut,
    PreviewOut,
    ProfileOut,
    RestaurantOut,
    SearchOut,
)


def profile_out(user) -> ProfileOut:  # noqa: ANN001
    return ProfileOut(
        user_id=user.id,
        display_name=user.display_name,
        city=user.city,
        address_line=f"{user.address_line}, {user.city}",
        diet=user.diet,
        allergens=list(user.allergens or []),
        budget_default=user.budget_default,
    )


def dish_out(dish: DishFacts, eta_minutes: int | None = None) -> DishOut:
    return DishOut(
        dish_id=dish.id,
        name=dish.name,
        price=dish.price,
        veg_type=dish.veg_type,
        jain_friendly=dish.jain_friendly,
        spice_level=dish.spice_level,
        allergens=sorted(dish.allergens),
        prep_minutes=dish.prep_minutes,
        rating=dish.rating,
        eta_minutes=eta_minutes,
    )


def restaurant_result_out(result: RestaurantResult) -> RestaurantOut:
    return RestaurantOut(
        restaurant_id=result.id,
        name=result.name,
        city=result.city,
        cuisine=result.cuisine,
        rating=result.rating,
        price_band=result.price_band,
        is_open=result.is_open,
        open_hours=result.open_hours,
        open_now=result.open_now,
        within_stated_hours=result.within_stated_hours,
        hours_note=result.hours_note,
        distance_km=result.distance_km,
        eta_minutes=result.eta_minutes,
        description=result.description,
        dishes=[dish_out(d.dish, d.eta_minutes) for d in result.dishes],
    )


def search_out(outcome: SearchOutcome, user) -> SearchOut:  # noqa: ANN001
    return SearchOut(
        restaurants=[restaurant_result_out(r) for r in outcome.restaurants],
        count=len(outcome.restaurants),
        dishes_considered=outcome.total_dishes_considered,
        blocked_by_rule=outcome.blocked_by_rule,
        no_match_reason=outcome.no_match_reason,
        applied_profile=profile_out(user),
    )


def cart_out(view: CartView) -> CartOut:
    return CartOut.model_validate(view.to_dict())


def preview_out(result) -> PreviewOut:  # noqa: ANN001
    return PreviewOut.model_validate(result.to_dict())


def order_out(payload: dict) -> OrderOut:
    return OrderOut.model_validate(payload)
