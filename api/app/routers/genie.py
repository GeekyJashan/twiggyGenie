"""Genie's chat endpoint: streaming replies with a visible tool-call trace (G1)."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Any

from fastapi import APIRouter, Header, HTTPException, Request, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app.agent.genie import Genie
from app.db import SessionLocal
from app.deps import SessionDep, UserDep
from app.security import bearer_from_header, resolve_token

router = APIRouter(prefix="/api/genie", tags=["genie"])


class ChatIn(BaseModel):
    message: str = Field(min_length=1, max_length=2000)
    #: Prior turns as {"role": "user"|"assistant", "content": "..."}. The
    #: client owns the transcript; the cart and confirmation state are read
    #: from the database, so nothing security-relevant is client-supplied.
    history: list[dict[str, Any]] = Field(default_factory=list)
    #: Override extended thinking for this turn. None uses the server
    #: default. Safe to let a client set: thinking changes how well the
    #: model chooses, never what it is allowed to do - every guardrail runs
    #: below the tool boundary regardless.
    thinking: bool | None = None


def _sse(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data, default=str)}\n\n"


def _clean_history(raw: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out = []
    for item in raw[-20:]:
        role = item.get("role")
        content = item.get("content")
        if role in {"user", "assistant"} and isinstance(content, str) and content:
            out.append({"role": role, "content": content})
    return out


@router.post("/chat")
async def chat(body: ChatIn, user: UserDep, authorization: str = Header(None)):
    """Stream one Genie turn as Server-Sent Events."""
    token = bearer_from_header(authorization)
    if not token:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED)

    genie = Genie(thinking=body.thinking)
    history = _clean_history(body.history)

    async def events() -> AsyncIterator[str]:
        try:
            async for event in genie.stream_turn(
                user=user, token=token, message=body.message, history=history
            ):
                kind = event.pop("type")
                if kind == "done":
                    yield _sse("done", event["result"].to_dict())
                else:
                    yield _sse(kind, event)
        except Exception as exc:
            yield _sse("error", {"message": str(exc)})

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
