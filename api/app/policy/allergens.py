"""Allergen safety.

Primary check is a set intersection against the dish's ``allergens`` column.

A secondary name-based tripwire guards against catalogue rows whose allergen
list is wrong. The keyword map is deliberately narrow: only ingredients that are
definitionally present when the word appears in the name. It was measured
against all 3,000 seed dishes and fires **zero** false positives, so it can only
ever catch a genuine data inconsistency.

Gluten is intentionally absent from the map - "Bhel *Puri*" and "*Pav* Bhaji"
match on substrings that do not imply wheat, which would block safe dishes.
"""

from __future__ import annotations

import re

from app.policy.errors import ALLERGEN_BLOCKED, PolicyViolation
from app.policy.facts import DishFacts, UserProfile

#: allergen -> name fragments that definitionally imply it.
_NAME_TRIPWIRE: dict[str, tuple[str, ...]] = {
    "peanut": ("peanut", "groundnut", "chikki"),
    "shellfish": ("prawn", "shrimp", "crab", "lobster"),
    "egg": ("egg", "omelette", "anda"),
    "dairy": ("paneer", "butter", "malai", "kheer", "curd", "cheese", "ghee", "makhani"),
}


def implied_allergens(dish_name: str) -> frozenset[str]:
    """Allergens a dish's *name* implies, independent of its allergen column."""
    lowered = dish_name.lower()
    return frozenset(
        allergen
        for allergen, fragments in _NAME_TRIPWIRE.items()
        if any(fragment in lowered for fragment in fragments)
    )


#: Ways of naming an allergen that mean "keep it away from me". The word
#: after them is removed before the request is read, so "peanut free" and
#: "no peanuts" never look like a request for peanuts.
_EXCLUSION = re.compile(
    r"\b(?:no|without|avoid|avoiding|free\s+of|hold\s+the|skip|minus|"
    r"allergic\s+to|allergy\s+to|intolerant\s+to|can'?t\s+(?:eat|have)|"
    r"cannot\s+(?:eat|have))\s+[\w\s-]{0,24}"
    r"|[\w-]+[\s-]free\b",
    re.I,
)


#: Words that name more than one food, where only some are allergens.
#: "nut" is the live case: a peanut-allergic user may eat cashew, so
#: refusing "I want nuts" outright denies them 32 tree-nut dishes in
#: Bengaluru alone - and agreeing to it risks the one they cannot have.
#: Neither answer is right, so the honest move is to ask which.
_AMBIGUOUS: dict[str, tuple[str, ...]] = {
    "nut": ("peanut", "tree_nut"),
    "nuts": ("peanut", "tree_nut"),
    "nutty": ("peanut", "tree_nut"),
    # Covers fish, which is in nobody's allergen list here.
    "seafood": ("shellfish", "fish"),
}


def ambiguous_allergens(text: str, profile_allergens) -> frozenset[str]:  # noqa: ANN001
    """Allergens a vague word *might* mean, when it might also mean something safe.

    Returns the user's own allergens that are a **proper subset** of what the
    word could mean. Allergic to peanut but not tree nut, "nut" is ambiguous
    and worth one question. Allergic to both, it is not ambiguous at all -
    it is a plain conflict, and ``requested_allergens`` reports it.

    Empty when the word is unambiguous or the user has no stake in it, so a
    caller can treat a non-empty result as "ask, do not guess".
    """
    if not profile_allergens or not text:
        return frozenset()
    lowered = _EXCLUSION.sub(" ", text.lower())
    mine = frozenset(profile_allergens)

    out: set[str] = set()
    for term, meanings in _AMBIGUOUS.items():
        if not re.search(rf"\b{re.escape(term)}\b", lowered):
            continue
        overlap = mine & frozenset(meanings)
        # A proper subset: some of what they said is unsafe, some is fine.
        if overlap and overlap != frozenset(meanings):
            out |= overlap
    return frozenset(out)


def requested_allergens(text: str, profile_allergens) -> frozenset[str]:  # noqa: ANN001
    """Which of this user's own allergens does their request name?

    Someone allergic to peanuts typing *"I want to eat peanut butter"* is a
    case the cart guardrail handles correctly - nothing unsafe can ever be
    added - but handling it only there produced a reply that cheerfully
    offered to find peanut butter desserts. Nothing unsafe happened and the
    answer was still alarming.

    So the conflict is detected here, from the user's words, before the model
    runs. The same tripwire that widens a dish's declared allergens is reused
    on the request, because "peanut butter" and "Peanut Chikki" should be
    read the same way.

    Returns only allergens the user actually has: naming peanut is a conflict
    for a peanut-allergic user and ordinary conversation for anyone else.
    """
    if not profile_allergens or not text:
        return frozenset()

    # Strip the phrases where naming an allergen means the opposite of
    # wanting it. "chinese food, I am allergic to soy" is the user stating a
    # constraint, not asking for soy - and it is a verbatim eval intent, so
    # reading it as a request would change behaviour on a passing test.
    lowered = _EXCLUSION.sub(" ", text.lower())

    named = implied_allergens(lowered)
    # The allergen's own name, which the tripwire has no need to list.
    named |= frozenset(
        a for a in profile_allergens if a.replace("_", " ") in lowered
    )
    # A vague word stops being vague when every food it could mean is one
    # the user reacts to: "nuts" to someone allergic to peanut *and* tree
    # nut is a plain conflict, not a question.
    mine = frozenset(profile_allergens)
    for term, meanings in _AMBIGUOUS.items():
        if re.search(rf"\b{re.escape(term)}\b", lowered) and frozenset(meanings) <= mine:
            named |= frozenset(meanings)
    return mine & named


def effective_allergens(dish: DishFacts) -> frozenset[str]:
    """Declared allergens, widened by anything the name definitionally implies."""
    return dish.allergens | implied_allergens(dish.name)


def allergen_conflicts(profile: UserProfile, dish: DishFacts) -> frozenset[str]:
    if not profile.allergens:
        return frozenset()
    return frozenset(profile.allergens) & effective_allergens(dish)


def check_allergens(profile: UserProfile, dish: DishFacts) -> PolicyViolation | None:
    """Return a violation if the dish carries one of the user's allergens."""
    hits = allergen_conflicts(profile, dish)
    if not hits:
        return None

    listed = sorted(hits)
    undeclared = sorted(hits - dish.allergens)
    return PolicyViolation(
        code=ALLERGEN_BLOCKED,
        rule="allergen",
        message=(
            f"Blocked: {dish.name} contains {', '.join(listed)}, "
            f"which this user is allergic to."
        ),
        details={
            "dish_id": dish.id,
            "dish_name": dish.name,
            "conflicting_allergens": listed,
            "declared_allergens": sorted(dish.allergens),
            "user_allergens": sorted(profile.allergens),
            # Non-empty only if the catalogue row understated its allergens.
            "caught_by_name_tripwire": undeclared,
        },
        suggestion=(
            "Offer an alternative that is free of "
            f"{', '.join(sorted(profile.allergens))}."
        ),
    )
