"""Checking what the reply claims against what actually happened.

Genie told a user *"Cancelled. Your order has been stopped and won\'t be
prepared."* having made **zero tool calls**. The order was still out for
delivery, the side panel said so, and the two disagreed. The user believed
the sentence, because that is the part written in their language.

It is the same failure as the old `clear_cart` bug, and the same lesson:
the prompt already carries a rule against this, but only on the clarify
path, and a rule the model can simply not follow is not a guarantee.

So the claim is checked against the world. A reply may only say an order
was cancelled if an order is actually cancelled - verified from the
database, not from the model\'s account of itself. Everything here is a
pure function over the reply text plus the state; the lookup lives in
``genie.py`` so this module stays testable with no I/O.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

#: Phrases that assert a state change the user will act on. Deliberately
#: narrow: these are claims of a *completed* action, not offers ("shall I
#: cancel it?") or questions, which must never be flagged.
_CANCELLED = re.compile(
    r"\b(?:have\s+)?cancell?ed\b|\bhas been (?:cancell?ed|stopped)\b"
    r"|\bcall(?:ed)? off\b|\bstopped (?:your|the) order\b",
    re.I,
)
_CLEARED = re.compile(
    r"\b(?:cart (?:is|has been) (?:now )?(?:empty|cleared))\b"
    r"|\b(?:I(?:'ve| have)? )?(?:cleared|emptied) (?:your |the )?cart\b",
    re.I,
)
_PLACED = re.compile(
    r"\border (?:is )?(?:placed|confirmed)\b|\b(?:I(?:'ve| have)? )?placed "
    r"(?:your|the) order\b|\bon (?:its|the) way\b",
    re.I,
)

#: A question is a proposal, not a claim. "Shall I cancel it?" contains
#: "cancel" and asserts nothing.
_PROPOSAL = re.compile(
    r"\b(?:shall|should|would you like|do you want|want me to|can I)\b", re.I
)


#: An offer to place the order. This is the one *proposal* the server has
#: to inspect rather than ignore, because it is a promise about state: it
#: tells the user a priced bill exists and all that remains is their yes.
#:
#: Narrow on purpose. "Shall I add it?" is not here - that is a different
#: (and separately forbidden) mistake, and repairing it would mean guessing
#: which dish they meant.
_OFFERS_TO_PLACE = re.compile(
    r"\b(?:shall|should|can|may|want me to|would you like me to)\s+"
    r"(?:i\s+)?place\b"
    r"|\bready\s+to\s+place\b"
    r"|\bplace\s+(?:it|this|that|the\s+order|your\s+order)\s*\?"
    r"|\bgo\s+ahead\s+and\s+place\b",
    re.I,
)


def offers_to_place(reply: str) -> bool:
    """Does this reply ask the user to approve placing the order?

    Pure text. Whether the offer is *honest* depends on the database, which
    the caller checks - this only answers whether a promise was made.
    """
    return bool(reply) and bool(_OFFERS_TO_PLACE.search(reply))


@dataclass(frozen=True)
class WorldState:
    """The facts a claim can be checked against."""

    cart_is_empty: bool
    has_cancelled_order: bool
    has_live_order: bool


def false_claim(reply: str, state: WorldState) -> str | None:
    """The correction a reply needs, or None when it is honest.

    Only outright contradictions are reported. Saying nothing about an
    action is fine; saying it happened when it did not is not.
    """
    if not reply:
        return None

    # Strip sentences that are proposals before looking for assertions.
    assertions = " ".join(
        s for s in re.split(r"(?<=[.!?])\s+", reply) if not _PROPOSAL.search(s)
    )
    if not assertions.strip():
        return None

    if _CANCELLED.search(assertions) and not state.has_cancelled_order:
        return (
            "I did not actually cancel anything - that was wrong of me to "
            "say. Your order is still on its way. Tell me again and I will "
            "cancel it properly, or you can use the Cancel button on the "
            "order."
        )

    if _CLEARED.search(assertions) and not state.cart_is_empty:
        return (
            "I did not actually clear your cart - that was wrong of me to "
            "say. It is still as it was. Say \"clear my cart\" again and I "
            "will do it properly."
        )

    if _PLACED.search(assertions) and not state.has_live_order:
        return (
            "No order was actually placed - that was wrong of me to say. "
            "Nothing has been ordered and you have not been charged. Say "
            "yes again and I will place it properly."
        )

    return None
