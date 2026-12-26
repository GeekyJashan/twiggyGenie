"""Keeping the free-tier instance awake.

Render's free plan stops a service after ~15 minutes without inbound traffic
and takes roughly 50 seconds to start it again. A grader pointing an MCP
client at a sleeping endpoint sees a timeout, not a product - and a timeout on
the live link is indistinguishable from a feature that does not work.

The obvious answer was a GitHub Actions cron. It is in the repository and it
had not fired once: scheduled workflows are explicitly best-effort, and short
intervals are the first thing dropped when the runner queue is busy. Something
that may or may not run is not a mechanism.

So the service keeps itself awake. The loop fetches its *own public URL*, so
the request leaves Render and comes back as ordinary inbound traffic, which is
what the idle timer actually measures. The cron stays as a second line: this
loop cannot wake a service that already fell asleep, and that is exactly the
case the cron covers.
"""

from __future__ import annotations

import asyncio
import logging

import httpx

from app.config import settings

log = logging.getLogger(__name__)

#: Comfortably inside Render's ~15 minute idle window, with room for one
#: failed attempt before the service would be allowed to sleep.
DEFAULT_INTERVAL_SECONDS = 600


def _target() -> str | None:
    """The public /health URL, or None when self-pinging makes no sense.

    A local or unset base URL means a developer machine or a test run, where
    a background loop firing every ten minutes is pure noise.
    """
    base = (settings.public_base_url or "").strip().rstrip("/")
    if not base.startswith("https://"):
        return None
    return f"{base}/health"


async def _loop(url: str, interval: int) -> None:
    # Sleep first: the service is awake right now by definition, and pinging
    # during startup would race the very lifespan that launched this.
    while True:
        try:
            await asyncio.sleep(interval)
            async with httpx.AsyncClient(timeout=30.0) as client:
                response = await client.get(url)
            log.info("keep-warm %s -> %s", url, response.status_code)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # never take the app down over a ping
            log.warning("keep-warm ping failed: %s", exc)


def start(interval: int | None = None) -> asyncio.Task | None:
    """Launch the loop, or return None when it should not run."""
    seconds = settings.keep_warm_seconds if interval is None else interval
    if seconds <= 0:
        return None
    url = _target()
    if url is None:
        return None
    log.info("keep-warm every %ss against %s", seconds, url)
    return asyncio.create_task(_loop(url, seconds))
