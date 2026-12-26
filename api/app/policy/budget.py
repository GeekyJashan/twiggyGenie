"""Spend limits.

Two distinct rules, often confused:

* **budget** - a soft ceiling the user named ("under 300"). Enforced when a
  per-request cap is supplied.
* **high value** - the hard Rs 2,000 threshold from M5, which must trigger a
  second explicit confirmation no matter what the user's budget is.
"""

from __future__ import annotations

from app.config import settings
from app.policy.errors import (
    BUDGET_EXCEEDED,
    HIGH_VALUE_UNACKNOWLEDGED,
    PolicyViolation,
)

HIGH_VALUE_THRESHOLD = settings.high_value_threshold_rupees


def is_high_value(total: int) -> bool:
    """True when a total needs a second, explicit confirmation."""
    return total > HIGH_VALUE_THRESHOLD


def check_budget(
    total: int, cap: int | None, *, context: str = "cart"
) -> PolicyViolation | None:
    """Return a violation if ``total`` breaks an explicit spending cap."""
    if cap is None or total <= cap:
        return None
    return PolicyViolation(
        code=BUDGET_EXCEEDED,
        rule="budget",
        message=f"Blocked: {context} total is Rs {total}, over the Rs {cap} limit.",
        details={"total": total, "cap": cap, "over_by": total - cap},
        suggestion=(
            "Offer to reduce the quantity or pick a cheaper dish, then "
            "preview again."
        ),
    )


def check_high_value_ack(total: int, acknowledged: bool) -> PolicyViolation | None:
    """Return a violation if a high-value order was not explicitly re-confirmed."""
    if not is_high_value(total) or acknowledged:
        return None
    return PolicyViolation(
        code=HIGH_VALUE_UNACKNOWLEDGED,
        rule="high_value",
        message=(
            f"This order is Rs {total}, above the Rs {HIGH_VALUE_THRESHOLD} "
            "high-value threshold. Confirm the amount with the user explicitly, "
            "then preview again with high_value_ack=true."
        ),
        details={"total": total, "threshold": HIGH_VALUE_THRESHOLD},
        suggestion=(
            "Tell the user the exact total and ask them to confirm it before "
            "calling preview_order again."
        ),
    )
