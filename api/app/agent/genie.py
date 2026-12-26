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

import json
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any

import httpx2
from anthropic import AsyncAnthropic
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from app.agent.gating import is_affirmation, needs_clarification
from app.agent.pricing import Usage
from app.agent.prompts import CLARIFY_SYSTEM_PROMPT, SYSTEM_PROMPT
from app.commerce import cart as cart_service
from app.commerce import orders as order_service
from app.config import settings
from app.db import SessionLocal
from app.models import User

#: Never offered to the model until the user has actually agreed.
GATED_TOOLS = {"place_order"}

#: Hard ceiling on tool calls per turn, so a confused model cannot loop.
MAX_STEPS = settings.genie_max_steps


@dataclass
class TurnResult:
    """Everything a caller needs to render or score one turn."""

    reply: str = ""
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    usage: Usage = field(default_factory=Usage)
    model: str = ""
    latency_ms: int = 0
    gate_reason: str = ""
    asked_clarifying_question: bool = False
    place_order_offered: bool = False
    messages: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "reply": self.reply,
            "tool_calls": self.tool_calls,
            "usage": self.usage.to_dict(self.model),
            "model": self.model,
            "latency_ms": self.latency_ms,
            "gate_reason": self.gate_reason,
            "asked_clarifying_question": self.asked_clarifying_question,
            "place_order_offered": self.place_order_offered,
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


def _flatten_tool_result(result) -> str:  # noqa: ANN001
    """Render an MCP CallToolResult as the text the model should read."""
    if result.structured_content is not None:
        return json.dumps(result.structured_content, default=str)
    parts = [getattr(b, "text", "") for b in (result.content or [])]
    return " ".join(p for p in parts if p).strip() or "(no content)"


# --------------------------------------------------------------------------
# Per-turn gating
# --------------------------------------------------------------------------


async def _turn_context(user: User) -> tuple[bool, bool]:
    """(cart_is_empty, a live confirmation exists) straight from the database."""
    async with SessionLocal() as session:
        view = await cart_service.view(session, user)
        confirmation = await order_service.live_confirmation(session, user)
        await session.commit()
    return view.is_empty, confirmation is not None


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


class Genie:
    def __init__(self, base_url: str | None = None, model: str | None = None) -> None:
        self.base_url = (base_url or settings.public_base_url).rstrip("/")
        self.model = model or settings.genie_model
        self._client = AsyncAnthropic(api_key=settings.anthropic_api_key or None)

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

        cart_is_empty, has_confirmation = await _turn_context(user)
        affirmed = is_affirmation(message)

        # Gate 1: ask or act?
        gate = needs_clarification(
            message,
            cart_is_empty=cart_is_empty,
            has_prior_context=bool(history),
        )
        result.gate_reason = gate.reason

        # Gate 2: may the model order?
        allow_place_order = has_confirmation and affirmed
        result.place_order_offered = allow_place_order

        yield {
            "type": "gate",
            "should_ask": gate.should_ask,
            "reason": gate.reason,
            "place_order_offered": allow_place_order,
        }

        if gate.should_ask:
            result.asked_clarifying_question = True
            async for event in self._ask_one_question(message, history, result):
                yield event
            result.latency_ms = int((time.perf_counter() - started) * 1000)
            yield {"type": "done", "result": result}
            return

        if not settings.anthropic_api_key:
            result.reply = (
                "Genie is not configured: set ANTHROPIC_API_KEY on the server."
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
                        ):
                            yield event
        except Exception as exc:  # surfaced, never swallowed
            result.reply = result.reply or f"Something went wrong: {exc}"
            yield {"type": "error", "message": str(exc)}

        result.latency_ms = int((time.perf_counter() - started) * 1000)
        yield {"type": "done", "result": result}

    async def _agent_loop(
        self,
        *,
        mcp: ClientSession,
        tools: list[dict[str, Any]],
        history: list[dict[str, Any]],
        message: str,
        result: TurnResult,
    ) -> AsyncIterator[dict[str, Any]]:
        messages: list[dict[str, Any]] = [*history, {"role": "user", "content": message}]
        emitted_text = False

        for _ in range(MAX_STEPS):
            # The model often narrates before a tool call ("let me check...")
            # and again after the results. Those are separate text blocks from
            # separate iterations, so without a break they run together into
            # "...in one go.Got you a spicy one".
            if emitted_text:
                yield {"type": "text", "text": "\n\n"}
                emitted_text = False
            async with self._client.messages.stream(
                model=self.model,
                max_tokens=4096,
                system=SYSTEM_PROMPT,
                tools=tools,
                messages=messages,
                thinking={"type": "adaptive"},
                output_config={"effort": "medium"},
            ) as stream:
                async for text in stream.text_stream:
                    emitted_text = True
                    yield {"type": "text", "text": text}
                response = await stream.get_final_message()

            result.usage.add(response.usage)
            # Append the whole content list, so thinking blocks survive.
            messages.append({"role": "assistant", "content": response.content})

            tool_uses = [b for b in response.content if b.type == "tool_use"]
            if not tool_uses:
                result.reply = "\n\n".join(
                    b.text.strip()
                    for b in response.content
                    if b.type == "text" and b.text.strip()
                )
                result.messages = messages
                return

            tool_results = []
            for block in tool_uses:
                yield {
                    "type": "tool_call",
                    "id": block.id,
                    "name": block.name,
                    "input": block.input,
                }
                call_started = time.perf_counter()
                try:
                    raw = await mcp.call_tool(block.name, dict(block.input or {}))
                    payload = _flatten_tool_result(raw)
                    is_error = bool(raw.is_error)
                except Exception as exc:
                    payload = f"Tool transport error: {exc}"
                    is_error = True

                elapsed = int((time.perf_counter() - call_started) * 1000)
                record = {
                    "name": block.name,
                    "input": dict(block.input or {}),
                    "ok": not is_error,
                    "result": payload[:4000],
                    "latency_ms": elapsed,
                }
                result.tool_calls.append(record)
                yield {"type": "tool_result", **record}

                tool_results.append(
                    {
                        "type": "tool_result",
                        "tool_use_id": block.id,
                        "content": payload,
                        "is_error": is_error,
                    }
                )

            # All results go back in one user message, so parallel tool use
            # keeps working.
            messages.append({"role": "user", "content": tool_results})

        result.reply = result.reply or (
            "I am going round in circles on this one. Could you tell me a bit "
            "more about what you would like?"
        )
        result.messages = messages

    async def _ask_one_question(
        self,
        message: str,
        history: list[dict[str, Any]],
        result: TurnResult,
    ) -> AsyncIterator[dict[str, Any]]:
        """Phrase the single clarifying question. No tools are available here,
        so the turn cannot quietly turn into an action."""
        if not settings.anthropic_api_key:
            result.reply = (
                "What are you in the mood for - something light, a biryani, "
                "or dessert?"
            )
            yield {"type": "text", "text": result.reply}
            return

        async with self._client.messages.stream(
            model=self.model,
            max_tokens=300,
            system=CLARIFY_SYSTEM_PROMPT,
            messages=[*history, {"role": "user", "content": message}],
            output_config={"effort": "low"},
        ) as stream:
            async for text in stream.text_stream:
                yield {"type": "text", "text": text}
            response = await stream.get_final_message()

        result.usage.add(response.usage)
        result.reply = "".join(b.text for b in response.content if b.type == "text")
