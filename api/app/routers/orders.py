"""Order endpoints, including the live tracking stream (G3)."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator

from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse

from app.commerce import orders as order_service
from app.db import SessionLocal
from app.deps import SessionDep, UserDep, http_error
from app.policy import PolicyViolation
from app.schemas import OrderOut, PlaceOrderIn, PreviewIn, PreviewOut
from app.serializers import order_out, preview_out

router = APIRouter(prefix="/api/orders", tags=["orders"])

TERMINAL = {"DELIVERED", "CANCELLED"}


@router.post("/preview", response_model=PreviewOut)
async def preview(body: PreviewIn, user: UserDep, session: SessionDep) -> PreviewOut:
    try:
        result = await order_service.preview(
            session, user, budget_cap=body.budget_cap, high_value_ack=body.high_value_ack
        )
    except PolicyViolation as exc:
        raise http_error(exc) from exc
    await session.commit()
    return preview_out(result)


@router.post("", response_model=OrderOut)
async def place(body: PlaceOrderIn, user: UserDep, session: SessionDep) -> OrderOut:
    try:
        order = await order_service.place(session, user, body.confirmation_id)
        payload = await order_service.track(session, user.id, order.id)
    except PolicyViolation as exc:
        raise http_error(exc) from exc
    await session.commit()
    return order_out(payload)


@router.get("", response_model=list[OrderOut])
async def history(user: UserDep, session: SessionDep, limit: int = 10) -> list[OrderOut]:
    orders = await order_service.list_for_user(session, user.id, limit=limit)
    out = [order_out(await order_service.track(session, user.id, o.id)) for o in orders]
    await session.commit()
    return out


@router.get("/{order_id}", response_model=OrderOut)
async def track(order_id: str, user: UserDep, session: SessionDep) -> OrderOut:
    try:
        payload = await order_service.track(session, user.id, order_id)
    except PolicyViolation as exc:
        raise http_error(exc) from exc
    await session.commit()
    return order_out(payload)


@router.post("/{order_id}/cancel", response_model=OrderOut)
async def cancel(order_id: str, user: UserDep, session: SessionDep) -> OrderOut:
    try:
        payload = await order_service.cancel(session, user.id, order_id)
    except PolicyViolation as exc:
        raise http_error(exc) from exc
    await session.commit()
    return order_out(payload)


@router.get("/{order_id}/stream")
async def stream(order_id: str, user: UserDep, request: Request) -> StreamingResponse:
    """Server-sent events for one order (G3).

    Each tick opens its own session, advances the simulator and emits a frame
    only when the status actually changed, so the client sees transitions
    rather than a heartbeat of identical payloads.
    """
    user_id = user.id

    async def events() -> AsyncIterator[str]:
        last_status: str | None = None
        try:
            while True:
                if await request.is_disconnected():
                    return

                async with SessionLocal() as session:
                    try:
                        payload = await order_service.track(session, user_id, order_id)
                        await session.commit()
                    except PolicyViolation as exc:
                        yield f"event: error\ndata: {json.dumps(exc.to_dict())}\n\n"
                        return

                if payload["status"] != last_status:
                    last_status = payload["status"]
                    yield f"event: status\ndata: {json.dumps(payload)}\n\n"

                if last_status in TERMINAL:
                    yield "event: done\ndata: {}\n\n"
                    return

                await asyncio.sleep(1.0)
        except asyncio.CancelledError:  # client went away
            return

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
