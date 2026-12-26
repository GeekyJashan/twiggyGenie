"""Plain data the policy engine reasons over.

Deliberately decoupled from SQLAlchemy so every rule is a pure function that a
unit test can call without a database.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class DishFacts:
    id: str
    name: str
    veg_type: str  # veg | egg | nonveg
    jain_friendly: bool
    allergens: frozenset[str]
    price: int
    spice_level: int = 0
    prep_minutes: int = 0
    rating: float = 0.0
    restaurant_id: str = ""

    @classmethod
    def from_model(cls, dish) -> DishFacts:  # noqa: ANN001 - duck-typed ORM row
        return cls(
            id=dish.id,
            name=dish.name,
            veg_type=dish.veg_type,
            jain_friendly=bool(dish.jain_friendly),
            allergens=frozenset(dish.allergens or ()),
            price=dish.price,
            spice_level=dish.spice_level,
            prep_minutes=dish.prep_minutes,
            rating=float(dish.rating or 0.0),
            restaurant_id=dish.restaurant_id,
        )


@dataclass(frozen=True)
class UserProfile:
    """The constraints that follow the user, not the request."""

    id: str = ""
    diet: str = "nonveg"
    allergens: frozenset[str] = field(default_factory=frozenset)
    city: str = "Bengaluru"
    budget_default: int | None = None

    @classmethod
    def from_model(cls, user) -> UserProfile:  # noqa: ANN001 - duck-typed ORM row
        return cls(
            id=user.id,
            diet=user.diet,
            allergens=frozenset(user.allergens or ()),
            city=user.city,
            budget_default=user.budget_default,
        )
