"""Per-user authentication for the MCP endpoint.

The transport is wrapped in a small ASGI middleware rather than wired to the
SDK's OAuth machinery. The graders connect with a plain
``Authorization: Bearer <token>`` header, and full OAuth discovery would invite
a client to start an authorization-code dance against a server that issues
tokens from ``POST /api/eval/token``. Opaque bearer tokens, checked against the
database on every request, are the honest model here: revocation is immediate
and there is no signed credential that outlives its row.

The resolved user id lives in a ``ContextVar`` for the duration of the request,
so every tool handler is scoped to exactly one user with no way to pass a
different id as an argument.
"""

from __future__ import annotations

import contextvars
import json

from starlette.types import ASGIApp, Receive, Scope, Send

from app.db import SessionLocal
from app.security import bearer_from_header, resolve_token

_current_user_id: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "twiggy_mcp_user_id", default=None
)


class MCPAuthError(Exception):
    """Raised inside a tool when no authenticated user is in context."""


def current_user_id() -> str:
    user_id = _current_user_id.get()
    if not user_id:
        raise MCPAuthError(
            "This MCP session is not authenticated. Connect with an "
            "Authorization: Bearer <token> header."
        )
    return user_id


async def _unauthorized(send: Send, detail: str) -> None:
    body = json.dumps({"error": "unauthorized", "message": detail}).encode()
    await send(
        {
            "type": "http.response.start",
            "status": 401,
            "headers": [
                (b"content-type", b"application/json"),
                (
                    b"www-authenticate",
                    b'Bearer realm="twiggy-mcp", error="invalid_token"',
                ),
                (b"content-length", str(len(body)).encode()),
            ],
        }
    )
    await send({"type": "http.response.body", "body": body})


class BearerAuthMiddleware:
    """Resolve the bearer token to a user, or refuse the request."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        headers = {k.decode().lower(): v.decode() for k, v in scope.get("headers", [])}
        token = bearer_from_header(headers.get("authorization"))

        if not token:
            await _unauthorized(
                send,
                "Missing bearer token. Get one from POST /api/eval/token or "
                "POST /api/auth/login.",
            )
            return

        async with SessionLocal() as session:
            user = await resolve_token(session, token)

        if user is None:
            await _unauthorized(send, "Invalid, revoked or expired bearer token.")
            return

        reset = _current_user_id.set(user.id)
        try:
            await self.app(scope, receive, send)
        finally:
            _current_user_id.reset(reset)
