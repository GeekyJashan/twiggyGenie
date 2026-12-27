"""Twiggy: commerce API + MCP server in one ASGI app.

Mounting both in one process is deliberate. The MCP tools and the REST
endpoints call the *same* service layer, so there is no second implementation
of the guardrails to keep in sync, and the graders' MCP client and the Genie
web app are provably held to the same rules.
"""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager, suppress

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app import keepwarm
from app.config import settings
from app.mcp_auth import BearerAuthMiddleware
from app.mcp_server import server as mcp_server
from mcp.server.transport_security import TransportSecuritySettings
from app.policy import PolicyViolation
from app.routers import auth, cart, catalog, evaluation, genie, orders

# The MCP transport. `stateless_http` means every JSON-RPC request stands on
# its own, which is what a hosted endpoint behind a load balancer needs - a
# client is never pinned to one process by a session id.
mcp_app = mcp_server.streamable_http_app(
    streamable_http_path="/",
    stateless_http=True,
    json_response=True,
    # The SDK's DNS-rebinding protection allows only localhost by default, so
    # a deployed server answers 421 to its own hostname. Protection stays on;
    # we declare the hosts and origins we actually serve.
    transport_security=TransportSecuritySettings(
        allowed_hosts=settings.mcp_allowed_host_list,
        allowed_origins=settings.mcp_allowed_origin_list,
    ),
)


class McpPathRewrite:
    """Serve the MCP transport at exactly ``/mcp``, with no redirect.

    Starlette's ``Mount("/mcp")`` only matches ``/mcp/...``, so a bare ``/mcp``
    falls through to the router's slash-redirect and answers 307. MCP clients
    post to the URL they were configured with, and bouncing a POST through a
    redirect is a good way to lose the request body - so the path is rewritten
    here, before routing, rather than answered with a redirect.
    """

    def __init__(self, app) -> None:  # noqa: ANN001
        self.app = app

    async def __call__(self, scope, receive, send) -> None:  # noqa: ANN001
        if scope["type"] == "http" and scope.get("path") == "/mcp":
            scope = {**scope, "path": "/mcp/", "raw_path": b"/mcp/"}
        await self.app(scope, receive, send)


@asynccontextmanager
async def lifespan(app: FastAPI):
    # The MCP session manager needs its own lifespan to run; mounting a
    # sub-app does not start it automatically.
    async with mcp_app.router.lifespan_context(mcp_app):
        warm = keepwarm.start()
        try:
            yield
        finally:
            if warm is not None:
                warm.cancel()
                with suppress(asyncio.CancelledError):
                    await warm


app = FastAPI(
    title="Twiggy Commerce API",
    version="1.0.0",
    description=(
        "Food delivery backend for the Twiggy Genie MCP server. "
        "Get a bearer token from POST /api/eval/token, then point an MCP "
        "client at /mcp."
    ),
    lifespan=lifespan,
)

app.add_middleware(McpPathRewrite)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["mcp-session-id"],
)


@app.exception_handler(PolicyViolation)
async def policy_violation_handler(_: Request, exc: PolicyViolation) -> JSONResponse:
    """A guardrail refusal that escaped a router still answers in the same
    shape, rather than becoming a 500."""
    return JSONResponse(status_code=400, content=exc.to_dict())


app.include_router(auth.router)
app.include_router(evaluation.router)
app.include_router(catalog.router)
app.include_router(cart.router)
app.include_router(orders.router)
app.include_router(genie.router)


@app.get("/health/agent-mcp", tags=["meta"])
async def agent_mcp_health() -> dict:
    """Can Genie actually reach its own MCP endpoint?

    Genie dials ``/mcp`` as an ordinary HTTP client, optionally over
    loopback. That path is only exercised during a chat turn, so a wrong
    port or a Host header the DNS-rebinding allowlist rejects would stay
    invisible until a real user asked for food - and then every tool call
    would fail at once.

    The probe sends one unauthenticated JSON-RPC initialize and reports the
    status. **401 is the healthy answer**: it means the request crossed the
    network, passed the rebinding check and reached the auth middleware.
    421 means the Host is not allowlisted, and a connection error means the
    URL is wrong. No model is called, so this is free to run against
    production.
    """
    import time  # noqa: PLC0415

    import httpx  # noqa: PLC0415

    from app.agent import provider  # noqa: PLC0415

    base = settings.agent_mcp_base_url
    out: dict = {
        "base_url": base,
        "loopback": bool(settings.loopback_mcp or settings.internal_base_url),
        "model_provider": settings.model_provider,
        "model_credential_set": provider.configured(),
    }
    body = {
        "jsonrpc": "2.0", "id": 1, "method": "initialize",
        "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                   "clientInfo": {"name": "health-probe", "version": "1"}},
    }
    started = time.perf_counter()
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            response = await client.post(
                f"{base}/mcp",
                json=body,
                headers={"Accept": "application/json, text/event-stream",
                         "Content-Type": "application/json"},
            )
        out["status"] = response.status_code
        out["latency_ms"] = int((time.perf_counter() - started) * 1000)
        out["reachable"] = response.status_code in (200, 401)
        if response.status_code == 421:
            out["hint"] = "Host not in the MCP allowlist - see mcp_allowed_host_list"
    except Exception as exc:
        out["reachable"] = False
        out["error"] = f"{type(exc).__name__}: {exc}"[:200]
    return out


@app.get("/health", tags=["meta"])
async def health() -> dict:
    """Liveness plus the configuration worth checking from outside.

    The model is here because "which model is actually deployed?" is otherwise
    only answerable by reading the host's env vars, which needs credentials
    the person asking usually does not have.
    """
    return {
        "status": "ok",
        "service": "twiggy",
        "mcp": "/mcp",
        "model": settings.genie_model,
        # Which service is actually billed for a turn - answerable from the
        # live link rather than from whoever last edited the env vars.
        "model_provider": settings.model_provider,
        "agent_configured": bool(settings.anthropic_api_key),
        "max_agent_steps": settings.genie_max_steps,
        "enforce_open_hours": settings.enforce_open_hours,
        "simulator_speedup": settings.simulator_speedup,
        # Visible so "is the instance being kept awake?" is answerable from
        # the live link rather than from a workflow log.
        "keep_warm_seconds": settings.keep_warm_seconds,
        # The web app reads this to decide whether to draw swap chips,
        # so the server stays the single source of truth for the flag.
        "enable_swap": settings.enable_swap,
        "genie_thinking": settings.genie_thinking,
        # Which prompt the agent is running: profile handed over, or fetched
        # with get_profile. An eval run's numbers are meaningless without it.
        "inject_profile": settings.inject_profile,
    }


@app.get("/", tags=["meta"])
async def root() -> dict:
    return {
        "service": "Twiggy Genie",
        "mcp_endpoint": "/mcp",
        "docs": "/docs",
        "get_a_token": "POST /api/eval/token",
    }


# Authentication wraps the transport, so an unauthenticated request is refused
# before any MCP machinery runs. Mounted last so it does not shadow /api.
app.mount("/mcp", BearerAuthMiddleware(mcp_app))
