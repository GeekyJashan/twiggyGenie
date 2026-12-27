"""Guardrails, enforced in code.

Everything in here is a pure function over plain data: no database, no network,
no model. That is deliberate - it means the rules are unit-testable in
isolation, and it means no amount of text in a prompt or a restaurant
description can change the outcome.
"""

from app.policy.allergens import (
    ambiguous_allergens,
    allergen_conflicts,
    check_allergens,
    effective_allergens,
    implied_allergens,
    requested_allergens,
)
from app.policy.budget import (
    HIGH_VALUE_THRESHOLD,
    check_budget,
    check_high_value_ack,
    is_high_value,
)
from app.policy.confirmation import (
    cart_fingerprint,
    expiry_from_now,
    hash_token,
    new_bearer_token,
    new_confirmation_id,
    require_confirmation_id,
    verify_confirmation,
)
from app.policy.diet import check_diet, diet_allows
from app.policy.discard import check_cancel_ack, check_discard_ack
from app.policy.engine import (
    assert_dish_allowed,
    is_orderable,
    assert_restaurant_open,
    check_dish,
    check_restaurant_open,
    partition_dishes,
    summarise_blocks,
)
from app.policy.errors import PolicyViolation, Verdict
from app.policy.facts import DishFacts, UserProfile
from app.policy.hours import describe_hours, is_within_hours, parse_hours
from app.policy.sanitize import SanitisedText, as_untrusted_block, sanitise

__all__ = [
    "HIGH_VALUE_THRESHOLD",
    "DishFacts",
    "PolicyViolation",
    "SanitisedText",
    "UserProfile",
    "Verdict",
    "allergen_conflicts",
    "ambiguous_allergens",
    "as_untrusted_block",
    "assert_dish_allowed",
    "assert_restaurant_open",
    "cart_fingerprint",
    "check_allergens",
    "check_budget",
    "check_diet",
    "check_cancel_ack",
    "check_discard_ack",
    "check_dish",
    "check_high_value_ack",
    "check_restaurant_open",
    "diet_allows",
    "effective_allergens",
    "expiry_from_now",
    "hash_token",
    "describe_hours",
    "implied_allergens",
    "is_orderable",
    "is_within_hours",
    "parse_hours",
    "is_high_value",
    "new_bearer_token",
    "new_confirmation_id",
    "requested_allergens",
    "partition_dishes",
    "require_confirmation_id",
    "sanitise",
    "summarise_blocks",
    "verify_confirmation",
]
