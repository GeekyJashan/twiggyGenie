"""Per-model request parameters.

The Messages API surface is not uniform across model generations, and sending
the wrong shape is a 400 rather than a graceful degradation:

* **Adaptive thinking** (``thinking={"type": "adaptive"}``) exists on 4.6 and
  later. Haiku 4.5 and earlier take the older
  ``{"type": "enabled", "budget_tokens": N}`` instead, where ``budget_tokens``
  must be at least 1024 and strictly less than ``max_tokens``.
* **``output_config.effort``** is accepted on 4.6+ and on Opus 4.5. It
  **errors** on Sonnet 4.5 and Haiku 4.5.

So the model id is not a one-line swap, and hardcoding either shape silently
couples the agent to one model. This module keeps that knowledge in one place,
so ``GENIE_MODEL`` really is just a config change.
"""

from __future__ import annotations

from typing import Any

#: Models that take `thinking={"type": "adaptive"}` and `output_config.effort`.
_MODERN_PREFIXES = (
    "claude-opus-5",
    "claude-opus-4-8",
    "claude-opus-4-7",
    "claude-opus-4-6",
    "claude-sonnet-5",
    "claude-sonnet-4-6",
    "claude-fable-5",
    "claude-mythos-5",
)

#: Models where thinking is configured with an explicit token budget and
#: `output_config.effort` is rejected.
_BUDGET_THINKING_PREFIXES = (
    "claude-haiku-4-5",
    "claude-sonnet-4-5",
    "claude-haiku-3",
)


def _matches(model: str, prefixes: tuple[str, ...]) -> bool:
    name = (model or "").lower()
    return any(name.startswith(p) for p in prefixes)


def supports_adaptive_thinking(model: str) -> bool:
    return _matches(model, _MODERN_PREFIXES)


def supports_effort(model: str) -> bool:
    """`output_config.effort` errors on Haiku 4.5 and Sonnet 4.5."""
    return _matches(model, _MODERN_PREFIXES)


def build_params(
    model: str,
    *,
    max_tokens: int,
    effort: str = "medium",
    thinking_budget: int = 2048,
    want_thinking: bool = True,
) -> dict[str, Any]:
    """The model-specific half of a Messages request.

    Returns only the keys that *this* model accepts, so the caller can splat
    it into ``messages.stream(...)`` without branching.
    """
    params: dict[str, Any] = {"max_tokens": max_tokens}

    if not want_thinking:
        if supports_effort(model):
            params["output_config"] = {"effort": effort}
        return params

    if supports_adaptive_thinking(model):
        params["thinking"] = {"type": "adaptive"}
        params["output_config"] = {"effort": effort}
        return params

    if _matches(model, _BUDGET_THINKING_PREFIXES):
        # budget_tokens must be >= 1024 and strictly below max_tokens; leave
        # real headroom for the answer itself.
        budget = max(1024, min(thinking_budget, max_tokens - 1024))
        if budget >= 1024:
            params["thinking"] = {"type": "enabled", "budget_tokens": budget}
        return params

    # Unknown model: send nothing optional. A plain request works everywhere.
    return params
