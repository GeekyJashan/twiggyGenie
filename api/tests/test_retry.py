"""Unit tests for the retry helper and the idempotency fingerprint.

No database and no network: these check the decision logic, which is the part
that can quietly be wrong.
"""

from __future__ import annotations

import asyncio

import pytest
from sqlalchemy.exc import OperationalError

from app.idempotency import fingerprint
from app.retry import is_transient, with_retries


class TestIsTransient:
    @pytest.mark.parametrize(
        "exc",
        [
            ConnectionResetError("reset"),
            ConnectionRefusedError("refused"),
            TimeoutError("timed out"),
            OSError("network down"),
            OperationalError("SELECT 1", {}, Exception("server closed")),
        ],
    )
    def test_connection_failures_are_retryable(self, exc):
        assert is_transient(exc) is True

    @pytest.mark.parametrize(
        "exc",
        [
            ValueError("bad input"),
            KeyError("missing"),
            RuntimeError("logic error"),
            ZeroDivisionError(),
        ],
    )
    def test_everything_else_is_not(self, exc):
        """A bug must fail on the first attempt, not three times slower."""
        assert is_transient(exc) is False


class TestWithRetries:
    async def test_returns_immediately_on_success(self):
        calls = []

        async def op():
            calls.append(1)
            return "ok"

        assert await with_retries(op, attempts=3) == "ok"
        assert len(calls) == 1

    async def test_retries_until_it_succeeds(self):
        calls = []

        async def op():
            calls.append(1)
            if len(calls) < 3:
                raise ConnectionResetError("flap")
            return "recovered"

        result = await with_retries(op, attempts=3, base_delay=0.001)
        assert result == "recovered"
        assert len(calls) == 3

    async def test_gives_up_and_reraises_the_last_error(self):
        calls = []

        async def op():
            calls.append(1)
            raise ConnectionResetError("still down")

        with pytest.raises(ConnectionResetError):
            await with_retries(op, attempts=3, base_delay=0.001)
        assert len(calls) == 3

    async def test_a_permanent_error_is_not_retried(self):
        calls = []

        async def op():
            calls.append(1)
            raise ValueError("bad request")

        with pytest.raises(ValueError):
            await with_retries(op, attempts=5, base_delay=0.001)
        assert len(calls) == 1, "a non-transient error must fail on first attempt"

    async def test_backoff_grows_and_is_capped(self):
        delays: list[float] = []
        real_sleep = asyncio.sleep

        async def fake_sleep(d):
            delays.append(d)
            await real_sleep(0)

        calls = []

        async def op():
            calls.append(1)
            raise ConnectionResetError("down")

        asyncio.sleep = fake_sleep  # type: ignore[assignment]
        try:
            with pytest.raises(ConnectionResetError):
                await with_retries(op, attempts=5, base_delay=1.0, max_delay=4.0)
        finally:
            asyncio.sleep = real_sleep  # type: ignore[assignment]

        assert len(delays) == 4
        # Jitter is 0.5x-1.5x of the capped base, so every delay stays bounded.
        assert all(0 < d <= 4.0 * 1.5 for d in delays)
        assert delays[0] < delays[-1], "backoff should grow"

    async def test_custom_predicate_is_honoured(self):
        calls = []

        async def op():
            calls.append(1)
            raise ValueError("retry me")

        with pytest.raises(ValueError):
            await with_retries(
                op, attempts=3, base_delay=0.001, retry_on=lambda e: isinstance(e, ValueError)
            )
        assert len(calls) == 3


class TestFingerprint:
    def test_is_stable_across_key_order(self):
        assert fingerprint("add", {"a": 1, "b": 2}) == fingerprint("add", {"b": 2, "a": 1})

    def test_changes_with_the_payload(self):
        assert fingerprint("add", {"qty": 1}) != fingerprint("add", {"qty": 2})

    def test_changes_with_the_endpoint(self):
        """The same body on a different operation is a different request."""
        assert fingerprint("add", {"x": 1}) != fingerprint("remove", {"x": 1})

    def test_handles_an_empty_payload(self):
        assert fingerprint("view", None) == fingerprint("view", {})
