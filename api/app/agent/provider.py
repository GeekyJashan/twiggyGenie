"""Where the model is served from.

The same Claude models are reachable two ways, and the choice is purely
operational: the first-party Anthropic API, or AWS Bedrock. Eval runs go
through Bedrock so a full 40-intent sweep does not spend first-party credit,
while the deployed app keeps using whichever is configured.

Two things differ between them and nothing else does:

* **Credentials.** Anthropic takes an API key directly. Bedrock's API key is
  a bearer token the SDK reads from ``AWS_BEARER_TOKEN_BEDROCK``.
* **Model ids.** Bedrock namespaces them - ``claude-haiku-4-5`` is
  ``us.anthropic.claude-haiku-4-5-20251001-v1:0`` there. Callers keep using
  the plain id; this module translates at the edge.

The request shape, the tools, the guardrails and the agent loop are
identical, which is the point: switching provider must not be able to change
behaviour, only where the tokens are billed.
"""

from __future__ import annotations

import os

from anthropic import AsyncAnthropic, AsyncAnthropicBedrock

from app.config import settings

#: Plain model id -> the Bedrock inference profile that serves it. The "us."
#: prefix is a cross-region profile; a bare model id is rejected in regions
#: that require one.
#:
#: Verified against this account's ListInferenceProfiles, not guessed. The
#: newer profiles carry no date or version suffix, and an invented one is a
#: 400 "provided model identifier is invalid" - which is how the first
#: claude-sonnet-5 entry here was found to be wrong.
#:
#: Being listed is not the same as being usable: the region advertises
#: sonnet-5 and sonnet-5-5, and both answer 403 "not available for this
#: account", while sonnet-4-5 is now refused as Legacy. Only ids confirmed
#: with a live call are mapped.
BEDROCK_MODEL_IDS = {
    "claude-haiku-4-5": "us.anthropic.claude-haiku-4-5-20251001-v1:0",
    "claude-sonnet-4-6": "us.anthropic.claude-sonnet-4-6",
    # Correct id, but 403 on this account at the time of writing.
    "claude-sonnet-5": "us.anthropic.claude-sonnet-5",
}


def is_bedrock() -> bool:
    return settings.model_provider == "bedrock"


def model_id(model: str) -> str:
    """The id to send, for whichever provider is configured.

    An unmapped model passes through unchanged rather than raising: a caller
    that already knows the full Bedrock id should be able to use it.
    """
    if not is_bedrock():
        return model
    return BEDROCK_MODEL_IDS.get(model, model)


def build_client() -> AsyncAnthropic | AsyncAnthropicBedrock:
    """An SDK client for the configured provider.

    Both expose the same ``messages.create``/``messages.stream`` surface, so
    nothing downstream needs to know which one it got.
    """
    if not is_bedrock():
        return AsyncAnthropic(
            api_key=settings.anthropic_api_key or None,
            max_retries=settings.genie_max_retries,
            timeout=settings.genie_timeout_seconds,
        )

    # The SDK reads this from the environment; setting it here keeps the
    # credential in config like every other secret rather than requiring a
    # second, differently-managed way to pass it in.
    if settings.bedrock_api_key:
        os.environ.setdefault("AWS_BEARER_TOKEN_BEDROCK", settings.bedrock_api_key)

    return AsyncAnthropicBedrock(
        aws_region=settings.aws_region,
        max_retries=settings.genie_max_retries,
        timeout=settings.genie_timeout_seconds,
    )


def configured() -> bool:
    """Whether a credential exists for the configured provider."""
    return bool(
        settings.bedrock_api_key if is_bedrock() else settings.anthropic_api_key
    )
