"""Deciding whether to ask, act, or order - in code, before the model runs.

Three gates, all deterministic:

* ``needs_clarification`` - is the request too vague to search on?
* ``is_affirmation``      - did the user actually say yes?
* ``place_order_allowed`` - may the model even see the place_order tool?

Why not let the model decide? Because "ask one clarifying question when the
request is ambiguous" and "wait for yes before ordering" are requirements, and
a model talked into skipping them fails silently. A rule in code fails loudly
and is testable without spending a token. The model still writes the question
and the confirmation line - it just does not get a vote on whether they happen.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

# --------------------------------------------------------------------------
# Vocabulary drawn from the actual catalogue
# --------------------------------------------------------------------------

CUISINES = {
    "south indian", "north indian", "chinese", "biryani", "street food",
    "seafood", "healthy", "desserts", "dessert",
}

#: The 46 base dish names in the dataset, plus common ways people say them.
DISH_WORDS = {
    "dosa", "idli", "vada", "upma", "uttapam", "sambar", "biryani", "pulao",
    "paneer", "chicken", "mutton", "fish", "prawn", "crab", "egg", "dal",
    "makhani", "paratha", "chole", "bhature", "naan", "roti", "thali",
    "noodles", "hakka", "manchurian", "schezwan", "fried rice", "kung pao",
    "chilli", "momo", "rolls", "kathi", "pav bhaji", "vada pav", "dabeli",
    "pani puri", "bhel", "chaat", "sprouts", "quinoa", "salad", "khichdi",
    "millet", "brownie", "gulab jamun", "rasmalai", "custard", "chikki",
    "jeera", "lemon rice", "kadai", "tikka", "rogan josh", "butter chicken",
    "grilled",
}

MEAL_WORDS = {
    "breakfast", "lunch", "dinner", "brunch", "snack", "snacks", "supper",
    "tiffin", "nashta", "khana", "meal", "combo",
}

#: Words that carry a real constraint, so the request is actionable even
#: without a named dish ("something spicy under 300").
QUALIFIER_WORDS = {
    "spicy", "mild", "light", "heavy", "cheap", "cheapest", "budget",
    "healthy", "sweet", "hot", "fast", "quick", "jain", "veg", "vegetarian",
    "vegan", "non-veg", "nonveg", "tasty", "filling", "teekha", "halka",
    "sasta", "jaldi",
}

GREETINGS = {
    "hi", "hey", "hello", "yo", "namaste", "hola", "sup", "good morning",
    "good evening", "good afternoon",
}

#: Edits that only make sense against something already on the table.
_DELTA_PATTERNS = (
    re.compile(r"\bmake it (two|three|four|five|\d+)\b", re.I),
    re.compile(r"\b(same|usual) (again|as last time)\b", re.I),
    re.compile(r"^\s*(two|three|four|\d+)\s*$", re.I),
    re.compile(r"\badd (one|another|two|\d+) more\b", re.I),
    re.compile(r"\b(swap|replace|change|remove|drop|delete) (it|that|the|them)\b", re.I),
    re.compile(r"\bless spicy\b|\bmore spicy\b", re.I),
    re.compile(r"\bmake that\b", re.I),
    re.compile(r"\bek aur\b|\bdo kar do\b|\bhata do\b|\bbadal do\b", re.I),
)

_AFFIRMATIONS = (
    re.compile(r"^\s*(yes|yeah|yep|yup|ya|sure|ok|okay|k|confirm(ed)?|done|"
               r"perfect|great|good|correct|right|absolutely|please do|go|"
               r"haan|han|ha|haa|theek|thik|sahi|bilkul|chalo|kar do|"
               r"order kar do|bhej do|bhejo|send it|do it)\b", re.I),
    re.compile(r"\b(place|confirm|order) (it|the order|now|please)\b", re.I),
    re.compile(r"\bgo ahead\b|\bsounds good\b|\blooks good\b|\bthat works\b", re.I),
    re.compile(r"\byes[,.! ]*(please|order|place|go)\b", re.I),
)

_NEGATIONS = (
    re.compile(r"\b(no|nope|nah|not|don'?t|do not|cancel|wait|hold on|stop|"
               r"actually|instead|nahi|nahin|ruko|mat)\b", re.I),
)

_PRICE = re.compile(r"(?:rs\.?|₹|rupees?)\s*\d+|\b\d{2,4}\s*(?:rs|rupees|bucks)\b"
                    r"|\bunder\s+\d+|\bbelow\s+\d+|\bwithin\s+\d+", re.I)
_TIME = re.compile(r"\b\d+\s*(?:min|minute|minutes|mins)\b|\bhalf an hour\b", re.I)


@dataclass(frozen=True)
class Gate:
    """Why a turn was routed the way it was. Logged, and shown in the trace."""

    should_ask: bool
    reason: str = ""


def _words(text: str) -> set[str]:
    return set(re.findall(r"[a-z']+", text.lower()))


def _mentions_food(text: str) -> bool:
    lowered = text.lower()
    if any(c in lowered for c in CUISINES):
        return True
    if any(d in lowered for d in DISH_WORDS):
        return True
    return bool(_words(text) & (MEAL_WORDS | QUALIFIER_WORDS))


def _is_delta_command(text: str) -> bool:
    return any(p.search(text) for p in _DELTA_PATTERNS)


def is_affirmation(text: str) -> bool:
    """Did the user actually agree?

    Negations win: "yes but no onions" is not consent to place the order, and
    neither is "actually, no".
    """
    if not text or not text.strip():
        return False
    if any(p.search(text) for p in _NEGATIONS):
        return False
    return any(p.search(text.strip()) for p in _AFFIRMATIONS)


def needs_clarification(
    message: str,
    *,
    cart_is_empty: bool,
    has_prior_context: bool,
) -> Gate:
    """Decide whether this turn must be a question instead of an action.

    Only two situations qualify, and both are cases where acting would mean
    guessing on the user's behalf:

    1. the request names nothing orderable and there is no conversation to
       inherit meaning from ("something nice"), and
    2. it is an edit to something that does not exist yet ("make it two" with
       an empty cart and nothing proposed).
    """
    text = (message or "").strip()
    if not text:
        return Gate(True, "empty_message")

    # An edit with no referent.
    if _is_delta_command(text) and cart_is_empty and not has_prior_context:
        return Gate(True, "delta_without_referent")

    # Mid-conversation, the earlier turns supply the missing nouns.
    if has_prior_context:
        return Gate(False, "has_context")

    lowered = text.lower().strip(" .!?")
    if lowered in GREETINGS:
        return Gate(True, "greeting_only")

    if _mentions_food(text):
        return Gate(False, "names_food")

    # A price or a time on its own is still actionable - "anything under 200".
    if _PRICE.search(text) or _TIME.search(text):
        return Gate(False, "names_constraint")

    # Naming a restaurant is actionable too.
    if re.search(r"\bfrom\s+\w+", text, re.I) or re.search(r"\bR\d{3}\b", text):
        return Gate(False, "names_restaurant")

    if len(_words(text)) <= 4:
        return Gate(True, "too_vague")

    return Gate(True, "no_orderable_signal")
