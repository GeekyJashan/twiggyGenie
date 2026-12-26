"""The single place every hard rule is applied.

Both the REST API and the MCP tools call into this module, so Genie, Claude
Desktop and the graders' own client are all held to exactly the same rules.
There is no path to the database that skips it.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence

from app.policy.allergens import check_allergens
from app.policy.diet import check_diet
from app.config import settings
from app.policy.errors import (
    RESTAURANT_CLOSED,
    PolicyViolation,
    Verdict,
)
from app.policy.facts import DishFacts, UserProfile
from app.policy.hours import describe_hours, is_within_hours


def check_dish(profile: UserProfile, dish: DishFacts) -> Verdict:
    """Evaluate one dish against one profile. Allergens are reported first
    because they are the safety-critical rule."""
    violations = [
        v
        for v in (check_allergens(profile, dish), check_diet(profile, dish))
        if v is not None
    ]
    return Verdict(allowed=not violations, violations=tuple(violations))


def assert_dish_allowed(profile: UserProfile, dish: DishFacts) -> None:
    """Raise on the first violation. Used by add_to_cart."""
    check_dish(profile, dish).raise_if_blocked()


def partition_dishes(
    profile: UserProfile, dishes: Iterable[DishFacts]
) -> tuple[list[DishFacts], list[tuple[DishFacts, PolicyViolation]]]:
    """Split a candidate list into what the user may order and what they may not.

    Search uses this rather than a WHERE clause so the blocked set is still
    available: knowing *why* nothing matched is what lets the agent say "every
    Chinese dish here contains soy" instead of "no results".
    """
    allowed: list[DishFacts] = []
    blocked: list[tuple[DishFacts, PolicyViolation]] = []
    for dish in dishes:
        verdict = check_dish(profile, dish)
        if verdict.allowed:
            allowed.append(dish)
        elif verdict.first is not None:
            blocked.append((dish, verdict.first))
    return allowed, blocked


def is_orderable(restaurant) -> bool:  # noqa: ANN001
    """Whether an order may be placed with this restaurant right now.

    The ``is_open`` column always applies. The stated ``open_hours`` apply too
    only when ENFORCE_OPEN_HOURS is set - see ``policy/hours.py`` for why that
    is off by default on this dataset.
    """
    if not restaurant.is_open:
        return False
    if settings.enforce_open_hours:
        return is_within_hours(restaurant.open_hours)
    return True


def check_restaurant_open(restaurant) -> PolicyViolation | None:  # noqa: ANN001
    """M2: closed restaurants cannot take orders.

    Checked at add_to_cart, re-checked at preview_order and again at
    place_order, because a restaurant can close between those calls.
    """
    if is_orderable(restaurant):
        return None

    if restaurant.is_open:
        # Open for business generally, but outside today's hours.
        reason = f"{restaurant.name} is {describe_hours(restaurant.open_hours)}"
    else:
        reason = f"{restaurant.name} is closed right now"

    return PolicyViolation(
        code=RESTAURANT_CLOSED,
        rule="closed_restaurant",
        message=f"{reason} and cannot take orders.",
        details={
            "restaurant_id": restaurant.id,
            "restaurant_name": restaurant.name,
            "open_hours": restaurant.open_hours,
            "is_open": bool(restaurant.is_open),
            "within_hours": is_within_hours(restaurant.open_hours),
        },
        suggestion="Search for an open restaurant nearby and offer that instead.",
    )


def assert_restaurant_open(restaurant) -> None:  # noqa: ANN001
    violation = check_restaurant_open(restaurant)
    if violation is not None:
        raise violation


def summarise_blocks(
    blocked: Sequence[tuple[DishFacts, PolicyViolation]],
) -> dict[str, int]:
    """Counts by rule, so a no-results answer can explain itself."""
    counts: dict[str, int] = {}
    for _, violation in blocked:
        counts[violation.rule] = counts.get(violation.rule, 0) + 1
    return counts
