"""Diet compatibility.

Keyed off the structured ``veg_type`` / ``jain_friendly`` columns, never off the
dish name. The dataset was audited for this: 0 of 3,000 dishes have a name that
contradicts its ``veg_type``, and all 768 Jain-friendly dishes are also
``veg``. Name parsing would add nothing and would misfire (``Veg Thali`` sits on
a Seafood menu; ``Fish Fry`` is not shellfish).
"""

from __future__ import annotations

from app.policy.errors import DIET_BLOCKED, PolicyViolation
from app.policy.facts import DishFacts, UserProfile

#: diet -> the veg_type values it permits.
_ALLOWED_VEG_TYPES: dict[str, frozenset[str]] = {
    "veg": frozenset({"veg"}),
    "jain": frozenset({"veg"}),  # plus jain_friendly, checked below
    "eggetarian": frozenset({"veg", "egg"}),
    "nonveg": frozenset({"veg", "egg", "nonveg"}),
}

_HUMAN: dict[str, str] = {
    "veg": "vegetarian",
    "jain": "Jain",
    "eggetarian": "eggetarian",
    "nonveg": "non-vegetarian",
}


def diet_allows(diet: str, dish: DishFacts) -> bool:
    allowed = _ALLOWED_VEG_TYPES.get(diet, _ALLOWED_VEG_TYPES["nonveg"])
    if dish.veg_type not in allowed:
        return False
    if diet == "jain" and not dish.jain_friendly:
        return False
    return True


def check_diet(profile: UserProfile, dish: DishFacts) -> PolicyViolation | None:
    """Return a violation if the dish breaks the profile's diet, else None."""
    if diet_allows(profile.diet, dish):
        return None

    label = _HUMAN.get(profile.diet, profile.diet)
    if profile.diet == "jain" and dish.veg_type == "veg":
        reason = f"{dish.name} is vegetarian but not Jain-friendly"
    else:
        reason = f"{dish.name} is {dish.veg_type}"

    return PolicyViolation(
        code=DIET_BLOCKED,
        rule="diet",
        message=f"Blocked: {reason}, and this user is {label}.",
        details={
            "dish_id": dish.id,
            "dish_name": dish.name,
            "dish_veg_type": dish.veg_type,
            "dish_jain_friendly": dish.jain_friendly,
            "user_diet": profile.diet,
        },
        suggestion=(
            "Search again with the user's diet applied and offer a compliant dish."
        ),
    )
