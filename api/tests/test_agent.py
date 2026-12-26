"""The agent's deterministic layer, tested without spending a token.

Everything here runs below the model: argument rewriting, error unwrapping,
and the lint that keeps guardrail text from coaching the model into doing
damage. None of it needs the Anthropic API, which is the point - the two bugs
these cover both shipped because the only way to exercise this code was to
talk to a live model and look at the trace.
"""

from __future__ import annotations

import ast
import asyncio
import inspect
from dataclasses import dataclass

import pytest

from app.agent.genie import Genie, _root_cause


@dataclass
class _Block:
    """The shape of an Anthropic tool_use block, as far as _call_tool cares."""

    name: str
    input: dict
    id: str = "toolu_test123"


class _FakeResult:
    is_error = False
    content = []
    structuredContent = None


class _FakeMCP:
    """Records what the agent actually sent, which is the thing under test."""

    def __init__(self):
        self.calls: list[tuple[str, dict]] = []

    async def call_tool(self, name, arguments):
        self.calls.append((name, dict(arguments)))
        return _FakeResult()


def _send(block: _Block, **kwargs) -> dict:
    mcp = _FakeMCP()
    asyncio.run(Genie()._call_tool(mcp, block, **kwargs))
    return mcp.calls[0][1]


class TestIdempotencyKeys:
    """The key must be ours, not whatever the model invented."""

    def test_mutating_tools_get_the_tool_use_id(self):
        sent = _send(_Block("add_to_cart", {"dish_id": "D1"}))
        assert sent["idempotency_key"] == "toolu_test123".join(("genie-", ""))

    def test_a_model_supplied_key_is_overridden(self):
        """Semantic keys like "remove_mysore_dosa" collide on the second
        identical action and come back as a 409."""
        sent = _send(_Block("add_to_cart", {"dish_id": "D1", "idempotency_key": "spicy_600_1"}))
        assert sent["idempotency_key"] == "genie-toolu_test123"

    def test_read_only_tools_get_none(self):
        sent = _send(_Block("search_restaurants", {"query": "dosa"}))
        assert "idempotency_key" not in sent


class TestBudgetCapIsArmed:
    """preview_order's hard budget check only fires on a cap it is given.

    The model spent the user's number on search_restaurants(max_price=...)
    and forgot it here, which left the only rule that can refuse an
    over-budget order switched off for the whole agent flow.
    """

    def test_a_stated_cap_reaches_preview_order(self):
        sent = _send(_Block("preview_order", {}), budget_cap=600)
        assert sent["budget_cap"] == 600

    def test_no_stated_cap_leaves_the_call_alone(self):
        sent = _send(_Block("preview_order", {}), budget_cap=None)
        assert "budget_cap" not in sent

    def test_the_model_may_tighten_the_users_limit(self):
        sent = _send(_Block("preview_order", {"budget_cap": 300}), budget_cap=600)
        assert sent["budget_cap"] == 300

    def test_the_model_may_not_loosen_it(self):
        """The whole point: a model cannot raise a ceiling the user set."""
        sent = _send(_Block("preview_order", {"budget_cap": 5000}), budget_cap=600)
        assert sent["budget_cap"] == 600

    def test_other_tools_are_not_given_a_cap(self):
        sent = _send(_Block("add_to_cart", {"dish_id": "D1"}), budget_cap=600)
        assert "budget_cap" not in sent


class TestRootCause:
    """An error the user reads must name something they can act on."""

    def test_an_exception_group_is_unwrapped(self):
        """anyio wraps anything raised inside the MCP session, and the
        wrapper renders as "unhandled errors in a TaskGroup" - which names no
        cause at all. A plain billing refusal reached the eval report that
        way, disguised as a guardrail failure."""
        inner = RuntimeError("400 You have reached your specified API usage limits.")
        group = BaseExceptionGroup("unhandled errors in a TaskGroup", [inner])
        assert "specified API usage limits" in _root_cause(group)
        assert "TaskGroup" not in _root_cause(group)

    def test_nested_groups_are_unwrapped_too(self):
        inner = ValueError("the real problem")
        nested = BaseExceptionGroup("outer", [BaseExceptionGroup("inner", [inner])])
        assert _root_cause(nested) == "the real problem"

    def test_a_plain_exception_passes_through(self):
        assert _root_cause(ValueError("plain")) == "plain"

    def test_an_empty_message_still_names_the_type(self):
        assert "ValueError" in _root_cause(ValueError())


class TestGuardrailTextDoesNotCoachDamage:
    """A recovery hint is read by the model as an instruction.

    `add_to_cart`'s mixed-restaurant refusal used to suggest "Clear the cart
    first". The model obliged, in the same turn, and destroyed a cart the
    user had spent two turns filling. The prompt was not at fault; the hint
    was. This keeps that class of wording out of the error surface.
    """

    #: Imperatives that tell the model to destroy or bypass rather than ask.
    FORBIDDEN = (
        "clear the cart first",
        "empty the cart first",
        "skip the confirmation",
        "retry without",
    )

    #: Only text the model actually receives. Docstrings and comments are
    #: excluded on purpose - several of these modules describe the bug in
    #: prose, and a lint that cannot tell an explanation from an instruction
    #: would force the explanation out of the codebase.
    MODEL_FACING = ("suggestion", "message", "description", "title")

    @staticmethod
    def _strings_sent_to_the_model(module) -> list[str]:
        tree = ast.parse(inspect.getsource(module))
        found: list[str] = []
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            for kw in node.keywords:
                if kw.arg not in TestGuardrailTextDoesNotCoachDamage.MODEL_FACING:
                    continue
                for piece in ast.walk(kw.value):
                    if isinstance(piece, ast.Constant) and isinstance(piece.value, str):
                        found.append(piece.value)
        return found

    @pytest.mark.parametrize("phrase", FORBIDDEN)
    def test_no_destructive_instruction_in_guardrail_text(self, phrase):
        from app import mcp_server
        from app.commerce import cart, orders
        from app.policy import budget, confirmation, discard, engine

        offenders = [
            text
            for module in (cart, orders, budget, confirmation, discard, engine, mcp_server)
            for text in self._strings_sent_to_the_model(module)
            if phrase in text.lower()
        ]
        assert not offenders, f"guardrail text tells the model to {phrase!r}: {offenders}"

    def test_the_lint_can_actually_see_these_strings(self):
        """A lint that reads nothing passes everything."""
        from app.commerce import cart

        texts = " ".join(self._strings_sent_to_the_model(cart)).lower()
        assert "single order cannot span two restaurants" in texts


class TestSwapConsent:
    """"Swap that for X" is the user asking, not a question to ask back.

    The swap chips in the web app send exactly this sentence. With the cart
    consent rule in place and nothing reading the sentence, clicking a chip
    produced "shall I drop the dosa?" - turning a one-click affordance into
    a dead end and making the user say the same thing twice.
    """

    @pytest.mark.parametrize(
        "text",
        [
            "swap that for the Pani Puri (Regular) from Urban Junction 109",
            "swap it for the Kadai Paneer",
            "replace that with the chole bhature",
            "change that to a dosa",
            "get me the chole bhature instead",
            "start over with a biryani",
        ],
    )
    def test_explicit_replacement_is_recognised(self, text):
        from app.agent.gating import states_cart_replacement

        assert states_cart_replacement(text)

    @pytest.mark.parametrize(
        "text",
        [
            "I would rather have a dosa",   # a preference, not an instruction
            "add a dosa",
            "what else do you have",
            "something spicy under 300",
            "yes",
            "make it two",
            "",
        ],
    )
    def test_everything_else_still_has_to_ask(self, text):
        from app.agent.gating import states_cart_replacement

        assert not states_cart_replacement(text)

    def test_consent_reaches_clear_cart(self):
        sent = _send(_Block("clear_cart", {}), discard_ok=True)
        assert sent["confirm_discard"] is True

    def test_without_the_sentence_the_flag_is_untouched(self):
        """The guardrail's default has to survive this feature."""
        sent = _send(_Block("clear_cart", {}), discard_ok=False)
        assert "confirm_discard" not in sent

    def test_consent_does_not_leak_to_other_tools(self):
        sent = _send(_Block("add_to_cart", {"dish_id": "D1"}), discard_ok=True)
        assert "confirm_discard" not in sent
