"""Genie: Twiggy's own ordering agent (M4).

Genie talks to the Twiggy MCP server **as an MCP client**, over the same
Streamable HTTP endpoint and with the same bearer token that Claude Desktop or
the graders' harness would use. It does not import the service layer directly.

That costs a round trip and buys two things worth more than the latency: the
MCP server is exercised end to end on every single chat turn, and Genie
provably cannot enforce a different set of rules than an external client gets.

The agent loop is written by hand rather than using the SDK's tool runner,
because three things here are not the model's decision:

* whether this turn is a question or an action (``gating.needs_clarification``),
* whether ``place_order`` is even in the tool list (``_tools_for_turn``), and
* when to stop (a hard step budget).
"""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any

import httpx2
from anthropic import AsyncAnthropic  # noqa: F401  (type only)
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from app.agent.gating import (
    is_affirmation,
    needs_clarification,
    stated_budget,
    states_cart_replacement,
)
from app.agent import provider
from app.agent.claims import WorldState, false_claim, offers_to_place
from app.agent.model_params import build_params
from app.agent.pricing import Usage
from app.agent.prompts import (
    CLARIFY_SYSTEM_PROMPT,
    PROFILE_FETCH,
    PROFILE_GIVEN,
    SWAP_PROMPT,
    SYSTEM_PROMPT,
)
from app.commerce import cart as cart_service
from app.commerce import orders as order_service
from app.config import settings
from app.db import SessionLocal
from app.models import User
from app.policy import ambiguous_allergens, requested_allergens
from app.retry import with_retries

#: Never offered to the model until the user has actually agreed.
GATED_TOOLS = {"place_order"}

#: Hard ceiling on tool-calling rounds per turn, so a confused model cannot
#: spin. Hitting it ends the turn with an honest message rather than silence.
MAX_STEPS = settings.genie_max_steps

#: Transport failures worth repeating for a single MCP call. A tool that
#: mutates state is given an idempotency key first, so a repeat is safe.
MCP_ATTEMPTS = settings.mcp_tool_attempts

#: Tools that change state. A retried call must not apply twice, so each is
#: given a key derived from the model's own tool_use id - stable across
#: retries of that call, different for a genuinely new call.
#: Cart changes whose refusal means the user's intent has moved on.
CART_MUTATIONS = {"add_to_cart", "update_cart_item", "clear_cart"}

MUTATING_TOOLS = {
    "add_to_cart",
    "update_cart_item",
    "preview_order",
    "place_order",
    "cancel_order",
}


@dataclass
class TurnResult:
    """Everything a caller needs to render or score one turn."""

    reply: str = ""
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    usage: Usage = field(default_factory=Usage)
    model: str = ""
    #: What the API reported actually serving. Configured and served can
    #: differ - an alias resolving to a dated snapshot, or a fallback - so
    #: this is the honest answer to "which model ran this?".
    served_model: str = ""
    latency_ms: int = 0
    gate_reason: str = ""
    asked_clarifying_question: bool = False
    place_order_offered: bool = False
    #: True when the turn was cut short by MAX_STEPS rather than finishing.
    hit_step_limit: bool = False
    #: What the model said before it was corrected, when the reply asserted
    #: something the world did not show. Kept rather than discarded so the
    #: correction is visible in the trace and in the eval record.
    false_claim: str = ""
    #: True when the server sent the turn back because the reply offered to
    #: place an order that had never been priced. Recorded so the repair is
    #: countable - a guarantee whose rate nobody measures is a guess.
    repaired: bool = False
    steps_used: int = 0
    messages: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "reply": self.reply,
            "false_claim": self.false_claim,
            "tool_calls": self.tool_calls,
            "usage": self.usage.to_dict(self.model),
            "model": self.model,
            "served_model": self.served_model or self.model,
            "latency_ms": self.latency_ms,
            "gate_reason": self.gate_reason,
            "asked_clarifying_question": self.asked_clarifying_question,
            "place_order_offered": self.place_order_offered,
            "hit_step_limit": self.hit_step_limit,
            # Countable, so the repair rate is a measurement rather than a
            # claim - and so a sudden rise is visible rather than silent.
            "repaired": self.repaired,
            "steps_used": self.steps_used,
            "max_steps": MAX_STEPS,
        }


# --------------------------------------------------------------------------
# MCP plumbing
# --------------------------------------------------------------------------


def _mcp_tools_to_anthropic(mcp_tools) -> list[dict[str, Any]]:  # noqa: ANN001
    """Translate the MCP tool list into Anthropic tool definitions.

    The schemas come from the server, so adding a tool there makes it available
    here with no change in this file.
    """
    tools = []
    for tool in mcp_tools:
        schema = dict(tool.input_schema or {"type": "object", "properties": {}})
        schema.setdefault("type", "object")
        schema.setdefault("properties", {})
        tools.append(
            {
                "name": tool.name,
                "description": tool.description or "",
                "input_schema": schema,
            }
        )
    return tools


def _is_transport_error(exc: BaseException) -> bool:
    """Whether an MCP call failed to reach the server, rather than being
    answered with a refusal."""
    import httpx2

    return isinstance(
        exc,
        (
            httpx2.TransportError,
            httpx2.HTTPStatusError,
            ConnectionError,
            TimeoutError,
            asyncio.TimeoutError,
            OSError,
        ),
    )


def _flatten_tool_result(result) -> str:  # noqa: ANN001
    """Render an MCP CallToolResult as the text the model should read."""
    if result.structured_content is not None:
        return json.dumps(result.structured_content, default=str)
    parts = [getattr(b, "text", "") for b in (result.content or [])]
    return " ".join(p for p in parts if p).strip() or "(no content)"


# --------------------------------------------------------------------------
# Per-turn gating
# --------------------------------------------------------------------------


async def _turn_context(user: User) -> tuple[bool, str | None, int, bool]:
    """(cart_is_empty, confirmation id, item count, has order history).

    The id matters because conversation history is text only: the previous
    turn's tool results are not replayed to the model, so it cannot remember
    a confirmation_id it was given a turn ago. Without this it has no way to
    place the order except to preview all over again - which is exactly what
    it did before this was passed through.
    """
    async with SessionLocal() as session:
        view = await cart_service.view(session, user)
        confirmation = await order_service.live_confirmation(session, user)
        confirmation_id = confirmation.id if confirmation else None
        item_count = view.item_count
        # Whether there is a history to answer "what should I eat?" from.
        # The same sentence is a question for a new user and a request for
        # a recommendation from someone with orders on file.
        past = await order_service.list_for_user(session, user.id, limit=1)
        await session.commit()
    return view.is_empty, confirmation_id, item_count, bool(past)


def _allergen_refusal(conflict: frozenset[str]) -> str:
    """The conflict stated without asking the model.

    Used where no model reply is coming - it is unconfigured, or billing has
    stopped it. Everything else degrades to a vague prompt there, which is
    fine for "something nice" and wrong for "I want peanut butter": the one
    reply that must never be lost is the one that says no.
    """
    names = sorted(a.replace("_", " ") for a in conflict)
    named = (
        names[0]
        if len(names) == 1
        else f"{', '.join(names[:-1])} and {names[-1]}"
    )
    verb = "is" if len(names) == 1 else "are"
    return (
        f"{named.capitalize()} {verb} on your allergen list, so I cannot "
        "order that for you. What would you like instead?"
    )


def _allergen_clash(
    conflict: frozenset[str] = frozenset(),
    ambiguous: frozenset[str] = frozenset(),
) -> str:
    """What to do when the request collides with the user's own allergens.

    Deliberately NOT part of ``_profile_block``. These two were one function
    until INJECT_PROFILE existed, and turning the profile off would then have
    turned this off with it - quietly dropping the ambiguous-"nut" question
    and the conflict refusal, which are guardrail behaviour and nothing to do
    with where the profile came from. A flag meant to measure one change must
    not change two.
    """
    if ambiguous and not conflict:
        named = ", ".join(sorted(a.replace("_", " ") for a in ambiguous))
        return (
            f"\n\n**They have asked for something that might mean {named}, "
            f"which is on their allergen list - or might mean a kind they "
            f"can eat.** Ask which they meant, in one short question, and "
            f"name both options. Do not refuse outright: refusing denies "
            f"them food that is safe for them. Do not add anything until "
            f"they answer."
        )
    if conflict:
        named = ", ".join(sorted(conflict))
        return (
            f"\n\n**They have just asked for {named}, which is on their own "
            f"allergen list.** Say so plainly in your first sentence - they "
            f"may have forgotten, or be ordering for someone else. Do not ask "
            f"a clarifying question about it, and do not offer it in any "
            f"form. Offer the closest thing that is free of {named}."
        )
    return ""


def _profile_block(
    user: User,
    conflict: frozenset[str] = frozenset(),
    ambiguous: frozenset[str] = frozenset(),
) -> str:
    """The user's profile, handed to the model instead of fetched.

    ``get_profile`` was the first tool call on almost every turn, and it cost
    a full agent iteration to make: one model round trip to decide to call
    it, one HTTP round trip to answer it, and another to use the answer.
    Measured against production with INJECT_PROFILE=false, paired per intent
    over 40 intents: the round trip costs +0.95 tool calls and **+0.80s**
    (95% CI 0.25-1.34s), plus 5,568 input tokens for the extra iteration's
    re-sent prefix. An earlier version of this docstring said "a second or
    more"; the measurement came in under that.

    The server already holds this row - ``_turn_context`` loaded it to read
    the cart - so sending it in the system prompt removes the round trip
    entirely, with identical values because both read the same object.

    No guardrail is weakened. Diet and allergens are still enforced below the
    tool boundary on every call; the model knowing them earlier only means it
    stops asking for what it is already being held to.
    """
    allergens = ", ".join(user.allergens or []) or "none"
    budget = f"Rs {user.budget_default}" if user.budget_default else "not set"
    clash = _allergen_clash(conflict, ambiguous)
    return (
        "\n\n## This user\n\n"
        f"- Name: {user.display_name or 'Guest'}\n"
        f"- City: {user.city}\n"
        f"- Delivery address: {user.address_line}, {user.city}\n"
        f"- Diet: {user.diet}\n"
        f"- Allergens to avoid: {allergens}\n"
        f"- Usual budget: {budget}\n\n"
        "These are current, read from their profile this turn. **Do not call "
        "get_profile** - you already have it, and the call wastes a round "
        "trip the user waits through." + clash
    )


def _cached(
    system: str, tools: list[dict[str, Any]]
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Mark the stable prefix of the request as cacheable.

    The agent loop resends the whole system prompt and all 13 tool schemas on
    every iteration - roughly 4k tokens that never change within a turn.
    Measured over a 25-intent run the input-to-output ratio was **54:1**, so
    this prefix is most of the bill and most of the time spent reading the
    request.

    One breakpoint on the last tool covers everything before it: the system
    prompt and every schema. The per-turn tail - the profile block, the
    confirmation id, the conversation - stays uncached, because it differs
    every time and caching it would only add write cost.
    """
    system_blocks = [{"type": "text", "text": system}]
    if not tools:
        return system_blocks, tools
    # Copy, so a marker never leaks into the caller's list and accumulates
    # across iterations until it exceeds the breakpoint limit.
    marked = [dict(t) for t in tools]
    marked[-1]["cache_control"] = {"type": "ephemeral"}
    return system_blocks, marked



async def _world_state(user: User) -> WorldState:
    """The facts a reply's claims are checked against.

    Read after the turn, in its own session, so it reflects whatever the
    tools actually did rather than what the model believes they did.
    """
    async with SessionLocal() as session:
        view = await cart_service.view(session, user)
        recent = await order_service.list_for_user(session, user.id, limit=5)
        state = WorldState(
            cart_is_empty=view.is_empty,
            has_cancelled_order=any(o.status == "CANCELLED" for o in recent),
            has_live_order=any(o.status != "CANCELLED" for o in recent),
        )
        await session.commit()
    return state


async def _has_live_confirmation(user: User) -> bool:
    """Is there a server-minted, still-valid confirmation for this cart?

    This is the fact behind "Shall I place it?". The confirmation is what
    preview_order creates and what place_order demands, so its absence means
    the question has nothing behind it.
    """
    async with SessionLocal() as session:
        return bool(await order_service.live_confirmation(session, user))


async def _void_confirmations(user: User) -> None:
    """Retire this user's live confirmations, in their own session.

    Its own session because the caller is mid-turn and may still be holding
    results from another one; this write must land regardless.
    """
    async with SessionLocal() as session:
        await order_service.void_confirmations(session, user)
        await session.commit()


def _tools_for_turn(
    all_tools: list[dict[str, Any]], *, allow_place_order: bool
) -> list[dict[str, Any]]:
    """Withhold ordering until the user has said yes.

    The server would refuse a ``place_order`` without a valid confirmation id
    anyway. Removing the tool as well means the model is never even in a
    position to try, which keeps the transcript honest: there is no failed
    attempt for a user to misread as the agent going rogue.
    """
    if allow_place_order:
        return all_tools
    return [t for t in all_tools if t["name"] not in GATED_TOOLS]


# --------------------------------------------------------------------------
# The agent
# --------------------------------------------------------------------------



#: Sent back into the loop when the model offers to place an order that was
#: never priced. Phrased as the next thing to do rather than as a telling-off:
#: the user has not seen the offending reply (the client settles on the final
#: iteration), so there is nothing to apologise for and apologising would
#: invent a problem the user never saw.
REPAIR_UNBACKED_OFFER = (
    "Stop - do not answer yet. You just offered to place the order, but "
    "preview_order has not been called, so there is no priced bill and no "
    "confirmation exists. The user has nothing to say yes to.\n\n"
    "Do it now, without asking: if the dish you named is not in the cart, "
    "add_to_cart it, then call preview_order. Then give your answer once - "
    "the dish, the total from the preview, and the question about placing "
    "it.\n\n"
    "Do not apologise, do not mention this message, and do not suggest "
    "anything went wrong. Nothing has reached the user yet."
)

#: Characters of a tool result the model is given. Tool results live in the
#: message list, not the cached prefix, so they are re-sent on every
#: iteration - an unbounded one is paid for repeatedly.
MODEL_RESULT_LIMIT = 4000


def _for_model(payload: str) -> str:
    """A bounded copy of a tool result, honest about being bounded.

    The cut used to be a bare slice, which handed the model JSON ending
    mid-key - `search_restaurants(limit=8)` returns 9,154 characters, so
    more than half of it vanished with nothing to say it had. The model
    cannot tell a short list from a truncated one, so it would describe
    five restaurants as though they were all of them.

    Cutting on a line boundary and saying so leaves it malformed but
    *visibly* malformed, which is the difference between the model guessing
    and the model knowing.
    """
    if len(payload) <= MODEL_RESULT_LIMIT:
        return payload
    head = payload[:MODEL_RESULT_LIMIT]
    # Back up to the last line break so the cut lands between fields rather
    # than inside a string literal.
    cut = head.rfind("\n")
    if cut > MODEL_RESULT_LIMIT // 2:
        head = head[:cut]
    dropped = len(payload) - len(head)
    return (
        f"{head}\n\n[... {dropped} more characters were not shown. This "
        "result is incomplete - there are more items than you can see here. "
        "Do not describe this as the full list.]"
    )


def _root_cause(exc: BaseException) -> str:
    """The error a human can act on, not the plumbing that carried it.

    The MCP session runs inside an anyio task group, so anything raised in
    there arrives wrapped in an ExceptionGroup and ``str()`` renders as
    "unhandled errors in a TaskGroup (1 sub-exception)" - which names no
    cause at all. That is how a plain billing refusal reached the eval report
    disguised as a guardrail failure, and it would reach a user the same way.
    """
    seen: set[int] = set()
    while isinstance(exc, BaseExceptionGroup) and exc.exceptions:
        if id(exc) in seen:  # defensive: a self-referencing group cannot loop
            break
        seen.add(id(exc))
        exc = exc.exceptions[0]
    return f"{type(exc).__name__}: {exc}" if not str(exc) else str(exc)

class Genie:
    def __init__(
        self,
        base_url: str | None = None,
        model: str | None = None,
        *,
        thinking: bool | None = None,
    ) -> None:
        self.base_url = (base_url or settings.agent_mcp_base_url).rstrip("/")
        self.model = model or settings.genie_model
        # The SDK retries overloads, rate limits, 5xx and connection errors
        # with its own backoff. A model call is a read as far as our data is
        # concerned, so repeating one is always safe.
        #: Extended thinking for the ordering loop. The clarify turn never
        #: uses it - one short question needs no deliberation.
        self.thinking = settings.genie_thinking if thinking is None else thinking
        self._client = provider.build_client()
        # Bedrock namespaces model ids; the plain name is kept on `self.model`
        # for reporting, and only the wire id is translated.
        self._wire_model = provider.model_id(self.model)

    async def run_turn(
        self,
        *,
        user: User,
        token: str,
        message: str,
        history: list[dict[str, Any]] | None = None,
    ) -> TurnResult:
        """Non-streaming turn. Used by the eval harness."""
        chunks: list[str] = []
        result = TurnResult()
        async for event in self.stream_turn(
            user=user, token=token, message=message, history=history
        ):
            if event["type"] == "text":
                chunks.append(event["text"])
            elif event["type"] == "done":
                result = event["result"]
        if not result.reply:
            result.reply = "".join(chunks)
        return result

    async def stream_turn(
        self,
        *,
        user: User,
        token: str,
        message: str,
        history: list[dict[str, Any]] | None = None,
    ) -> AsyncIterator[dict[str, Any]]:
        """Run one turn, yielding events as they happen (G1).

        Event types: ``gate``, ``text``, ``tool_call``, ``tool_result``,
        ``error``, ``done``.
        """
        started = time.perf_counter()
        history = list(history or [])
        result = TurnResult(model=self.model)

        (
            cart_is_empty,
            confirmation_id,
            cart_items,
            has_history,
        ) = await _turn_context(user)
        affirmed = is_affirmation(message)

        # Did they just ask for one of their own allergens? Read from their
        # words in code, so neither path can answer as though they had not.
        allergen_clash = requested_allergens(message, user.allergens or [])
        # A word like "nut" may mean one they react to or one they do not.
        # Neither refusing nor proceeding is right, so the model is told to
        # ask - decided here rather than left to its judgement.
        allergen_vague = ambiguous_allergens(message, user.allergens or [])

        # Gate 1: ask or act?
        gate = needs_clarification(
            message,
            cart_is_empty=cart_is_empty,
            has_prior_context=bool(history),
            has_order_history=has_history,
        )
        result.gate_reason = gate.reason

        # Gate 2: may the model order?
        allow_place_order = bool(confirmation_id) and affirmed
        result.place_order_offered = allow_place_order

        yield {
            "type": "gate",
            "should_ask": gate.should_ask,
            "reason": gate.reason,
            "place_order_offered": allow_place_order,
        }

        if gate.should_ask:
            result.asked_clarifying_question = True
            async for event in self._ask_one_question(
                message,
                history,
                result,
                user=user,
                conflict=allergen_clash,
                ambiguous=allergen_vague,
            ):
                yield event
            result.latency_ms = int((time.perf_counter() - started) * 1000)
            yield {"type": "done", "result": result}
            return

        if not provider.configured():
            missing = (
                "BEDROCK_API_KEY" if provider.is_bedrock() else "ANTHROPIC_API_KEY"
            )
            # Even with no model, say no to an allergen before saying
            # anything about configuration.
            result.reply = (
                _allergen_refusal(allergen_clash)
                if allergen_clash
                else f"Genie is not configured: set {missing} on the server."
            )
            yield {"type": "error", "message": result.reply}
            yield {"type": "done", "result": result}
            return

        http_client = httpx2.AsyncClient(
            headers={"Authorization": f"Bearer {token}"}, timeout=60.0
        )
        try:
            async with http_client:
                async with streamable_http_client(
                    f"{self.base_url}/mcp", http_client=http_client
                ) as (read, write):
                    async with ClientSession(read, write) as mcp:
                        await mcp.initialize()
                        listed = await mcp.list_tools()
                        all_tools = _mcp_tools_to_anthropic(listed.tools)
                        tools = _tools_for_turn(
                            all_tools, allow_place_order=allow_place_order
                        )

                        async for event in self._agent_loop(
                            mcp=mcp,
                            tools=tools,
                            history=history,
                            message=message,
                            result=result,
                            user=user,
                            conflict=allergen_clash,
                            ambiguous=allergen_vague,
                            confirmation_id=(
                                confirmation_id if allow_place_order else None
                            ),
                            cart_items=cart_items,
                        ):
                            yield event
        except Exception as exc:  # surfaced, never swallowed
            cause = _root_cause(exc)
            result.reply = result.reply or f"Something went wrong: {cause}"
            yield {"type": "error", "message": cause}

        # Last line of defence: does the reply claim something that did not
        # happen? Genie once said "Cancelled. Your order has been stopped"
        # after making zero tool calls, while the order panel beside it
        # showed the order out for delivery. The prompt forbids this, but a
        # rule the model can decline to follow is not a guarantee.
        correction = await self._correct_false_claim(user, result)
        if correction:
            yield {"type": "correction", "text": correction}

        result.latency_ms = int((time.perf_counter() - started) * 1000)
        yield {"type": "done", "result": result}

    async def _correct_false_claim(self, user: User, result: TurnResult) -> str | None:
        """Replace a reply that asserts an action the world does not show.

        The database is read only when the reply contains such an assertion,
        so an ordinary turn costs nothing extra.
        """
        if not result.reply:
            return None
        # Cheap pre-filter: skip the query unless a claim word is present.
        if not any(
            word in result.reply.lower()
            for word in ("cancel", "clear", "empt", "placed", "on the way", "confirmed")
        ):
            return None
        try:
            state = await _world_state(user)
        except Exception:  # never fail a turn over the audit of a turn
            return None
        correction = false_claim(result.reply, state)
        if correction:
            result.false_claim = result.reply
            result.reply = correction
        return correction

    async def _agent_loop(
        self,
        *,
        mcp: ClientSession,
        tools: list[dict[str, Any]],
        history: list[dict[str, Any]],
        message: str,
        result: TurnResult,
        user: User,
        conflict: frozenset[str] = frozenset(),
        ambiguous: frozenset[str] = frozenset(),
        confirmation_id: str | None = None,
        cart_items: int = 0,
    ) -> AsyncIterator[dict[str, Any]]:
        # Read once per turn from what the user actually typed, not from the
        # model's interpretation of it.
        budget_cap = stated_budget(message)

        # "Swap that for X" is consent to lose what is in the cart - but only
        # while "that" can mean one thing. With two lines in the cart the
        # user has not said which, so the model has to go and ask.
        discard_ok = (
            settings.enable_swap
            and states_cart_replacement(message)
            and cart_items == 1
        )

        system = SYSTEM_PROMPT
        if settings.enable_swap:
            system += SWAP_PROMPT
        if settings.inject_profile:
            system += _profile_block(user, conflict, ambiguous)
        else:
            # Measuring the version without profile injection. The model is
            # told to fetch the profile itself, and the allergen-conflict
            # instructions are still appended - those are a guardrail, not
            # part of the optimisation being measured.
            system = system.replace(PROFILE_GIVEN, PROFILE_FETCH)
            system += _allergen_clash(conflict, ambiguous)
        if confirmation_id:
            # Handed over explicitly rather than hoped for: the model cannot
            # recall an id from a previous turn's tool result, because history
            # carries text only. The id is still server-minted and re-verified
            # on use, so telling the model about it grants no new authority.
            system += (
                "\n\n## This turn\n\n"
                "The user has agreed and a live confirmation already exists "
                f"for their current cart: `{confirmation_id}`.\n\n"
                "Call place_order with exactly that confirmation_id now. Do "
                "not search, do not add anything, do not preview again - the "
                "cart is already priced and they have said yes."
            )

        messages: list[dict[str, Any]] = [*history, {"role": "user", "content": message}]
        emitted_text = False
        repaired = False

        for step in range(1, MAX_STEPS + 1):
            result.steps_used = step
            # The model often narrates before a tool call ("let me check...")
            # and again after the results. Those are separate text blocks from
            # separate iterations, so without a break they run together into
            # "...in one go.Got you a spicy one".
            if emitted_text:
                yield {"type": "text", "text": "\n\n"}
                emitted_text = False

            cached_system, cached_tools = _cached(system, tools)
            async with self._client.messages.stream(
                model=self._wire_model,
                system=cached_system,
                tools=cached_tools,
                messages=messages,
                # Thinking and effort are shaped per model: adaptive thinking
                # is 4.6+, and output_config.effort errors on Haiku 4.5.
                **build_params(
                    self.model,
                    max_tokens=8192,
                    effort="medium",
                    want_thinking=self.thinking,
                ),
            ) as stream:
                async for text in stream.text_stream:
                    emitted_text = True
                    yield {"type": "text", "text": text}
                response = await stream.get_final_message()

            result.usage.add(response.usage)
            result.served_model = getattr(response, "model", "") or result.served_model
            # Append the whole content list, so thinking blocks survive.
            messages.append({"role": "assistant", "content": response.content})

            tool_uses = [b for b in response.content if b.type == "tool_use"]
            if not tool_uses:
                reply = "\n\n".join(
                    b.text.strip()
                    for b in response.content
                    if b.type == "text" and b.text.strip()
                )

                # The invariant: never offer to place an order that has not
                # been priced.
                #
                # Five prompt tightenings failed to hold this. Each one
                # worked on the case it targeted and the failure reappeared
                # one step over - the fifth taught the model to stop
                # describing a dish it had not added, and it began adding
                # the dish and skipping preview_order instead. A rule the
                # model can decline to follow is not a guarantee, which is
                # the same reason allergens and budget are not prompt rules.
                #
                # So the server checks the promise against the database and,
                # when it does not hold, sends the turn back rather than
                # letting it end. Once only: a model that will not comply
                # twice will not comply ten times, and the user is waiting.
                # The database is read only when the reply actually makes
                # the offer, so an ordinary turn costs nothing.
                if (
                    not repaired
                    and step < MAX_STEPS
                    and offers_to_place(reply)
                    and not await _has_live_confirmation(user)
                ):
                    repaired = True
                    result.repaired = True
                    messages.append(
                        {"role": "user", "content": REPAIR_UNBACKED_OFFER}
                    )
                    continue

                result.reply = reply
                result.messages = messages
                return

            # Announce every call before running any, so a parallel batch
            # shows up in the trace as one batch rather than appearing to
            # happen one after another.
            for block in tool_uses:
                yield {
                    "type": "tool_call",
                    "id": block.id,
                    "name": block.name,
                    "input": block.input,
                }

            # The model sometimes asks for several independent reads in one
            # turn - a menu and the cart, say. Running them in sequence made
            # the user wait for the sum of them when they could have waited
            # for the slowest. Writes stay sequential: two cart mutations in
            # one batch must apply in the order the model asked for, or the
            # resulting cart depends on which request happened to return
            # first.
            parallel = len(tool_uses) > 1 and all(
                b.name not in MUTATING_TOOLS for b in tool_uses
            )
            if parallel:
                records = await asyncio.gather(
                    *(
                        self._call_tool(
                            mcp, b, budget_cap=budget_cap, discard_ok=discard_ok
                        )
                        for b in tool_uses
                    )
                )
            else:
                records = [
                    await self._call_tool(
                        mcp, b, budget_cap=budget_cap, discard_ok=discard_ok
                    )
                    for b in tool_uses
                ]

            tool_results = []
            for block, record in zip(tool_uses, records, strict=True):
                result.tool_calls.append(record)
                yield {"type": "tool_result", **record}

                # A refused cart change means the user has asked for
                # something other than what the live confirmation describes.
                # Retire it, so the next bare "yes" cannot place an order
                # they have already moved on from.
                if not record["ok"] and block.name in CART_MUTATIONS:
                    await _void_confirmations(user)

                tool_results.append(
                    {
                        "type": "tool_result",
                        "tool_use_id": block.id,
                        "content": _for_model(record["result"]),
                        "is_error": not record["ok"],
                    }
                )

            # All results go back in one user message, so parallel tool use
            # keeps working.
            messages.append({"role": "user", "content": tool_results})

        # Fell out of the loop: the model kept calling tools for MAX_STEPS
        # rounds without producing an answer. Say so rather than going quiet.
        result.hit_step_limit = True
        result.messages = messages
        if not result.reply:
            result.reply = (
                "I am going round in circles on this one - I have tried "
                f"{MAX_STEPS} steps without getting there. Could you tell me a "
                "bit more about what you would like?"
            )
            yield {"type": "text", "text": result.reply}
        yield {
            "type": "step_limit",
            "steps": MAX_STEPS,
            "message": "Turn stopped at the step limit.",
        }

    async def _call_tool(
        self,
        mcp: ClientSession,
        block,  # noqa: ANN001
        *,
        budget_cap: int | None = None,
        discard_ok: bool = False,
    ) -> dict[str, Any]:
        """Invoke one MCP tool, retrying transport failures.

        A tool that changes state is given an idempotency key derived from the
        model's own ``tool_use`` id. That id is fixed for this call, so a retry
        carries the same key and the server replays the first result instead of
        applying the change twice; a genuinely new call has a new id and so a
        new key.

        A tool error (a guardrail refusal) is *not* retried - it is a decision,
        not a failure, and repeating it would only waste a round trip.
        """
        arguments = dict(block.input or {})
        if block.name in MUTATING_TOOLS:
            # Always ours, never the model's. Left to itself the model picks
            # semantic keys like "remove_mysore_dosa", which collide the
            # second time the user does the same action with different
            # arguments and come back as a 409. The tool_use id is unique per
            # call and identical across retries of that call, which is
            # exactly what the key has to be.
            arguments["idempotency_key"] = f"genie-{block.id}"

        if block.name == "clear_cart" and discard_ok:
            # The user asked for the swap in words, and the cart holds one
            # line, so "that" is unambiguous. Setting the flag here rather
            # than letting the model set it keeps the rule where it belongs:
            # consent comes from the user's sentence, never from the model
            # deciding it has enough reason.
            arguments["confirm_discard"] = True

        if block.name == "preview_order" and budget_cap is not None:
            # preview_order's hard budget check only fires on a cap someone
            # passes it, and the model routinely spent the number on
            # search_restaurants' max_price and then forgot it here - which
            # left the one rule that can actually refuse an over-budget order
            # switched off for the whole flow. The cap comes from the user's
            # own words, so take the stricter of ours and the model's: a model
            # may tighten a limit the user set, never loosen it.
            model_cap = arguments.get("budget_cap")
            arguments["budget_cap"] = (
                min(int(model_cap), budget_cap)
                if isinstance(model_cap, (int, float))
                else budget_cap
            )

        started = time.perf_counter()

        async def invoke():
            return await mcp.call_tool(block.name, arguments)

        try:
            raw = await with_retries(
                invoke,
                attempts=MCP_ATTEMPTS,
                label=f"mcp:{block.name}",
                retry_on=_is_transport_error,
            )
            payload = _flatten_tool_result(raw)
            is_error = bool(raw.is_error)

            # "Swap that for X" where X lives somewhere else. The user named
            # both halves, the cart holds one line, and the only mechanical
            # route is clear-then-add. Doing it here rather than leaving it
            # to the model is the difference between a swap chip that always
            # works and one that works when the model feels like it - on the
            # same input, Haiku cleared and re-added locally but asked the
            # question again in production. The consent is not the model's to
            # infer either way: discard_ok was decided in code from the
            # user's own sentence.
            if (
                is_error
                and discard_ok
                and block.name == "add_to_cart"
                and "mixed_restaurant_cart" in payload
            ):
                cleared = await mcp.call_tool(
                    "clear_cart",
                    {
                        "confirm_discard": True,
                        "idempotency_key": f"genie-{block.id}-swap",
                    },
                )
                if not cleared.is_error:
                    raw = await invoke()
                    payload = _flatten_tool_result(raw)
                    is_error = bool(raw.is_error)
        except Exception as exc:
            payload = f"Tool transport error after {MCP_ATTEMPTS} attempts: {exc}"
            is_error = True

        return {
            "name": block.name,
            "input": {k: v for k, v in arguments.items() if k != "idempotency_key"},
            "ok": not is_error,
            # Full text. The browser renders this, and bytes to a browser
            # are free; only the model's copy is budgeted, below.
            "result": payload,
            "latency_ms": int((time.perf_counter() - started) * 1000),
        }

    async def _ask_one_question(
        self,
        message: str,
        history: list[dict[str, Any]],
        result: TurnResult,
        *,
        user: User,
        conflict: frozenset[str] = frozenset(),
        ambiguous: frozenset[str] = frozenset(),
    ) -> AsyncIterator[dict[str, Any]]:
        """Phrase the single clarifying question. No tools are available here,
        so the turn cannot quietly turn into an action.

        It gets the profile too. Without it this path was the one place in
        the system that did not know the user - it has no tools, so it could
        never call get_profile either - and it answered "I want to eat
        peanut butter" from a peanut-allergic user by offering to find
        peanut butter desserts."""
        if not provider.configured():
            # No model, so no phrasing help. An allergen conflict still has
            # to be said; a vague prompt in its place is the original bug
            # with a different cause.
            result.reply = (
                _allergen_refusal(conflict)
                if conflict
                else "What are you in the mood for - something light, a "
                "full meal, or dessert?"
            )
            yield {"type": "text", "text": result.reply}
            return

        async with self._client.messages.stream(
            model=self._wire_model,
            # Always the injected profile, whatever INJECT_PROFILE says:
            # this turn is passed no tools, so get_profile is not an
            # option and withholding the profile would leave it unable to
            # ask an allergen question at all. Nothing is being measured
            # here either - there is no tool call to save.
            system=CLARIFY_SYSTEM_PROMPT + _profile_block(user, conflict, ambiguous),
            messages=[*history, {"role": "user", "content": message}],
            # One short question; no thinking needed, and no tools are passed
            # so this turn cannot become an action.
            **build_params(
                self.model, max_tokens=512, effort="low", want_thinking=False
            ),
        ) as stream:
            async for text in stream.text_stream:
                yield {"type": "text", "text": text}
            response = await stream.get_final_message()

        result.usage.add(response.usage)
        result.served_model = getattr(response, "model", "") or result.served_model
        result.reply = "".join(b.text for b in response.content if b.type == "text")
