"""A thin MCP client used by the test scripts and the eval harness.

Connects to the deployed Twiggy MCP server exactly the way a grader would:
Streamable HTTP, one bearer token per user, no special-casing.
"""

from __future__ import annotations

import os
from contextlib import asynccontextmanager
from typing import Any

import httpx
import httpx2
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

DEFAULT_BASE_URL = os.environ.get("TWIGGY_BASE_URL", "http://127.0.0.1:8000")


async def create_eval_token(
    profile: dict[str, Any], base_url: str = DEFAULT_BASE_URL
) -> str:
    """POST /api/eval/token - the contract the graders use."""
    async with httpx.AsyncClient(timeout=30.0) as client:
        response = await client.post(f"{base_url}/api/eval/token", json=profile)
        response.raise_for_status()
        return response.json()["token"]


@asynccontextmanager
async def mcp_session(token: str, base_url: str = DEFAULT_BASE_URL):
    """An initialised MCP session authenticated as one user."""
    http_client = httpx2.AsyncClient(
        headers={"Authorization": f"Bearer {token}"}, timeout=60.0
    )
    async with http_client:
        async with streamable_http_client(
            f"{base_url}/mcp", http_client=http_client
        ) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                yield session


def tool_result(result) -> tuple[bool, Any]:  # noqa: ANN001
    """(is_error, payload) for a CallToolResult.

    Structured output when the tool returned a model, otherwise the text - which
    for a guardrail refusal is the message naming the rule.
    """
    if result.is_error:
        text = " ".join(
            getattr(block, "text", "") for block in (result.content or [])
        ).strip()
        return True, text
    if result.structured_content is not None:
        return False, result.structured_content
    text = " ".join(
        getattr(block, "text", "") for block in (result.content or [])
    ).strip()
    return False, text
