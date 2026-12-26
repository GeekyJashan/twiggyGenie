"""Restaurant search and menus (M2)."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query
from sqlalchemy import select

from app.commerce.eta import coords_for, eta_breakdown
from app.commerce.search import SearchFilters, search
from app.deps import SessionDep, UserDep
from app.models import Dish, Restaurant
from app.policy import DishFacts, UserProfile, is_orderable, partition_dishes
from app.policy.hours import describe_hours, is_within_hours
from app.policy.sanitize import sanitise
from app.schemas import MenuOut, RestaurantOut, SearchOut
from app.serializers import dish_out, search_out

router = APIRouter(prefix="/api/restaurants", tags=["catalogue"])


@router.get("", response_model=SearchOut)
async def search_restaurants(
    user: UserDep,
    session: SessionDep,
    q: str | None = None,
    cuisine: str | None = None,
    city: str | None = None,
    max_price: int | None = Query(default=None, ge=1),
    max_eta_minutes: int | None = Query(default=None, ge=1),
    min_rating: float | None = Query(default=None, ge=0, le=5),
    min_spice: int | None = Query(default=None, ge=0, le=5),
    max_spice: int | None = Query(default=None, ge=0, le=5),
    veg_only: bool = False,
    jain_only: bool = False,
    include_closed: bool = False,
    limit: int = Query(default=8, ge=1, le=20),
) -> SearchOut:
    outcome = await search(
        session,
        user,
        SearchFilters(
            city=city,
            cuisine=cuisine,
            query=q,
            max_price=max_price,
            min_rating=min_rating,
            max_eta_minutes=max_eta_minutes,
            min_spice=min_spice,
            max_spice=max_spice,
            veg_only=veg_only,
            jain_only=jain_only,
            include_closed=include_closed,
            limit=limit,
        ),
    )
    return search_out(outcome, user)


@router.get("/{restaurant_id}/menu", response_model=MenuOut)
async def get_menu(restaurant_id: str, user: UserDep, session: SessionDep) -> MenuOut:
    restaurant = await session.get(Restaurant, restaurant_id.upper())
    if restaurant is None:
        raise HTTPException(status_code=404, detail=f"No restaurant {restaurant_id}.")

    rows = (
        await session.scalars(select(Dish).where(Dish.restaurant_id == restaurant.id))
    ).all()
    allowed, blocked = partition_dishes(
        UserProfile.from_model(user), [DishFacts.from_model(d) for d in rows]
    )

    user_lat, user_lng = coords_for(user)
    return MenuOut(
        restaurant=RestaurantOut(
            restaurant_id=restaurant.id,
            name=restaurant.name,
            city=restaurant.city,
            cuisine=restaurant.cuisine,
            rating=restaurant.rating,
            price_band=restaurant.price_band,
            is_open=restaurant.is_open,
            open_hours=restaurant.open_hours,
            open_now=is_orderable(restaurant),
            within_stated_hours=is_within_hours(restaurant.open_hours),
            hours_note=describe_hours(
                restaurant.open_hours, orderable=is_orderable(restaurant)
            ),
            description=sanitise(restaurant.description).text,
        ),
        dishes=[
            dish_out(
                d,
                eta_breakdown(
                    d.prep_minutes, restaurant.lat, restaurant.lng, user_lat, user_lng
                ).total_minutes,
            )
            for d in sorted(allowed, key=lambda d: (-d.rating, d.price))
        ],
        hidden_by_guardrails=len(blocked),
        hidden_examples=[d.name for d, _ in blocked[:5]],
    )
