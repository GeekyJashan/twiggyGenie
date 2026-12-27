"""Application settings, loaded from the environment."""

from __future__ import annotations

import os

from functools import lru_cache
from typing import ClassVar

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(".env", "../.env"), env_file_encoding="utf-8", extra="ignore"
    )

    # --- database -------------------------------------------------------
    # Local dev uses the Homebrew Postgres; production points at Supabase.
    database_url: str = "postgresql+asyncpg://localhost/twiggy"

    # --- server ---------------------------------------------------------
    public_base_url: str = "http://localhost:8000"
    cors_origins: str = "http://localhost:5173,http://localhost:3000"
    #: Extra Host header values the MCP transport should accept, comma
    #: separated. public_base_url's host is always allowed, so this is only
    #: needed for additional domains (a custom domain, say).
    mcp_allowed_hosts: str = ""

    # --- agent ----------------------------------------------------------
    anthropic_api_key: str = ""

    # Where the model is served from. "anthropic" is the first-party API;
    # "bedrock" routes the same Claude models through AWS Bedrock, which is
    # what the eval runs use so they do not spend first-party credit.
    #: Dial our own /mcp over loopback instead of the public URL. Without
    #: it every tool call leaves the container, crosses the load balancer and
    #: comes back - a TLS handshake and two hops to reach a socket already
    #: listening in the same process. The port is read from $PORT at runtime
    #: rather than configured, because guessing it wrong would fail every
    #: tool call.
    # Offer a runner-up dish on every reply, and let a swap chip replace the
    # cart in one step. Off by default because it is not free: the runner-up
    # sentence is generated on *every* turn, and output tokens are produced
    # serially, so it is latency the user waits through whether or not they
    # ever swap. Kept behind a flag rather than deleted - the behaviour is
    # good, the default is not.
    # Extended thinking on the ordering loop. **Off** by default.
    #
    # It is the largest single term in a turn: a reply is ~31 tokens, while
    # a turn reports 400-580 output tokens, and the API counts thinking as
    # output - so most of what the user waits for is deliberation they
    # never see.
    #
    # Off because of where the decisions live. Parsing the request, picking
    # ask-vs-act, reading a budget, spotting an allergen and refusing an
    # unsafe dish all happen in code before the model is called, so what is
    # left for it is choosing from an already-safe list and writing one
    # sentence. Safety does not depend on this setting either way: the
    # guardrails sit below the tool boundary, so turning thinking off can
    # cost a better dish choice, never a safe one.
    #
    # Set GENIE_THINKING=true to restore it, or use the composer toggle.
    genie_thinking: bool = False

    enable_swap: bool = False

    #: Hand the model the user's profile in the system prompt instead of
    #: making it call ``get_profile``.
    #:
    #: On by default because it is the project's largest measured latency
    #: win: the tool was the first call on almost every turn, costing a
    #: model round trip to decide on it and an HTTP round trip to answer.
    #: The flag exists so that claim stays falsifiable - set
    #: INJECT_PROFILE=false and run the evals to measure the version
    #: without it.
    #:
    #: Safety is unaffected either way. Diet and allergens are enforced
    #: below the tool boundary on every call, and the allergen-conflict
    #: instructions are appended under both settings.
    inject_profile: bool = True

    loopback_mcp: bool = False
    #: Explicit override, mainly for tests that run the API on a known port.
    internal_base_url: str = ""

    model_provider: str = "anthropic"
    #: A Bedrock API key (the "bedrock-api-key-..." bearer form). The SDK
    #: reads AWS_BEARER_TOKEN_BEDROCK, which app/agent/provider.py sets from
    #: this so the key lives in one place like every other secret.
    bedrock_api_key: str = ""
    aws_region: str = "us-east-1"
    #: Request shape is derived from this id in agent/model_params.py, so
    #: switching models really is just a config change.
    genie_model: str = "claude-haiku-4-5"
    #: Hard ceiling on tool-calling rounds in a single Genie turn. A turn
    #: that hits it is stopped and reported rather than left to spin.
    genie_max_steps: int = 20
    #: Attempts for the model call itself, handled by the Anthropic SDK
    #: (overloaded, rate limited, 5xx, connection errors).
    genie_max_retries: int = 4
    #: Seconds before a single model call is abandoned.
    genie_timeout_seconds: float = 120.0
    #: Attempts for one MCP tool call when the transport fails.
    mcp_tool_attempts: int = 3

    # --- policy knobs ---------------------------------------------------
    # M5: "asks again above Rs 2,000"
    high_value_threshold_rupees: int = 2000
    # M3: confirmation ids must expire
    confirmation_ttl_seconds: int = 300
    # Also refuse orders outside a restaurant's stated open_hours, not just
    # when is_open is false. Off by default: 108 of the 120 seeded restaurants
    # share the window 10:00-23:00, so enforcing the clock leaves nothing
    # orderable anywhere between 02:00 and 10:00 IST. See policy/hours.py.
    enforce_open_hours: bool = False

    # Seconds between self-pings that stop Render's free tier sleeping.
    # 0 disables it; it also stays off unless public_base_url is https, so a
    # developer machine never runs it. See app/keepwarm.py.
    keep_warm_seconds: int = 600

    # How long after placing an order it stays cancellable in **real**
    # seconds, regardless of how far the simulator has advanced it.
    #
    # The simulator compresses the world - kitchen, rider, traffic - but it
    # must not compress the person. Cancellation is otherwise allowed for
    # the first 20% of the ETA, which at SIMULATOR_SPEEDUP=60 is 4.4
    # seconds on a 22-minute order: shorter than it takes to type "cancel
    # my order", so the feature was unreachable through conversation.
    #
    # At SIMULATOR_SPEEDUP=1 this never binds - 20% of a 30-minute delivery
    # is already six minutes - so it compensates for the demo clock and
    # changes nothing in real time.
    cancel_grace_seconds: int = 60

    # M2: ETA = prep time + distance-based travel
    delivery_speed_kmph: float = 25.0
    dispatch_overhead_minutes: int = 5

    # --- commerce -------------------------------------------------------
    # Both default to zero on purpose. The dataset carries no fee or tax
    # data, and every sample intent states its budget in dish-price terms
    # ("under 300"). Inventing a fee would silently push a compliant order over
    # a budget the user explicitly named. The columns and the arithmetic exist,
    # so switching these on is a config change, not a code change.
    delivery_fee_rupees: int = 0
    tax_rate: float = 0.0
    #: Recycle pooled connections before Supabase's pooler drops them.
    db_pool_recycle_seconds: int = 240
    db_pool_size: int = 5
    db_max_overflow: int = 5
    #: Attempts for a database operation that failed at the connection level.
    db_max_attempts: int = 3
    # Order simulator: real minutes per lifecycle step (compressed for demos).
    simulator_speedup: float = 60.0

    #: Model families this project will not run on. Opus and Fable are
    #: 5-20x Haiku per token, and a 40-intent eval on Opus 5 cost about $7 -
    #: enough runs to exhaust a key, which is exactly what happened once.
    #: Enforced here rather than left to convention, so an accidental env var
    #: fails loudly at startup instead of quietly spending money.
    BANNED_MODEL_PREFIXES: ClassVar[tuple[str, ...]] = (
        "claude-opus",
        "claude-fable",
        "claude-mythos",
    )

    @field_validator("genie_model")
    @classmethod
    def _reject_expensive_models(cls, value: str) -> str:
        name = (value or "").strip().lower()
        for banned in cls.BANNED_MODEL_PREFIXES:
            if name.startswith(banned):
                raise ValueError(
                    f"GENIE_MODEL={value!r} is not permitted in this project. "
                    "Use claude-haiku-4-5 (default) or claude-sonnet-5."
                )
        return value

    @field_validator("model_provider")
    @classmethod
    def _known_provider(cls, value: str) -> str:
        name = (value or "anthropic").strip().lower()
        if name not in ("anthropic", "bedrock"):
            raise ValueError(
                f"MODEL_PROVIDER={value!r} is not supported. "
                "Use 'anthropic' or 'bedrock'."
            )
        return name

    @property
    def agent_mcp_base_url(self) -> str:
        """The URL Genie's MCP client should dial.

        Loopback when one is configured, the public URL otherwise. Either way
        it is a real Streamable HTTP MCP client with a real bearer token, so
        the property that matters - the MCP surface is exercised on every
        chat turn - is unchanged. Only the number of network hops differs.
        """
        if self.internal_base_url:
            return self.internal_base_url.rstrip("/")
        if self.loopback_mcp:
            return f"http://127.0.0.1:{os.environ.get('PORT', '8000')}"
        return self.public_base_url.rstrip("/")

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def mcp_allowed_host_list(self) -> list[str]:
        """Host header values the MCP transport accepts.

        The SDK runs DNS-rebinding protection on the transport and defaults to
        localhost only, so a deployed server must declare its own hostname or
        every request comes back 421. Protection stays on - we list the hosts
        we actually answer to rather than turning the check off.
        """
        from urllib.parse import urlparse

        hosts: list[str] = []

        def add(value: str) -> None:
            value = value.strip().lower()
            if value and value not in hosts:
                hosts.append(value)

        for origin in (self.public_base_url, *self.cors_origin_list):
            parsed = urlparse(origin if "//" in origin else f"//{origin}")
            if parsed.hostname:
                add(parsed.hostname)
                add(f"{parsed.hostname}:*")

        for extra in self.mcp_allowed_hosts.split(","):
            if extra.strip():
                add(extra)
                if ":" not in extra:
                    add(f"{extra.strip()}:*")

        for local in ("localhost", "127.0.0.1", "0.0.0.0", "[::1]"):
            add(local)
            add(f"{local}:*")
        return hosts

    @property
    def mcp_allowed_origin_list(self) -> list[str]:
        """Origin header values the MCP transport accepts.

        Browser-based clients send Origin; the SDK rejects an unlisted one.
        """
        origins = list(self.cors_origin_list)
        if self.public_base_url not in origins:
            origins.append(self.public_base_url)
        for local in ("http://localhost:5173", "http://localhost:3000",
                      "http://127.0.0.1:5173"):
            if local not in origins:
                origins.append(local)
        return origins


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
