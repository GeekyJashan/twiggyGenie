"""Throwing away work the user did not ask you to throw away.

Emptying a cart is destructive and silent: the items are gone, there is no
undo, and the only record that they existed is a conversation the user may not
re-read. That makes it exactly the kind of action an agent should not take on
its own initiative.

It became a real bug, not a theoretical one. ``add_to_cart`` refuses to mix
restaurants, and its error text used to suggest "Clear the cart first" - so
the model cleared a cart holding a dish the user had asked for two turns
earlier, and did it inside the same turn, with no question asked. The prompt
was not at fault and a better prompt would not have fixed it; the recovery
hint was an instruction to destroy data, and the model followed it.

So the rule lives here instead, below the tool boundary: a non-empty cart can
only be emptied by a caller that states the user asked for it. The agent
cannot set that flag from its own reasoning - it has to come back having
actually asked.
"""

from __future__ import annotations

from app.policy.errors import CART_DISCARD_UNACKNOWLEDGED, PolicyViolation


def check_discard_ack(item_count: int, acknowledged: bool) -> PolicyViolation | None:
    """Return a violation when a non-empty cart is cleared without consent.

    An empty cart is always clearable: there is nothing to lose, and refusing
    would turn "start over" into an error for no benefit.
    """
    if item_count == 0 or acknowledged:
        return None
    return PolicyViolation(
        code=CART_DISCARD_UNACKNOWLEDGED,
        rule="cart_discard",
        message=(
            f"The cart holds {item_count} item"
            f"{'' if item_count == 1 else 's'} the user chose. Emptying it "
            "needs their agreement first - ask, and only call this again "
            "with confirm_discard=true once they have said yes."
        ),
        details={"item_count": item_count},
        suggestion=(
            "Tell the user what is in the cart and ask whether to start a "
            "new one. Do not clear it to work around another error."
        ),
    )
