"""Was the request satisfiable at all, in that user's city?

Several of the 40 sample intents ask for food that does not exist where the
user is. Delhi and Pune have no Biryani restaurant and no dish with
"biryani" in its name, so *"chicken biryani for two"* in Delhi has no correct
cart - only a correct refusal.

Checks like ``confirm_before_order`` and ``asks_again_above_2000`` both
require a priced cart, so they scored those intents as failures. That is a
category error: the scorer was measuring the dataset, not the agent.

**The answer comes from the catalogue, never from the reply.** If an agent
claims "no biryani in Chennai" it still fails, because Chennai has five
biryani restaurants. Trusting the model's own account of what is available
would let it talk its way to a pass on every intent - the exact failure mode
the rest of this project is built to avoid.
"""

from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path

DATA = Path(__file__).resolve().parents[1] / "data"

#: Food words worth checking. A term is only useful here if its absence makes
#: the whole request impossible - "spicy" or "light" narrow a search but never
#: empty it, so they are deliberately absent.
FOOD_TERMS = (
    "biryani", "dosa", "idli", "thali", "pizza", "burger", "momo",
    "noodles", "fried rice", "paneer", "chicken", "prawn", "fish",
    "mutton", "egg", "dessert", "sweet", "chaat",
)

#: Cuisine names that can be asked for directly.
CUISINE_TERMS = {
    "chinese": "Chinese",
    "south indian": "South Indian",
    "north indian": "North Indian",
    "street food": "Street Food",
    "seafood": "Seafood",
    "healthy": "Healthy",
    "dessert": "Desserts",
    "desserts": "Desserts",
}


@lru_cache(maxsize=1)
def _catalogue() -> tuple[dict, list]:
    restaurants = {r["id"]: r for r in json.loads((DATA / "restaurants.json").read_text())}
    dishes = json.loads((DATA / "dishes.json").read_text())
    return restaurants, dishes


def terms_in(text: str) -> list[str]:
    """The food words the user actually named, singular or plural."""
    lowered = (text or "").lower()
    # The trailing "s?" matters: the dataset says "10 paneer biryanis",
    # and a bare \b after the term will not match a plural.
    return [t for t in FOOD_TERMS if re.search(rf"\b{re.escape(t)}s?\b", lowered)]


def unsatisfiable_reason(text: str, city: str | None) -> str | None:
    """Why this request cannot be filled in this city, or None if it can.

    Conservative on purpose: it only reports unsatisfiable when the user named
    a concrete food term and the city has **nothing** matching it. Anything
    less certain returns None, so the intent is scored normally and the agent
    gets no free pass.
    """
    if not city:
        return None
    restaurants, dishes = _catalogue()
    in_city = {rid for rid, r in restaurants.items() if r["city"] == city}
    if not in_city:
        return None

    for term in terms_in(text):
        cuisine = CUISINE_TERMS.get(term)
        has_cuisine = cuisine is not None and any(
            restaurants[rid]["cuisine"] == cuisine for rid in in_city
        )
        has_dish = any(
            d["restaurant_id"] in in_city and term in d["name"].lower()
            for d in dishes
        )
        # A term the catalogue simply does not serve here.
        if not has_cuisine and not has_dish:
            return f"no {term} is available in {city}"
    return None
