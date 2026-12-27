"""Destroying something the user did not ask you to destroy.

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

from app.policy.errors import (
    CANCEL_UNACKNOWLEDGED,
    CART_DISCARD_UNACKNOWLEDGED,
    PolicyViolation,
)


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


def check_cancel_ack(order_id: str, acknowledged: bool) -> PolicyViolation | None:
    """Return a violation when an order is cancelled without a stated yes.

    Stricter than the cart rule above, and deliberately so. Clearing a cart
    loses a choice; cancelling an order reverses a committed transaction -
    the restaurant was told, the money was taken, and there is no undo. The
    cart rule has an exception for "swap that for X", because naming both
    halves *is* the asking. Cancellation has no such exception: "cancel my
    order" is a request to start the cancellation, not permission to
    complete it.

    So the agent must say which order and what it costs, hear yes, and only
    then call again with confirm_cancel=true. A person pressing Cancel in
    the order panel has already done the equivalent, and the web app says
    so explicitly rather than relying on the server to guess.
    """
    if acknowledged:
        return None
    return PolicyViolation(
        code=CANCEL_UNACKNOWLEDGED,
        rule="cancel_confirmation",
        message=(
            f"Cancelling {order_id} needs the user's agreement first. Tell "
            "them which order you are about to cancel and what it cost, "
            "ask them to confirm, and only then call this again with "
            "confirm_cancel=true."
        ),
        details={"order_id": order_id},
        suggestion=(
            "Say what will be cancelled and ask whether to go ahead. Do not "
            "cancel on your own reading of what they meant."
        ),
    )
