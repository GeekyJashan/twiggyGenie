"""Order endpoints, including the live tracking stream (G3)."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator

from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse

from app.commerce import orders as order_service
from app.commerce import preferences as preference_service
from app.db import SessionLocal
from app import idempotency
from app.deps import IdempotencyKey, SessionDep, UserDep, http_error
from app.policy import PolicyViolation
from app.schemas import (
    OrderOut,
    PlaceOrderIn,
    PreferencesOut,
    PreviewIn,
    PreviewOut,
)
from app.serializers import order_out, preview_out

router = APIRouter(prefix="/api/orders", tags=["orders"])

TERMINAL = {"DELIVERED", "CANCELLED"}


async def _idempotent(session, user, key, endpoint, request, run, model):
    """Replay a stored response, or run the operation and store this one."""
    # Captured before anything can roll back. A rollback expires every ORM
    # instance, and reading an expired attribute afterwards triggers a refresh
    # - which under asyncio fails as MissingGreenlet rather than anything that
    # names the real problem.
    user_id = user.id
    try:
        found = await idempotency.begin(
            session, user_id=user_id, key=key, endpoint=endpoint, request=request
        )
        if found is not None:
            return model.model_validate(found.payload)
        out = await run()
        await idempotency.complete(
            session, user_id=user_id, key=key, response=out.model_dump(mode="json")
        )
    except PolicyViolation as exc:
        await session.rollback()
        await idempotency.release(user_id=user_id, key=key)
        raise http_error(exc) from exc
    await session.commit()
    return out


@router.post("/preview", response_model=PreviewOut)
async def preview(
    body: PreviewIn,
    user: UserDep,
    session: SessionDep,
    idempotency_key: IdempotencyKey = None,
) -> PreviewOut:
    async def run() -> PreviewOut:
        result = await order_service.preview(
            session,
            user,
            budget_cap=body.budget_cap,
            high_value_ack=body.high_value_ack,
        )
        return preview_out(result)

    return await _idempotent(
        session, user, idempotency_key, "orders.preview", body.model_dump(),
        run, PreviewOut,
    )


@router.post("", response_model=OrderOut)
async def place(
    body: PlaceOrderIn,
    user: UserDep,
    session: SessionDep,
    idempotency_key: IdempotencyKey = None,
) -> OrderOut:
    """Place the previewed order.

    Two independent protections against a duplicate order: the confirmation id
    is single-use, so a blind retry can never create a second order; and an
    Idempotency-Key makes that retry return the original order rather than an
    error.
    """

    async def run() -> OrderOut:
        order = await order_service.place(session, user, body.confirmation_id)
        payload = await order_service.track(session, user.id, order.id, order=order)
        return order_out(payload)

    return await _idempotent(
        session, user, idempotency_key, "orders.place", body.model_dump(),
        run, OrderOut,
    )


@router.get("", response_model=list[OrderOut])
async def history(user: UserDep, session: SessionDep, limit: int = 10) -> list[OrderOut]:
    payloads = await order_service.history(session, user.id, limit=limit)
    await session.commit()
    return [order_out(p) for p in payloads]


@router.get("/preferences/summary", response_model=PreferencesOut)
async def preferences(user: UserDep, session: SessionDep) -> PreferencesOut:
    """What this user usually orders (G2). Derived, never stored."""
    prefs = await preference_service.load(session, user.id)
    return PreferencesOut.model_validate(prefs.to_dict())


@router.get("/{order_id}", response_model=OrderOut)
async def track(order_id: str, user: UserDep, session: SessionDep) -> OrderOut:
    try:
        payload = await order_service.track(session, user.id, order_id)
    except PolicyViolation as exc:
        raise http_error(exc) from exc
    await session.commit()
    return order_out(payload)


@router.post("/{order_id}/cancel", response_model=OrderOut)
async def cancel(
    order_id: str,
    user: UserDep,
    session: SessionDep,
    confirm_cancel: bool = False,
    idempotency_key: IdempotencyKey = None,
) -> OrderOut:
    """Cancel an order. Needs the user's agreement, like the MCP tool.

    The rule belongs to the order, not to whichever surface is asking, so
    both doors enforce it. The web app sends ``confirm_cancel=true`` from
    its Cancel button because a person pressing a button labelled Cancel
    *is* the agreement; an agent has to go and get one.
    """
    async def run() -> OrderOut:
        return order_out(
            await order_service.cancel(
                session, user.id, order_id, confirm_cancel=confirm_cancel
            )
        )

    return await _idempotent(
        session, user, idempotency_key, "orders.cancel", {"order_id": order_id},
        run, OrderOut,
    )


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
