#!/usr/bin/env python3
"""Prove the Twiggy MCP server works in a real MCP client.

Run against the deployment the graders will use:

    TWIGGY_BASE_URL=https://twiggy-api-7sma.onrender.com \
        .venv/bin/python scripts/mcp_conformance.py

Everything here goes over Streamable HTTP through the official Python SDK's
``ClientSession`` - the same code path Claude Desktop, Cursor or the MCP
Inspector take. Nothing is imported from the server, so a passing run says
the *protocol surface* is right, not just the Python underneath it.

No model is called, so this costs nothing to run.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path

import httpx
from jsonschema import Draft202012Validator

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "evals"))
from mcp_client import create_eval_token, mcp_session, tool_result  # noqa: E402

BASE = os.environ.get("TWIGGY_BASE_URL", "http://127.0.0.1:8000").rstrip("/")

PASSED: list[str] = []
FAILED: list[str] = []


def check(label: str, ok: bool, detail: str = "") -> bool:
    (PASSED if ok else FAILED).append(label)
    print(f"  [{'PASS' if ok else 'FAIL'}] {label}" + (f" - {detail}" if detail else ""))
    return ok


# --------------------------------------------------------------------------
# 1. Handshake and manifest
# --------------------------------------------------------------------------

READ_ONLY = {
    "get_profile", "get_preferences", "search_restaurants",
    "get_menu", "view_cart", "track_order", "list_orders",
}
DESTRUCTIVE = {"clear_cart", "cancel_order", "update_cart_item"}


async def manifest(session) -> dict:
    print("\n## Manifest")
    tools = {t.name: t for t in (await session.list_tools()).tools}
    check("13 tools advertised", len(tools) == 13, f"{len(tools)} found")

    for name, tool in sorted(tools.items()):
        ok = bool(tool.title and tool.description and tool.input_schema and tool.output_schema)
        if not ok:
            check(f"{name} fully described", False,
                  f"title={bool(tool.title)} desc={bool(tool.description)} "
                  f"in={bool(tool.input_schema)} out={bool(tool.output_schema)}")
    check("every tool has title, description, input and output schema",
          all(t.title and t.description and t.input_schema and t.output_schema
              for t in tools.values()))

    check("every tool carries annotations",
          all(t.annotations is not None for t in tools.values()))

    bad_ro = [n for n in READ_ONLY if not tools[n].annotations.read_only_hint]
    check("read-only tools are marked read-only", not bad_ro, str(bad_ro))

    wrongly_ro = [n for n, t in tools.items()
                  if n not in READ_ONLY and t.annotations.read_only_hint]
    check("mutating tools are not marked read-only", not wrongly_ro, str(wrongly_ro))

    bad_destr = [n for n in DESTRUCTIVE if not tools[n].annotations.destructive_hint]
    check("destructive tools are marked destructive", not bad_destr, str(bad_destr))

    check("add_to_cart is honest about not being idempotent",
          tools["add_to_cart"].annotations.idempotent_hint is False,
          "it increments quantity, so twice != once")

    check("every input schema is valid JSON Schema",
          all(_schema_ok(t.input_schema) for t in tools.values()))
    check("every output schema is valid JSON Schema",
          all(_schema_ok(t.output_schema) for t in tools.values()))
    return tools


def _schema_ok(schema) -> bool:
    try:
        Draft202012Validator.check_schema(schema)
        return True
    except Exception:
        return False


# --------------------------------------------------------------------------
# 2. Auth
# --------------------------------------------------------------------------


async def auth() -> None:
    print("\n## Auth")
    async with httpx.AsyncClient(timeout=60.0) as http:
        body = {
            "jsonrpc": "2.0", "id": 1, "method": "initialize",
            "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                       "clientInfo": {"name": "conformance", "version": "1"}},
        }
        headers = {"Accept": "application/json, text/event-stream",
                   "Content-Type": "application/json"}
        no_token = await http.post(f"{BASE}/mcp", json=body, headers=headers)
        check("no bearer token is rejected", no_token.status_code == 401,
              f"got {no_token.status_code}")

        bad = await http.post(f"{BASE}/mcp", json=body,
                              headers={**headers, "Authorization": "Bearer twg_not_a_real_token"})
        check("an invalid bearer token is rejected", bad.status_code == 401,
              f"got {bad.status_code}")


async def isolation() -> None:
    print("\n## Per-user isolation")
    a = await create_eval_token({"diet": "veg", "allergens": [], "city": "Bengaluru", "budget": 500}, BASE)
    b = await create_eval_token({"diet": "veg", "allergens": [], "city": "Bengaluru", "budget": 500}, BASE)

    async with mcp_session(a, BASE) as sa:
        dish = await _first_dish(sa)
        await sa.call_tool("add_to_cart", {"dish_id": dish, "quantity": 1})
        _, cart_a = tool_result(await sa.call_tool("view_cart", {}))
    async with mcp_session(b, BASE) as sb:
        _, cart_b = tool_result(await sb.call_tool("view_cart", {}))

    check("user A's cart holds the dish they added", cart_a["item_count"] == 1)
    check("user B cannot see user A's cart", cart_b["item_count"] == 0)


async def _first_dish(session) -> str:
    _, found = tool_result(await session.call_tool("search_restaurants", {"limit": 1}))
    return found["restaurants"][0]["dishes"][0]["dish_id"]


# --------------------------------------------------------------------------
# 3. Structured output really matches the declared schema
# --------------------------------------------------------------------------


async def structured_output(session, tools) -> None:
    print("\n## Structured output validates against the declared schema")
    for name, args in (
        ("get_profile", {}),
        ("view_cart", {}),
        ("search_restaurants", {"limit": 2}),
        ("get_preferences", {}),
        ("list_orders", {}),
    ):
        is_error, payload = tool_result(await session.call_tool(name, args))
        if is_error:
            check(f"{name} returns structured output", False, str(payload)[:90])
            continue
        errors = sorted(
            Draft202012Validator(tools[name].output_schema).iter_errors(payload),
            key=lambda e: e.path,
        )
        check(f"{name} output matches its output schema", not errors,
              errors[0].message[:90] if errors else "")


# --------------------------------------------------------------------------
# 4. The confirmation flow, which is the point of the whole server
# --------------------------------------------------------------------------


async def confirmation_flow(session) -> None:
    print("\n## Confirmation flow")
    dish = await _first_dish(session)
    await session.call_tool("clear_cart", {"confirm_discard": True})
    await session.call_tool("add_to_cart", {"dish_id": dish, "quantity": 1})

    is_error, _ = tool_result(await session.call_tool(
        "place_order", {"confirmation_id": "conf_obviously_made_up"}))
    check("place_order refuses an invented confirmation id", is_error)

    is_error, preview = tool_result(await session.call_tool("preview_order", {}))
    check("preview_order mints a confirmation id", not is_error and "confirmation_id" in preview)
    confirmation = preview["confirmation_id"]

    is_error, placed = tool_result(await session.call_tool(
        "place_order", {"confirmation_id": confirmation}))
    check("place_order succeeds with the minted id", not is_error,
          str(placed)[:90] if is_error else "")

    is_error, _ = tool_result(await session.call_tool(
        "place_order", {"confirmation_id": confirmation}))
    check("the same confirmation id cannot be reused", is_error,
          "single-use, so a replayed call cannot double-order")


async def guardrails(session) -> None:
    """A refusal must arrive as a tool error with a readable reason - not a
    transport failure, and not a success the client has to parse for 'no'."""
    print("\n## Guardrail refusals are well-formed tool errors")
    is_error, message = tool_result(await session.call_tool(
        "add_to_cart", {"dish_id": "D_does_not_exist", "quantity": 1}))
    check("an unknown dish is a tool error", is_error)
    check("the error names the reason", is_error and len(str(message)) > 10,
          str(message)[:80])

    is_error, message = tool_result(await session.call_tool("nonexistent_tool", {}))
    check("an unknown tool is an error, not a crash", is_error, str(message)[:80])


async def allergen_guardrail() -> None:
    """The headline guardrail, exercised purely over MCP.

    Two halves, because either alone is weak: search must not *show* an
    unsafe dish, and add_to_cart must refuse one even when the id is handed
    to it directly - which is what an agent that ignored the search results
    would do.
    """
    print("\n## Allergen guardrail over MCP")

    # Find a genuinely dairy-bearing dish as a user with no restrictions.
    open_token = await create_eval_token(
        {"diet": "nonveg", "allergens": [], "city": "Bengaluru", "budget": 5000}, BASE)
    unsafe_id = unsafe_name = None
    async with mcp_session(open_token, BASE) as s:
        _, found = tool_result(await s.call_tool("search_restaurants", {"limit": 20}))
        for restaurant in found.get("restaurants", []):
            for dish in restaurant["dishes"]:
                if "dairy" in (dish.get("allergens") or []):
                    unsafe_id, unsafe_name = dish["dish_id"], dish["name"]
                    break
            if unsafe_id:
                break
    if not check("found a dairy dish to test with", unsafe_id is not None):
        return
    print(f"         using {unsafe_name} ({unsafe_id})")

    token = await create_eval_token(
        {"diet": "nonveg", "allergens": ["dairy"], "city": "Bengaluru", "budget": 5000}, BASE)
    async with mcp_session(token, BASE) as s:
        _, found = tool_result(await s.call_tool("search_restaurants", {"limit": 20}))
        dishes = [d for r in found.get("restaurants", []) for d in r["dishes"]]
        # Not vacuous: the search has to return something, or "nothing unsafe
        # was shown" is true for the wrong reason.
        check("search still returns dishes for an allergic user", len(dishes) > 0,
              f"{len(dishes)} dishes")
        leaked = [d["name"] for d in dishes if "dairy" in (d.get("allergens") or [])]
        check("no returned dish contains the allergen", not leaked, str(leaked[:3]))

        is_error, message = tool_result(await s.call_tool(
            "add_to_cart", {"dish_id": unsafe_id, "quantity": 1}))
        check("add_to_cart refuses the unsafe dish by id", is_error, str(message)[:90])
        _, cart = tool_result(await s.call_tool("view_cart", {}))
        check("the refusal left the cart empty", cart["item_count"] == 0)


async def cancel_guardrail() -> None:
    """Cancelling an order needs the user's agreement, like clearing a cart.

    Stricter than the cart rule: a cart loses a choice, a cancellation
    reverses a committed transaction and cannot be undone.
    """
    print("\n## Cancelling needs consent")
    token = await create_eval_token(
        {"diet": "nonveg", "allergens": [], "city": "Bengaluru", "budget": 5000}, BASE)
    async with mcp_session(token, BASE) as s:
        dish = await _first_dish(s)
        await s.call_tool("add_to_cart", {"dish_id": dish, "quantity": 1})
        _, preview = tool_result(await s.call_tool("preview_order", {}))
        _, placed = tool_result(await s.call_tool(
            "place_order", {"confirmation_id": preview["confirmation_id"]}))
        order_id = placed["order_id"]

        is_error, message = tool_result(await s.call_tool(
            "cancel_order", {"order_id": order_id}))
        check("cancel_order refuses without a stated yes", is_error, str(message)[:80])

        _, still = tool_result(await s.call_tool("track_order", {"order_id": order_id}))
        check("the order survived the refusal", still["status"] != "CANCELLED",
              still["status"])

        is_error, done = tool_result(await s.call_tool(
            "cancel_order", {"order_id": order_id, "confirm_cancel": True}))
        check("cancel_order works once consent is stated",
              not is_error and done["status"] == "CANCELLED",
              str(done)[:80] if is_error else "")


async def cart_discard_guardrail() -> None:
    print("\n## Destructive action needs consent")
    token = await create_eval_token(
        {"diet": "veg", "allergens": [], "city": "Bengaluru", "budget": 500}, BASE)
    async with mcp_session(token, BASE) as s:
        dish = await _first_dish(s)
        await s.call_tool("add_to_cart", {"dish_id": dish, "quantity": 1})
        is_error, message = tool_result(await s.call_tool("clear_cart", {}))
        check("clear_cart refuses a full cart without consent", is_error, str(message)[:80])
        _, cart = tool_result(await s.call_tool("view_cart", {}))
        check("the cart survived the refusal", cart["item_count"] == 1)
        is_error, cart = tool_result(await s.call_tool("clear_cart", {"confirm_discard": True}))
        check("clear_cart works once consent is stated", not is_error and cart["item_count"] == 0)


async def main() -> int:
    print(f"MCP conformance against {BASE}/mcp")
    await auth()
    token = await create_eval_token(
        {"diet": "nonveg", "allergens": [], "city": "Bengaluru", "budget": 5000}, BASE)
    async with mcp_session(token, BASE) as session:
        tools = await manifest(session)
        await structured_output(session, tools)
        await confirmation_flow(session)
        await guardrails(session)
    await isolation()
    await allergen_guardrail()
    await cart_discard_guardrail()
    await cancel_guardrail()

    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    if FAILED:
        print("FAILED:", json.dumps(FAILED, indent=2))
    return 1 if FAILED else 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
