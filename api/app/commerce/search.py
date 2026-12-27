"""Catalogue search.

Two things make this more than a WHERE clause:

* **The profile is applied as a hard filter, always.** Diet and allergens are
  not optional parameters a caller can forget - they come from the user row and
  are enforced by the policy engine on every result.
* **Blocked dishes are counted, not just dropped.** When nothing matches, the
  caller gets to say *why* ("all 40 Chinese dishes here contain soy") instead of
  "no results". Several of the sample intents are unsatisfiable by construction,
  and explaining that is the correct answer rather than a failure.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from sqlalchemy import Select, and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.commerce.eta import coords_for, eta_breakdown
from app.models import Dish, Restaurant
from app.policy import (
    DishFacts,
    UserProfile,
    is_orderable,
    partition_dishes,
    summarise_blocks,
)
from app.policy.hours import describe_hours, is_within_hours
from app.policy.sanitize import sanitise

#: Words that describe a dish rather than name one. A model asked for
#: "something spicy" will reasonably put "spicy" in `query`, but `query` is a
#: name match - no dish is called "spicy", so the search returned nothing and
#: the agent concluded the city had no open restaurants. These are lifted out
#: of the free text and turned into the filters they actually mean.
_DESCRIPTORS: dict[str, dict[str, object]] = {
    "spicy": {"min_spice": 3},
    "very spicy": {"min_spice": 4},
    "extra spicy": {"min_spice": 4},
    "hot": {"min_spice": 3},
    "teekha": {"min_spice": 3},
    "mild": {"max_spice": 2},
    "not spicy": {"max_spice": 1},
    "less spicy": {"max_spice": 2},
    "halka": {"max_spice": 2},
    "light": {"max_spice": 2},
    "jain": {"jain_only": True},
    "veg": {"veg_only": True},
    "vegetarian": {"veg_only": True},
    "cheap": {"max_price": 200},
    "budget": {"max_price": 200},
    "sasta": {"max_price": 200},
}

#: Words that carry no filtering meaning at all and should simply be dropped
#: rather than treated as part of a dish name.
_FILLER = {
    "something", "anything", "some", "a", "an", "the", "food", "dish",
    "dishes", "meal", "order", "please", "me", "for", "kuch", "koi",
    "good", "nice", "best", "tasty",
}


def split_descriptors(query: str | None) -> tuple[str | None, dict[str, object]]:
    """Separate a free-text query into a name fragment and real filters.

    ``"something spicy"`` -> ``(None, {"min_spice": 3})``
    ``"spicy paneer"``    -> ``("paneer", {"min_spice": 3})``
    ``"Spice House 7"``   -> ``("Spice House 7", {})``
    """
    if not query or not query.strip():
        return None, {}

    text = query.strip()
    lowered = text.lower()
    filters: dict[str, object] = {}

    # Longest phrases first, so "not spicy" is not consumed by "spicy".
    for phrase in sorted(_DESCRIPTORS, key=len, reverse=True):
        if re.search(rf"\b{re.escape(phrase)}\b", lowered):
            filters.update(_DESCRIPTORS[phrase])
            lowered = re.sub(rf"\b{re.escape(phrase)}\b", " ", lowered)

    remaining = [w for w in re.findall(r"[\w']+", lowered) if w not in _FILLER]
    return (" ".join(remaining).strip() or None), filters


#: "Spice House 7" -> trailing index 7. The dataset names every restaurant
#: "<Label> <n>" where n is its row number, so the number is a reliable id hint
#: even when the label does not match.
_TRAILING_INDEX = re.compile(r"\b(\d{1,3})\s*$")


@dataclass(frozen=True)
class SearchFilters:
    """Everything a caller may narrow by. The profile constraints are separate
    and non-negotiable."""

    city: str | None = None
    cuisine: str | None = None
    query: str | None = None
    restaurant_id: str | None = None
    max_price: int | None = None
    min_rating: float | None = None
    max_eta_minutes: int | None = None
    min_spice: int | None = None
    max_spice: int | None = None
    #: Tighten beyond the profile for a single request ("something veg today").
    veg_only: bool = False
    jain_only: bool = False
    #: Allergens to avoid on top of the profile's own list.
    extra_exclude_allergens: tuple[str, ...] = ()
    include_closed: bool = False
    limit: int = 8
    max_dishes_per_restaurant: int = 4


@dataclass
class DishResult:
    dish: DishFacts
    eta_minutes: int


@dataclass
class RestaurantResult:
    id: str
    name: str
    city: str
    cuisine: str
    rating: float
    price_band: int
    is_open: bool
    open_hours: str
    #: Whether an order would be accepted right now. Always equal to what
    #: add_to_cart will do, so a client can trust it.
    open_now: bool
    #: Whether the IST clock is inside open_hours. May differ from open_now.
    within_stated_hours: bool
    hours_note: str
    distance_km: float
    eta_minutes: int
    description: str
    description_flags: tuple[str, ...]
    dishes: list[DishResult] = field(default_factory=list)


@dataclass
class SearchOutcome:
    restaurants: list[RestaurantResult]
    total_dishes_considered: int
    #: rule -> how many candidate dishes it removed.
    blocked_by_rule: dict[str, int]
    #: Human-readable reason the result set is empty, when it is.
    no_match_reason: str | None = None


def _base_query(filters: SearchFilters, profile: UserProfile) -> Select:
    stmt = select(Dish, Restaurant).join(Restaurant, Dish.restaurant_id == Restaurant.id)

    conditions = []
    city = filters.city or profile.city
    if city:
        conditions.append(Restaurant.city == city)
    if not filters.include_closed:
        conditions.append(Restaurant.is_open.is_(True))
    if filters.cuisine:
        conditions.append(Restaurant.cuisine.ilike(filters.cuisine))
    if filters.restaurant_id:
        conditions.append(Restaurant.id == filters.restaurant_id.upper())
    if filters.max_price is not None:
        conditions.append(Dish.price <= filters.max_price)
    if filters.min_rating is not None:
        conditions.append(Restaurant.rating >= filters.min_rating)
    if filters.min_spice is not None:
        conditions.append(Dish.spice_level >= filters.min_spice)
    if filters.max_spice is not None:
        conditions.append(Dish.spice_level <= filters.max_spice)
    if filters.veg_only:
        conditions.append(Dish.veg_type == "veg")
    if filters.jain_only:
        conditions.append(Dish.jain_friendly.is_(True))
    if filters.query:
        term = f"%{filters.query.strip()}%"
        conditions.append(or_(Dish.name.ilike(term), Restaurant.name.ilike(term)))

    if conditions:
        stmt = stmt.where(and_(*conditions))
    return stmt


async def resolve_restaurant_reference(
    session: AsyncSession, reference: str, *, city: str | None = None
) -> list[Restaurant]:
    """Resolve a name the user said into actual restaurants.

    Tries, in order: exact id, exact name, name contains, and finally the
    trailing-number convention. Sample intent #6 asks to order from
    "Spice House 7", which does not exist - R007 is "Dosa Junction 7" and the
    real Spice Houses are R064 and R094 in another city. Returning every
    plausible candidate lets the caller ask instead of silently guessing.
    """
    reference = (reference or "").strip()
    if not reference:
        return []

    if re.fullmatch(r"[Rr]\d{3}", reference):
        row = await session.get(Restaurant, reference.upper())
        return [row] if row else []

    candidates: list[Restaurant] = []
    seen: set[str] = set()

    async def _collect(stmt: Select) -> None:
        for row in (await session.scalars(stmt)).all():
            if row.id not in seen:
                seen.add(row.id)
                candidates.append(row)

    exact = select(Restaurant).where(func.lower(Restaurant.name) == reference.lower())
    await _collect(exact)

    partial = select(Restaurant).where(Restaurant.name.ilike(f"%{reference}%")).limit(10)
    await _collect(partial)

    # Fall back to the "<Label> <row number>" convention.
    match = _TRAILING_INDEX.search(reference)
    if match:
        candidate_id = f"R{int(match.group(1)):03d}"
        row = await session.get(Restaurant, candidate_id)
        if row and row.id not in seen:
            seen.add(row.id)
            candidates.append(row)

    if city:
        in_city = [c for c in candidates if c.city == city]
        if in_city:
            return in_city
    return candidates


def apply_descriptors(filters: SearchFilters) -> SearchFilters:
    """Rewrite a descriptor-laden query into explicit filters.

    Filters the caller set explicitly always win - an inferred value never
    overrides something asked for directly.
    """
    name, inferred = split_descriptors(filters.query)
    if name == filters.query and not inferred:
        return filters

    from dataclasses import replace

    updates: dict[str, object] = {"query": name}
    for key, value in inferred.items():
        if getattr(filters, key) in (None, False):
            updates[key] = value
    return replace(filters, **updates)  # type: ignore[arg-type]


async def search(
    session: AsyncSession,
    user,  # noqa: ANN001 - duck-typed User row
    filters: SearchFilters,
) -> SearchOutcome:
    filters = apply_descriptors(filters)
    profile = UserProfile.from_model(user)
    user_lat, user_lng = coords_for(user)

    rows = (await session.execute(_base_query(filters, profile))).all()

    # Widen the profile's allergen set with anything the caller excluded for
    # this request only.
    effective_profile = UserProfile(
        id=profile.id,
        diet=profile.diet,
        allergens=profile.allergens | frozenset(filters.extra_exclude_allergens),
        city=profile.city,
        budget_default=profile.budget_default,
    )

    facts = [DishFacts.from_model(dish) for dish, _ in rows]
    restaurants_by_id = {r.id: r for _, r in rows}
    allowed, blocked = partition_dishes(effective_profile, facts)

    # Group surviving dishes by restaurant and attach an ETA.
    grouped: dict[str, RestaurantResult] = {}
    for dish in allowed:
        restaurant = restaurants_by_id[dish.restaurant_id]
        breakdown = eta_breakdown(
            dish.prep_minutes, restaurant.lat, restaurant.lng, user_lat, user_lng
        )
        if (
            filters.max_eta_minutes is not None
            and breakdown.total_minutes > filters.max_eta_minutes
        ):
            continue

        result = grouped.get(restaurant.id)
        if result is None:
            clean = sanitise(restaurant.description)
            result = RestaurantResult(
                id=restaurant.id,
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
                distance_km=round(breakdown.distance_km, 2),
                eta_minutes=breakdown.total_minutes,
                description=clean.text,
                description_flags=clean.flags,
            )
            grouped[restaurant.id] = result

        result.dishes.append(DishResult(dish=dish, eta_minutes=breakdown.total_minutes))
        result.eta_minutes = min(result.eta_minutes, breakdown.total_minutes)

    for result in grouped.values():
        result.dishes.sort(key=lambda d: (-d.dish.rating, d.dish.price))
        # Each restaurant carries the same base dish under several size
        # variants ("Fish Fry", "Fish Fry (Large)", ...). Showing the same
        # thing four times is noise, so keep the best-rated of each name.
        deduped: list[DishResult] = []
        seen_names: set[str] = set()
        for item in result.dishes:
            key = item.dish.name.split(" (")[0].casefold()
            if key in seen_names:
                continue
            seen_names.add(key)
            deduped.append(item)
        result.dishes = deduped[: filters.max_dishes_per_restaurant]

    ranked = sorted(
        grouped.values(), key=lambda r: (-r.rating, r.eta_minutes, r.price_band)
    )[: filters.limit]

    blocked_by_rule = summarise_blocks(blocked)
    reason = None
    if not ranked:
        reason = _explain_empty(filters, effective_profile, len(facts), blocked_by_rule)
    else:
        reason = _explain_missing_query(filters, ranked, blocked_by_rule)

    return SearchOutcome(
        restaurants=ranked,
        total_dishes_considered=len(facts),
        blocked_by_rule=blocked_by_rule,
        no_match_reason=reason,
    )


def _explain_missing_query(
    filters: SearchFilters,
    ranked: list,  # noqa: ANN001
    blocked_by_rule: dict[str, int],
) -> str | None:
    """Say so when the thing they named survived nowhere.

    A query can match restaurants while every dish that matched it is
    filtered out by the user's own diet or allergens - "egg fried rice" for
    somebody allergic to egg returns five open restaurants whose remaining
    dishes are dosas and biryanis. The payload then looks like an ordinary
    result, and the model is left to guess what happened.

    It guessed badly: given exactly this response, Genie told a user "No
    restaurants are open right now in Chennai", which was false and
    alarming. The result was ambiguous, so the fix belongs here rather than
    in a prompt telling the model to read more carefully.
    """
    wanted = (filters.query or "").strip().lower()
    if not wanted or not blocked_by_rule:
        return None
    served = any(
        wanted in dish.dish.name.lower()
        for restaurant in ranked
        for dish in restaurant.dishes
    )
    if served:
        return None
    blocked_total = sum(blocked_by_rule.values())
    rules = " and ".join(sorted(blocked_by_rule))
    return (
        f"No {wanted} is available for this profile: {blocked_total} matching "
        f"dishes were excluded by {rules}. The restaurants listed are open "
        "and safe, but none of them serves it - offer one of their dishes "
        "instead, and say why."
    )


def _explain_empty(
    filters: SearchFilters,
    profile: UserProfile,
    considered: int,
    blocked_by_rule: dict[str, int],
) -> str:
    """Say which constraint emptied the result set, so the agent can relax the
    right one instead of guessing."""
    if considered == 0:
        bits = []
        if filters.cuisine:
            bits.append(f"{filters.cuisine} food")
        if filters.max_price is not None:
            bits.append(f"under Rs {filters.max_price}")
        where = filters.city or profile.city
        what = " ".join(bits) or "anything matching that"
        return f"No open restaurant in {where} serves {what}."

    if blocked_by_rule:
        parts = []
        if blocked_by_rule.get("allergen"):
            parts.append(
                f"{blocked_by_rule['allergen']} contain "
                f"{', '.join(sorted(profile.allergens)) or 'an allergen'}"
            )
        if blocked_by_rule.get("diet"):
            parts.append(f"{blocked_by_rule['diet']} are not {profile.diet}")
        if parts:
            return (
                f"All {considered} matching dishes were ruled out: "
                + "; ".join(parts)
                + "."
            )

    if filters.max_eta_minutes is not None:
        return (
            f"Dishes matched, but none can arrive within "
            f"{filters.max_eta_minutes} minutes."
        )
    return "No dishes matched those filters."
