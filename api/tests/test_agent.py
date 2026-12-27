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
from types import SimpleNamespace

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


class TestLatencyWork:
    """The three changes made to cut time off a turn.

    Measured against production beforehand: every tool call was ~300ms of
    server work on top of the network, `get_profile` was the first call on
    almost every turn, and the ~4k-token prefix of system prompt plus 13
    tool schemas was resent uncached on every iteration at a 54:1
    input-to-output ratio.
    """

    def test_the_profile_is_handed_over_not_fetched(self):
        """A whole agent iteration existed only to read a row the server
        already had in memory."""
        from app.agent.genie import _profile_block

        user = SimpleNamespace(
            display_name="Jashan", city="Bengaluru", address_line="Home",
            diet="veg", allergens=["peanut"], budget_default=500,
        )
        block = _profile_block(user)
        assert "Bengaluru" in block and "veg" in block and "peanut" in block
        assert "Rs 500" in block
        assert "do not call get_profile" in block.lower()

    def test_no_allergens_reads_as_none_not_blank(self):
        from app.agent.genie import _profile_block

        user = SimpleNamespace(
            display_name="", city="Pune", address_line="Home",
            diet="nonveg", allergens=[], budget_default=None,
        )
        block = _profile_block(user)
        assert "none" in block
        assert "not set" in block

    def test_the_prompt_no_longer_tells_the_model_to_fetch_it(self):
        from app.agent.prompts import SYSTEM_PROMPT

        assert "do not call get_profile" in SYSTEM_PROMPT.lower()

    def test_the_cacheable_prefix_is_marked(self):
        """The marker goes on the last tool, so it covers the system prompt
        and every schema before it."""
        from app.agent.genie import _cached

        tools = [{"name": "a"}, {"name": "b"}, {"name": "c"}]
        system, marked = _cached("sys", tools)
        assert system == [{"type": "text", "text": "sys"}]
        assert marked[-1]["cache_control"] == {"type": "ephemeral"}
        assert "cache_control" not in marked[0]

    def test_marking_does_not_mutate_the_caller_s_tools(self):
        """The tool list is reused across iterations; a leaked marker would
        accumulate and eventually exceed the breakpoint limit."""
        from app.agent.genie import _cached

        tools = [{"name": "a"}]
        _cached("sys", tools)
        _cached("sys", tools)
        assert "cache_control" not in tools[0]

    def test_no_tools_is_handled(self):
        """The clarify turn runs with an empty tool list."""
        from app.agent.genie import _cached

        system, marked = _cached("sys", [])
        assert marked == []
        assert system == [{"type": "text", "text": "sys"}]

    def test_cache_writes_are_billed_at_a_premium(self):
        """Counting only the cheap reads would report caching as free."""
        from app.agent.pricing import Usage

        u = Usage()
        u.add(SimpleNamespace(input_tokens=0, output_tokens=0,
                              cache_read_input_tokens=0,
                              cache_creation_input_tokens=1000))
        plain = Usage()
        plain.add(SimpleNamespace(input_tokens=1000, output_tokens=0,
                                  cache_read_input_tokens=0,
                                  cache_creation_input_tokens=0))
        assert u.cost_usd("claude-haiku-4-5") > plain.cost_usd("claude-haiku-4-5")

    def test_a_cached_read_is_far_cheaper_than_a_fresh_one(self):
        from app.agent.pricing import Usage

        cached = Usage()
        cached.add(SimpleNamespace(input_tokens=500, output_tokens=200,
                                   cache_read_input_tokens=4000,
                                   cache_creation_input_tokens=0))
        fresh = Usage()
        fresh.add(SimpleNamespace(input_tokens=4500, output_tokens=200,
                                  cache_read_input_tokens=0,
                                  cache_creation_input_tokens=0))
        assert cached.cost_usd("claude-haiku-4-5") < fresh.cost_usd("claude-haiku-4-5") * 0.5


class TestLoopbackMcp:
    """Genie dialling its own /mcp should not leave the container.

    It is still a real Streamable HTTP MCP client with a real bearer token -
    the property that the MCP surface is exercised on every chat turn is
    unchanged. Only the number of network hops differs.
    """

    def test_public_url_is_the_default(self):
        from app.config import Settings

        s = Settings(public_base_url="https://api.example.com")
        assert s.agent_mcp_base_url == "https://api.example.com"

    def test_loopback_uses_the_runtime_port(self, monkeypatch):
        """The port is read from $PORT rather than configured, because
        guessing it wrong fails every tool call."""
        from app.config import Settings

        monkeypatch.setenv("PORT", "10000")
        s = Settings(public_base_url="https://api.example.com", loopback_mcp=True)
        assert s.agent_mcp_base_url == "http://127.0.0.1:10000"

    def test_an_explicit_override_wins(self, monkeypatch):
        from app.config import Settings

        monkeypatch.setenv("PORT", "10000")
        s = Settings(loopback_mcp=True, internal_base_url="http://127.0.0.1:8092/")
        assert s.agent_mcp_base_url == "http://127.0.0.1:8092"

    def test_loopback_host_is_allowlisted(self):
        """The MCP transport runs DNS-rebinding protection; an unlisted Host
        comes back 421 and every tool call fails."""
        from app.config import Settings

        hosts = Settings(public_base_url="https://api.example.com").mcp_allowed_host_list
        assert "127.0.0.1" in hosts
        assert "127.0.0.1:*" in hosts


class TestEveryModelCallKnowsTheUser:
    """No path may talk to the model without the profile.

    The peanut-butter bug was not a broken rule - it was a path that had
    never been given the user. The clarify turn has no tools by design, so
    it could not call get_profile either, and it was the one place in the
    system that did not know who it was talking to.

    This parses the source and fails if a *new* model call appears without
    the profile attached, because the next such path would fail the same way
    and nothing else would notice.
    """

    @staticmethod
    def _model_calls() -> list[ast.Call]:
        from app.agent import genie

        tree = ast.parse(inspect.getsource(genie))
        return [
            node
            for node in ast.walk(tree)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr in ("stream", "create")
            and isinstance(node.func.value, ast.Attribute)
            and node.func.value.attr == "messages"
        ]

    def test_there_are_exactly_the_two_paths_we_know_about(self):
        """A third would need auditing, not assuming."""
        assert len(self._model_calls()) == 2, (
            "a new model call appeared - does it pass the profile?"
        )

    def test_every_model_call_passes_a_system_prompt(self):
        for call in self._model_calls():
            assert any(k.arg == "system" for k in call.keywords), (
                "a model call with no system prompt cannot know the user"
            )

    def test_every_system_prompt_carries_the_profile(self):
        """Either directly, or via the cached wrapper that builds it."""
        from app.agent import genie

        tree = ast.parse(inspect.getsource(genie))
        for call in self._model_calls():
            system = next(k.value for k in call.keywords if k.arg == "system")
            rendered = ast.unparse(system)
            assert "_profile_block" in rendered or "cached_system" in rendered, (
                f"system={rendered} does not include the profile"
            )

        # Whatever `system` the cached path wraps must end up carrying the
        # profile. Both `system = ...` and `system += ...` count, because
        # the prompt is assembled in pieces - the property is that the
        # finished string includes it, not which statement added it.
        writes = [
            ast.unparse(node.value)
            for node in ast.walk(tree)
            if (
                isinstance(node, ast.Assign)
                and any(
                    isinstance(t, ast.Name) and t.id == "system"
                    for t in node.targets
                )
            )
            or (
                isinstance(node, ast.AugAssign)
                and isinstance(node.target, ast.Name)
                and node.target.id == "system"
            )
        ]
        assert writes, "nothing assigns to `system`"
        assert any("_profile_block(" in w for w in writes), (
            f"the system prompt is assembled without the profile: {writes}"
        )

    def test_the_eval_path_is_the_same_path(self):
        """run_turn delegates to stream_turn, so the harness cannot measure
        behaviour the app does not have."""
        from app.agent.genie import Genie

        assert "stream_turn" in inspect.getsource(Genie.run_turn)


class TestAllergenRefusalWithoutAModel:
    """The one reply that must survive the model being unavailable."""

    def test_it_names_the_allergen(self):
        from app.agent.genie import _allergen_refusal

        assert _allergen_refusal(frozenset({"peanut"})).startswith(
            "Peanut is on your allergen list"
        )

    def test_it_agrees_in_number(self):
        from app.agent.genie import _allergen_refusal

        assert " is on" in _allergen_refusal(frozenset({"peanut"}))
        assert " are on" in _allergen_refusal(frozenset({"dairy", "soy"}))

    def test_it_lists_three_readably(self):
        from app.agent.genie import _allergen_refusal

        assert _allergen_refusal(frozenset({"egg", "soy", "shellfish"})).startswith(
            "Egg, shellfish and soy are"
        )

    def test_underscored_allergens_read_as_words(self):
        """"tree_nut" is a column value, not something to say out loud."""
        from app.agent.genie import _allergen_refusal

        said = _allergen_refusal(frozenset({"tree_nut"}))
        assert "tree nut" in said.lower()
        assert "_" not in said

    def test_the_unconfigured_paths_use_it(self):
        """Both degraded replies must prefer the refusal over their own
        generic text."""
        from app.agent import genie

        source = inspect.getsource(genie)
        assert source.count("_allergen_refusal(") >= 3, (
            "expected the helper plus both unconfigured paths"
        )


class TestToolTraceContract:
    """What the browser is sent for the trace panel.

    The panel renders input and output side by side and scrolls them, so it
    needs the whole payload. The model does not - tool results sit in the
    message list rather than the cached prefix, so they are re-sent on every
    iteration and an unbounded one is paid for repeatedly.
    """

    def test_the_model_gets_a_bounded_copy(self):
        from app.agent.genie import MODEL_RESULT_LIMIT, _for_model

        big = "\n".join(f'  "key{i}": "value",' for i in range(600))
        assert len(big) > MODEL_RESULT_LIMIT
        out = _for_model(big)
        assert len(out) < len(big)

    def test_a_short_result_is_untouched(self):
        from app.agent.genie import _for_model

        payload = '{"item_count": 1, "total": 272}'
        assert _for_model(payload) == payload

    def test_truncation_says_so(self):
        """A bare slice handed the model JSON ending mid-key, and it cannot
        tell a short list from a cut one - so it described five restaurants
        as though they were all of them."""
        from app.agent.genie import _for_model

        big = "\n".join(f'  "key{i}": "value",' for i in range(600))
        out = _for_model(big)
        assert "incomplete" in out
        assert "Do not describe this as the full list" in out
        assert "more characters were not shown" in out

    def test_the_cut_lands_on_a_line_boundary(self):
        """Mid-string is the one place a cut must not land."""
        from app.agent.genie import _for_model

        big = "\n".join(f'  "key{i}": "value",' for i in range(600))
        head = _for_model(big).split("\n\n[...")[0]
        assert head.endswith('"value",')

    def test_the_browser_copy_is_not_truncated(self):
        """`result` is what the trace panel renders; only the model's copy
        is budgeted."""
        import inspect

        from app.agent import genie

        source = inspect.getsource(genie)
        assert '"result": payload,' in source
        assert '_for_model(record["result"])' in source


class TestFalseClaims:
    """A reply may not assert what the world does not show.

    Genie told a user "Cancelled. Your order has been stopped and won't be
    prepared." having made **zero tool calls**. The order was out for
    delivery, the side panel said so, and the two disagreed - so the user
    believed the sentence, because that is the part in their language.

    The prompt forbids it, but only the clarify path carried that rule, and
    a rule the model can decline to follow is not a guarantee.
    """

    LIVE = None
    DONE = None

    def setup_method(self):
        from app.agent.claims import WorldState

        self.LIVE = WorldState(
            cart_is_empty=False, has_cancelled_order=False, has_live_order=True
        )
        self.DONE = WorldState(
            cart_is_empty=True, has_cancelled_order=True, has_live_order=False
        )

    @pytest.mark.parametrize(
        "reply",
        [
            "Cancelled. Your order has been stopped and won't be prepared.",
            "Cancelled.",
            "Your order has been cancelled.",
            "I've called off the order.",
        ],
    )
    def test_a_cancellation_that_did_not_happen_is_caught(self, reply):
        from app.agent.claims import false_claim

        out = false_claim(reply, self.LIVE)
        assert out and "did not actually cancel" in out

    def test_a_cancellation_that_did_happen_is_left_alone(self):
        from app.agent.claims import false_claim

        assert false_claim("Cancelled. Your order has been stopped.", self.DONE) is None

    @pytest.mark.parametrize(
        "reply",
        [
            "Shall I cancel it?",
            "Would you like me to cancel the order?",
            "Do you want me to clear your cart?",
            "Mysore Masala Dosa, ₹272. Shall I place it?",
        ],
    )
    def test_an_offer_is_not_a_claim(self, reply):
        """"Shall I cancel it?" contains "cancel" and asserts nothing. A
        checker that flags questions would make the agent unusable."""
        from app.agent.claims import false_claim

        assert false_claim(reply, self.LIVE) is None

    def test_a_cart_that_was_not_cleared_is_caught(self):
        from app.agent.claims import false_claim

        out = false_claim("I've cleared your cart.", self.LIVE)
        assert out and "did not actually clear" in out

    def test_an_order_that_was_not_placed_is_caught(self):
        from app.agent.claims import false_claim

        out = false_claim("Done. Your dosa is on the way.", self.DONE)
        assert out and "No order was actually placed" in out
        assert "not been charged" in out

    def test_an_ordinary_reply_is_untouched(self):
        from app.agent.claims import false_claim

        for reply in (
            "Mysore Masala Dosa from Sweet Corner 85 — ₹272, here in 22 minutes.",
            "No biryani restaurants are open in Delhi right now.",
            "Peanut is on your allergen list.",
            "",
        ):
            assert false_claim(reply, self.LIVE) is None

    def test_the_original_is_kept_not_discarded(self):
        """The correction must be auditable - a silently swapped reply is
        its own kind of dishonesty."""
        from app.agent.genie import TurnResult

        assert hasattr(TurnResult(), "false_claim")
        assert "false_claim" in TurnResult(reply="x").to_dict()

    def test_the_prompt_says_so_too(self):
        """Belt as well as braces - the check is the guarantee, but the
        model should not be trying in the first place."""
        from app.agent.prompts import SYSTEM_PROMPT

        assert "Never say you did something you did not do" in SYSTEM_PROMPT
        assert "Saying it is not doing it" in SYSTEM_PROMPT


class TestInjectProfileFlag:
    """INJECT_PROFILE, the switch that makes the latency claim falsifiable.

    Profile injection is the project's largest measured latency win, and the
    claim was previously only checkable by reading the diff. The flag exists
    so the version without it can be run through the evals and compared.

    The risk the tests below exist for: the profile and the allergen-conflict
    instructions used to be one function, so turning the optimisation off
    would also have turned off the ambiguous-"nut" question and the conflict
    refusal - changing two things in a comparison meant to isolate one, and
    losing guardrail behaviour on the way.
    """

    def test_injection_is_on_by_default(self):
        from app.config import Settings

        assert Settings.model_fields["inject_profile"].default is True

    def test_the_two_prompts_differ_only_in_who_fetches_the_profile(self):
        from app.agent.prompts import PROFILE_FETCH, PROFILE_GIVEN, SYSTEM_PROMPT

        # The guard that makes the swap safe: a prompt edit that breaks the
        # match must fail loudly rather than replace nothing.
        assert PROFILE_GIVEN in SYSTEM_PROMPT

        swapped = SYSTEM_PROMPT.replace(PROFILE_GIVEN, PROFILE_FETCH)
        assert swapped != SYSTEM_PROMPT
        assert "do not call get_profile" not in swapped.lower()
        assert "call get_profile first" in swapped.lower()
        # The one thing neither version may do.
        for prompt in (SYSTEM_PROMPT, swapped):
            assert "ask the user to confirm an allergen" in prompt.lower()

    def test_the_allergen_clash_survives_the_flag(self):
        """The whole point of splitting it out of _profile_block."""
        from app.agent.genie import _allergen_clash

        conflict = _allergen_clash(conflict=frozenset({"peanut"}))
        assert "peanut" in conflict
        assert "allergen list" in conflict

        ambiguous = _allergen_clash(ambiguous=frozenset({"peanut", "tree_nut"}))
        assert "tree nut" in ambiguous
        assert "which they meant" in ambiguous.lower()

        assert _allergen_clash() == ""

    def test_conflict_wins_over_ambiguity(self):
        """A named allergen is certain; do not ask which kind they meant."""
        from app.agent.genie import _allergen_clash

        both = _allergen_clash(
            conflict=frozenset({"peanut"}), ambiguous=frozenset({"tree_nut"})
        )
        assert "which they meant" not in both.lower()
        assert "peanut" in both

    def test_profile_block_still_carries_the_clash_when_injecting(self):
        """Behaviour under the default setting must be byte-identical to
        before the split."""
        from app.agent.genie import _allergen_clash, _profile_block

        user = SimpleNamespace(
            display_name="Jashan", city="Mumbai", address_line="Home",
            diet="jain", allergens=["peanut"], budget_default=400,
        )
        conflict = frozenset({"peanut"})
        assert _profile_block(user, conflict).endswith(_allergen_clash(conflict))

    def test_the_flag_is_visible_on_health(self):
        """An eval run's numbers mean nothing without knowing which prompt
        produced them, so the live service has to say."""
        import inspect

        from app.main import app  # noqa: F401
        from app import main

        assert '"inject_profile": settings.inject_profile' in inspect.getsource(main)

    def test_the_clarify_path_keeps_the_profile_either_way(self):
        """That turn is passed no tools, so get_profile is not an option."""
        import inspect

        from app.agent import genie

        source = inspect.getsource(genie.Genie._ask_one_question)
        assert "_profile_block(user, conflict, ambiguous)" in source
        assert "inject_profile" not in source

    def test_the_agent_loop_actually_branches_on_the_flag(self):
        """The pieces above are all correct in isolation; this is the wiring.

        Checked in source because _agent_loop is an async generator that
        needs a live client and an MCP session to run.
        """
        import inspect

        from app.agent import genie

        source = inspect.getsource(genie.Genie._agent_loop)
        assert "if settings.inject_profile:" in source
        assert "system.replace(PROFILE_GIVEN, PROFILE_FETCH)" in source
        # The off branch must still append the guardrail.
        off = source.split("if settings.inject_profile:")[1]
        assert "_allergen_clash(conflict, ambiguous)" in off


class TestUnbackedOfferRepair:
    """The invariant: never offer to place an order that was never priced.

    Five prompt tightenings were aimed at this and all five relocated the
    failure instead of removing it - the last one taught the model to stop
    describing a dish it had not added, so it started adding the dish and
    skipping preview_order. That change was reverted (it cost 2.4 intents).
    This is the same rule enforced where allergens and budget are enforced:
    below the tool boundary, where the model cannot decline it.
    """

    def test_it_recognises_the_offer(self):
        from app.agent.claims import offers_to_place

        for reply in (
            "Two Hyderabadi Chicken Biryani - spice level 5, Rs 456 total. "
            "Shall I place it?",
            "Perfect! Mysore Masala Dosa from Sweet Corner 85. Ready to place it?",
            "Millet Khichdi, Rs 270. Should I place the order?",
            "Want me to place it?",
        ):
            assert offers_to_place(reply), reply

    def test_it_does_not_fire_on_anything_else(self):
        """A false positive costs a wasted model round trip on every turn
        that merely mentions ordering, so the bar is the literal offer."""
        from app.agent.claims import offers_to_place

        for reply in (
            # The *other* forbidden question. Repairing it would mean
            # guessing which dish the user meant.
            "Shall I add it?",
            # Already done - a claim, handled by false_claim() instead.
            "Your order is placed and on its way.",
            "I have placed your order.",
            # An honest refusal with no cart at all.
            "Soy is in every Chinese dish here. What else are you after?",
            # Ordinary conversation.
            "Your last order was Paneer Butter Masala from Spice House 7.",
            "",
        ):
            assert not offers_to_place(reply), reply

    def test_the_loop_checks_the_database_not_the_reply(self):
        """The offer is checked against a server-minted confirmation. An
        agent that could talk its way past this would be the whole failure
        mode this project exists to avoid."""
        import inspect

        from app.agent import genie

        source = inspect.getsource(genie.Genie._agent_loop)
        assert "offers_to_place(reply)" in source
        assert "await _has_live_confirmation(user)" in source

    def test_it_repairs_at_most_once(self):
        """A model that will not comply twice will not comply ten times,
        and the user is waiting."""
        import inspect

        from app.agent import genie

        source = inspect.getsource(genie.Genie._agent_loop)
        assert "not repaired" in source
        assert "repaired = True" in source
        # And it must not run past the step budget.
        assert "step < MAX_STEPS" in source

    def test_the_database_is_only_read_when_an_offer_was_made(self):
        """Ordering of the `and` chain is the whole cost story: a turn that
        makes no offer must not pay for a query."""
        import inspect

        from app.agent import genie

        source = inspect.getsource(genie.Genie._agent_loop)
        offer = source.index("offers_to_place(reply)")
        query = source.index("await _has_live_confirmation(user)")
        assert offer < query, "the text check must short-circuit the query"

    def test_the_repair_message_does_not_leak_to_the_user(self):
        """The client settles on the final iteration, so the user never saw
        the unbacked offer. An apology would invent a problem for them."""
        from app.agent.genie import REPAIR_UNBACKED_OFFER

        text = REPAIR_UNBACKED_OFFER.lower()
        assert "do not apologise" in text
        assert "do not mention this message" in text
        assert "preview_order" in text

    def test_the_repair_is_recorded(self):
        """A guarantee whose rate nobody measures is a guess."""
        from app.agent.genie import TurnResult

        assert TurnResult().repaired is False

    def test_every_global_the_repair_touches_actually_exists(self):
        """The test this class was missing.

        The first version of _has_live_confirmation called `session_scope()`,
        which does not exist in this module - the helper is `SessionLocal`.
        Every structural test above still passed, because they match source
        text, and `import app.agent.genie` passed too, because a NameError
        on a global fires at call time. It reached production and every
        reply became "Something went wrong: name 'session_scope' is not
        defined".

        So: resolve the names rather than reading them.
        """
        import builtins

        from app.agent import genie

        for fn in (genie._has_live_confirmation, genie.Genie._agent_loop):
            unresolved = [
                name
                for name in fn.__code__.co_names
                if name not in genie.__dict__
                and not hasattr(builtins, name)
            ]
            # Attribute names land in co_names too (`.append`, `.content`),
            # so only flag the ones that look like module-level callables.
            suspicious = [
                n for n in unresolved
                if n.endswith(("_scope", "Local", "_service")) or n.isupper()
            ]
            assert not suspicious, f"{fn.__qualname__} references {suspicious}"
