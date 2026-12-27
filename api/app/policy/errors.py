"""Structured guardrail failures.

Every refusal carries a machine-readable ``code`` and a ``rule`` name. Tool
handlers turn these into structured tool errors so the calling model can
self-correct ("that dish has peanuts, pick another") instead of blindly
retrying, and the eval harness can assert on which rule fired.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


class PolicyViolation(Exception):
    """Raised when a request would break a hard rule. Never caught and ignored."""

    def __init__(
        self,
        code: str,
        rule: str,
        message: str,
        *,
        details: dict[str, Any] | None = None,
        suggestion: str | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.rule = rule
        self.message = message
        self.details = details or {}
        self.suggestion = suggestion

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "error": self.code,
            "rule": self.rule,
            "message": self.message,
            "details": self.details,
        }
        if self.suggestion:
            out["suggestion"] = self.suggestion
        return out


# Stable codes - the eval harness and the agent both match on these.
ALLERGEN_BLOCKED = "allergen_blocked"
DIET_BLOCKED = "diet_blocked"
RESTAURANT_CLOSED = "restaurant_closed"
MIXED_RESTAURANT_CART = "mixed_restaurant_cart"
BUDGET_EXCEEDED = "budget_exceeded"
HIGH_VALUE_UNACKNOWLEDGED = "high_value_unacknowledged"
CONFIRMATION_REQUIRED = "confirmation_required"
CONFIRMATION_INVALID = "confirmation_invalid"
CONFIRMATION_EXPIRED = "confirmation_expired"
CONFIRMATION_CONSUMED = "confirmation_consumed"
CONFIRMATION_STALE = "confirmation_stale"
CART_EMPTY = "cart_empty"
CART_DISCARD_UNACKNOWLEDGED = "cart_discard_unacknowledged"
CANCEL_UNACKNOWLEDGED = "cancel_unacknowledged"
NOT_FOUND = "not_found"
NOT_CANCELLABLE = "not_cancellable"


@dataclass(frozen=True)
class Verdict:
    """The result of evaluating a dish against a profile."""

    allowed: bool
    violations: tuple[PolicyViolation, ...] = field(default=())

    @property
    def first(self) -> PolicyViolation | None:
        return self.violations[0] if self.violations else None

    def raise_if_blocked(self) -> None:
        if not self.allowed and self.violations:
            raise self.violations[0]
