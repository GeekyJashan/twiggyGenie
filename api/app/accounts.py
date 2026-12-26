"""User creation and profile updates.

Profiles are normalised here, in one place, because the policy engine trusts
whatever lands in the row: an unrecognised allergen string would silently never
match a dish and quietly disable the guardrail.
"""

from __future__ import annotations

import secrets
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.commerce.eta import CITY_CENTRES
from app.models import KNOWN_ALLERGENS, Diet, User
from app.policy import PolicyViolation
from app.security import hash_password

VALID_DIETS = {d.value for d in Diet}


def normalise_diet(value: str | None) -> str:
    if value is None:
        return Diet.NONVEG.value
    cleaned = str(value).strip().lower()
    aliases = {
        "vegetarian": "veg",
        "non-veg": "nonveg",
        "non_veg": "nonveg",
        "non-vegetarian": "nonveg",
        "egg": "eggetarian",
        "eggitarian": "eggetarian",
    }
    cleaned = aliases.get(cleaned, cleaned)
    if cleaned not in VALID_DIETS:
        raise PolicyViolation(
            code="invalid_profile",
            rule="validation",
            message=f"Unknown diet {value!r}. Use one of: {', '.join(sorted(VALID_DIETS))}.",
        )
    return cleaned


def normalise_allergens(values: Any) -> list[str]:
    """Reject unknown allergens loudly rather than storing a string that can
    never match anything."""
    if not values:
        return []
    if isinstance(values, str):
        values = [values]

    cleaned: list[str] = []
    unknown: list[str] = []
    aliases = {
        "nuts": "tree_nut",
        "treenut": "tree_nut",
        "tree nut": "tree_nut",
        "tree-nut": "tree_nut",
        "peanuts": "peanut",
        "groundnut": "peanut",
        "milk": "dairy",
        "lactose": "dairy",
        "wheat": "gluten",
        "eggs": "egg",
        "prawn": "shellfish",
        "shrimp": "shellfish",
        "seafood": "shellfish",
        "soya": "soy",
    }
    for raw in values:
        item = str(raw).strip().lower().replace(" ", "_")
        item = aliases.get(item, aliases.get(str(raw).strip().lower(), item))
        if item in KNOWN_ALLERGENS:
            if item not in cleaned:
                cleaned.append(item)
        else:
            unknown.append(str(raw))

    if unknown:
        raise PolicyViolation(
            code="invalid_profile",
            rule="validation",
            message=(
                f"Unknown allergen(s): {', '.join(unknown)}. "
                f"Supported: {', '.join(sorted(KNOWN_ALLERGENS))}."
            ),
        )
    return cleaned


def normalise_city(value: str | None) -> str:
    if not value:
        return "Bengaluru"
    cleaned = str(value).strip().title()
    aliases = {"Bangalore": "Bengaluru", "Bombay": "Mumbai", "Madras": "Chennai",
               "New Delhi": "Delhi"}
    cleaned = aliases.get(cleaned, cleaned)
    if cleaned not in CITY_CENTRES:
        raise PolicyViolation(
            code="invalid_profile",
            rule="validation",
            message=(
                f"Twiggy does not deliver in {value!r}. "
                f"Cities: {', '.join(sorted(CITY_CENTRES))}."
            ),
        )
    return cleaned


async def create_user(
    session: AsyncSession,
    *,
    email: str | None = None,
    password: str | None = None,
    display_name: str = "Guest",
    city: str | None = None,
    address_line: str = "Home",
    diet: str | None = None,
    allergens: Any = None,
    budget: int | None = None,
    is_eval: bool = False,
) -> User:
    city_value = normalise_city(city)
    lat, lng = CITY_CENTRES[city_value]

    if email:
        existing = await session.scalar(
            select(User).where(func.lower(User.email) == email.strip().lower())
        )
        if existing is not None:
            raise PolicyViolation(
                code="email_taken",
                rule="validation",
                message="An account with that email already exists.",
            )

    user = User(
        email=(email or f"eval+{secrets.token_hex(8)}@twiggy.local").strip().lower(),
        password_hash=hash_password(password) if password else None,
        display_name=display_name or "Guest",
        city=city_value,
        address_line=address_line or "Home",
        lat=lat,
        lng=lng,
        diet=normalise_diet(diet),
        allergens=normalise_allergens(allergens),
        budget_default=int(budget) if budget else None,
        is_eval=is_eval,
    )
    session.add(user)
    await session.flush()
    return user


async def update_profile(session: AsyncSession, user: User, **fields: Any) -> User:
    if "city" in fields and fields["city"]:
        user.city = normalise_city(fields["city"])
        user.lat, user.lng = CITY_CENTRES[user.city]
    if "address_line" in fields and fields["address_line"]:
        user.address_line = str(fields["address_line"])
    if "diet" in fields and fields["diet"]:
        user.diet = normalise_diet(fields["diet"])
    if "allergens" in fields and fields["allergens"] is not None:
        user.allergens = normalise_allergens(fields["allergens"])
    if "budget" in fields:
        user.budget_default = int(fields["budget"]) if fields["budget"] else None
    if "display_name" in fields and fields["display_name"]:
        user.display_name = str(fields["display_name"])
    await session.flush()
    return user
