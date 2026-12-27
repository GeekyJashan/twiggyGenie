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

#: Phrases that mean "you decide" - vague, but still actionable, because past
#: orders supply the missing noun. Asking a returning user what they want when
#: they have ordered the same thing five times is worse service, not safer.
_DEFER_TO_HISTORY = (
    re.compile(r"\b(the\s+)?usual\b", re.I),
    re.compile(r"\bsame (as )?(last time|again|thing)\b", re.I),
    re.compile(r"\border (me )?(the )?same\b", re.I),
    re.compile(r"\bwhat I (always|usually) (get|order|have)\b", re.I),
    re.compile(r"\bsurprise me\b", re.I),
    re.compile(r"\broz wala\b|\bhamesha wala\b", re.I),
)


#: Vague on their face, but answerable the moment the user has an order
#: history - "what should I eat" has no answer for a new user and an
#: obvious one for somebody with eight orders on file.
_ANSWERABLE_FROM_HISTORY = (
    re.compile(r"\bwhat (should|shall|can|do) i (eat|order|have|get)\b", re.I),
    re.compile(r"\bwhat do you (recommend|suggest)\b", re.I),
    re.compile(r"\b(according|acc) to my (taste|preference)", re.I),
    re.compile(r"\bmy (taste|preference)s?\b", re.I),
    re.compile(r"\brecommend (me )?something\b", re.I),
    re.compile(r"\bsomething i (would )?like\b", re.I),
    re.compile(r"\bpick (something )?for me\b|\byou (choose|decide|pick)\b", re.I),
)


def defers_to_history(text: str, *, has_order_history: bool = False) -> bool:
    """Whether the request leans on what the user ordered before.

    ``has_order_history`` matters because the same sentence changes meaning
    with it. "What should I eat?" from a new user is genuinely unanswerable
    and deserves a question; from someone with eight past orders it is a
    request for a recommendation, and get_preferences can answer it. Asking
    a returning customer what they feel like, when they have ordered the
    same dish five times, is worse service rather than safer service.
    """
    text = text or ""
    if any(p.search(text) for p in _DEFER_TO_HISTORY):
        return True
    return has_order_history and any(
        p.search(text) for p in _ANSWERABLE_FROM_HISTORY
    )

#: Direct commands about the cart or an order. Short, so the word-count
#: heuristic reads them as vague, but each one names exactly what to do -
#: "clear cart" sent the agent down the clarify path, where it had no tools
#: and told the user it had emptied a cart it could not touch.
_COMMANDS = (
    re.compile(r"\b(clear|empty|reset|wipe)\b.*\b(cart|order|basket)\b", re.I),
    re.compile(r"\b(cart|basket)\b.*\b(clear|empty|khali)\b", re.I),
    re.compile(r"\bstart (over|again|fresh)\b", re.I),
    re.compile(r"\b(show|view|what.?s in|check)\b.*\b(cart|basket|order)\b", re.I),
    re.compile(r"\b(track|where.?s)\b.*\b(order|delivery|food)\b", re.I),
    # Order history. "tell me my past orders" used to reach the clarify path,
    # which has no tools, and the model answered "I don't have access to your
    # past orders" - a confident falsehood about its own capabilities, from a
    # question the database can answer. The verb list matters: the pattern
    # above only fired on show/view/check, and nobody says "check my orders".
    re.compile(
        r"\b(tell|list|show|what|which|see|view|read|recall|remind)\b.{0,30}"
        r"\b(past|previous|last|recent|earlier|old|usual|history)\b.{0,20}"
        r"\b(order|orders|meal|meals|food)\b",
        re.I,
    ),
    re.compile(r"\b(past|previous|recent|order)\s+(order|history)\b", re.I),
    # "what did I order last time" - here "order" is the verb and the time
    # word trails it, so the pattern above cannot see it.
    re.compile(
        r"\b(order|ordered|have|had|got|ate|bought)\b.{0,25}"
        r"\b(last\s+time|before|previously|earlier|last\s+week|yesterday)\b",
        re.I,
    ),
    # Bare "past orders" is two words and would otherwise be dismissed as
    # too short to act on.
    re.compile(r"^\s*(my\s+)?(past|previous|recent|old)\s+orders?\s*[.?!]*\s*$", re.I),
    re.compile(r"^\s*(my\s+)?order\s+history\s*[.?!]*\s*$", re.I),
    re.compile(r"\border\s+(it|that|the\s+same|usual)\s+again\b", re.I),
    re.compile(r"\b(reorder|re-order)\b", re.I),
    re.compile(r"\bcancel\b.*\border\b|\border\b.*\bcancel\b", re.I),
    re.compile(r"\b(remove|delete|drop)\b", re.I),
    re.compile(r"\bcart khali\b|\bhata do\b|\bcancel kar do\b", re.I),
)


def is_command(text: str) -> bool:
    """Whether the message is a direct instruction rather than a request for
    a recommendation. Commands are always actionable."""
    return any(p.search(text or "") for p in _COMMANDS)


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
    has_order_history: bool = False,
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

    # A direct command names its own object - never send it to clarify.
    if is_command(text):
        return Gate(False, "direct_command")

    # "my usual" is vague on its face but fully actionable: the history
    # names the dish. So is "what should I eat" - once there *is* a
    # history to answer from. Treated as act so the agent can offer
    # something instead of asking a returning customer to start over.
    if defers_to_history(text, has_order_history=has_order_history):
        return Gate(False, "defers_to_history")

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


# --------------------------------------------------------------------------
# Spending caps the user stated in words
# --------------------------------------------------------------------------

#: Ways people put a ceiling on one order. Hinglish included, because the app
#: answers in Hinglish and "300 ke andar" is how the request actually arrives.
_BUDGET_PATTERNS = (
    re.compile(r"\b(?:under|below|less\s+than|within|upto|up\s+to|max(?:imum)?|at\s+most|budget\s+(?:of|is)?)\s*(?:rs\.?|₹|inr)?\s*(\d{2,5})\b", re.I),
    re.compile(r"(?:rs\.?|₹|inr)\s*(\d{2,5})\s*(?:ke\s+andar|tak|se\s+kam|or\s+less|or\s+under)\b", re.I),
    re.compile(r"\b(\d{2,5})\s*(?:ke\s+andar|tak|se\s+kam|or\s+less|or\s+under)\b", re.I),
    re.compile(r"\bfor\s*(?:rs\.?|₹|inr)\s*(\d{2,5})\b", re.I),
    re.compile(r"\bfor\s+(\d{2,5})\s*(?:rs|rupees|bucks)\b", re.I),
    re.compile(r"\bfor\s+(\d{2,5})\b", re.I),
)

#: "for 2" is two people, not two rupees. Nothing in the catalogue costs less
#: than this, so a smaller number after a bare "for" is a headcount and the
#: cap is ignored rather than guessed at.
_MIN_PLAUSIBLE_BUDGET = 50


def stated_budget(text: str) -> int | None:
    """The spending cap the user named for *this* order, or None.

    Read from the user's own words rather than left to the model, because
    ``preview_order``'s hard budget check only fires when something passes it
    a cap - and a model that forgets to pass one turns a guardrail into a
    decoration. The parse is deliberately narrow: a number it is not sure
    about is no cap at all, which leaves the behaviour exactly as it was
    rather than inventing a limit the user never set.
    """
    if not text:
        return None
    for pattern in _BUDGET_PATTERNS:
        match = pattern.search(text)
        if match:
            value = int(match.group(1))
            if value >= _MIN_PLAUSIBLE_BUDGET:
                return value
    return None


# --------------------------------------------------------------------------
# "Swap that for X" - replacement the user asked for in words
# --------------------------------------------------------------------------

#: Explicit replace verbs only. "I'd rather have a dosa" is a preference;
#: "swap that for a dosa" is an instruction, and only the second one is
#: consent to lose what is in the cart.
_REPLACEMENT_PATTERNS = (
    re.compile(r"\bswap\s+(?:that|it|this|the\s+\w+)\s+(?:for|with)\b", re.I),
    re.compile(r"\breplace\s+(?:that|it|this|the\s+\w+)\s+with\b", re.I),
    re.compile(r"\bchange\s+(?:that|it|this)\s+to\b", re.I),
    re.compile(r"\b(?:get|make)\s+(?:me\s+)?(?:it\s+)?.{1,40}\s+instead\b", re.I),
    re.compile(r"\bstart\s+(?:over|fresh)\s+with\b", re.I),
    re.compile(r"\b(?:scrap|drop|cancel)\s+(?:that|it|this)\b.{0,30}\b(?:and|get|add|order)\b", re.I),
)


def states_cart_replacement(text: str) -> bool:
    """Did the user ask, in words, to replace what is in the cart?

    Clearing a cart needs the user's consent (``policy/discard.py``). Usually
    that means asking. But "swap that for the Pani Puri" *is* the asking -
    the user named the thing to remove and the thing to put in its place, and
    coming back with "shall I drop the dosa?" makes them say the same thing
    twice. The swap chips in the web app send exactly this sentence, so
    treating it as a question turned a one-click affordance into a dead end.

    Read in code, from the user's own words, for the same reason the budget
    cap is: a model deciding for itself when consent exists is precisely the
    failure this guardrail was built to stop.

    Deliberately narrow. It only recognises an explicit replace instruction,
    and the caller must still check that "that" is unambiguous - see
    ``_call_tool``, which requires a single-item cart before acting on it.
    """
    if not text:
        return False
    return any(pattern.search(text) for pattern in _REPLACEMENT_PATTERNS)
