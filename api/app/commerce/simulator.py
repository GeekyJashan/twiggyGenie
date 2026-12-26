"""Order status simulator (M2).

Deliberately **derived rather than scheduled**: an order's status is a pure
function of how long ago it was placed. Nothing depends on a background worker
having stayed alive, so the lifecycle is correct after a restart, after a
redeploy, and on serverless infrastructure where no process is long-lived.

``advance`` is called on every read (``track_order``) and by the SSE ticker. It
materialises any transitions that are now due as ``order_events`` rows, so the
history is real data rather than something recomputed for display.

``simulator_speedup`` compresses the clock so a 30-minute delivery completes in
30 seconds during a demo. Set it to 1.0 for real time.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.models import ORDER_FLOW, Order, OrderEvent, OrderStatus

#: Fraction of the total ETA at which each status becomes true.
_SCHEDULE: tuple[tuple[OrderStatus, float, str], ...] = (
    (OrderStatus.PLACED, 0.00, "Order placed"),
    (OrderStatus.ACCEPTED, 0.08, "Restaurant accepted the order"),
    (OrderStatus.PREPARING, 0.20, "Kitchen started preparing"),
    (OrderStatus.OUT_FOR_DELIVERY, 0.60, "Rider picked up the order"),
    (OrderStatus.DELIVERED, 1.00, "Delivered"),
)


@dataclass(frozen=True)
class Milestone:
    status: OrderStatus
    at: datetime
    note: str
    reached: bool


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def schedule_for(order: Order, *, now: datetime | None = None) -> list[Milestone]:
    """When each lifecycle step is due for this order."""
    now = now or datetime.now(UTC)
    placed = _aware(order.placed_at)
    # Wall-clock seconds the whole delivery takes, after compression.
    span = (order.eta_minutes * 60.0) / max(settings.simulator_speedup, 0.001)

    milestones = []
    for status, fraction, note in _SCHEDULE:
        due = placed.fromtimestamp(placed.timestamp() + span * fraction, UTC)
        milestones.append(
            Milestone(status=status, at=due, note=note, reached=due <= now)
        )
    return milestones


def expected_status(order: Order, *, now: datetime | None = None) -> OrderStatus:
    """The status the clock says this order should be in."""
    if order.status == OrderStatus.CANCELLED.value:
        return OrderStatus.CANCELLED
    reached = [m for m in schedule_for(order, now=now) if m.reached]
    return reached[-1].status if reached else OrderStatus.PLACED


async def advance(
    session: AsyncSession, order: Order, *, now: datetime | None = None
) -> list[OrderEvent]:
    """Write any transitions that have come due. Returns the new events."""
    now = now or datetime.now(UTC)

    if order.status == OrderStatus.CANCELLED.value:
        return []

    already = {event.status for event in order.events}
    target = expected_status(order, now=now)
    target_index = ORDER_FLOW.index(target)

    created: list[OrderEvent] = []
    for milestone in schedule_for(order, now=now):
        if not milestone.reached:
            break
        if ORDER_FLOW.index(milestone.status) > target_index:
            break
        if milestone.status.value in already:
            continue
        event = OrderEvent(
            order_id=order.id,
            status=milestone.status.value,
            note=milestone.note,
            at=milestone.at,
        )
        session.add(event)
        order.events.append(event)
        created.append(event)

    if order.status != target.value:
        order.status = target.value
        if target is OrderStatus.DELIVERED and order.delivered_at is None:
            order.delivered_at = now

    if created:
        await session.flush()
    return created


def minutes_remaining(order: Order, *, now: datetime | None = None) -> int:
    """Wall-clock minutes left, in the user's frame of reference (uncompressed)."""
    now = now or datetime.now(UTC)
    if order.status in {OrderStatus.DELIVERED.value, OrderStatus.CANCELLED.value}:
        return 0
    placed = _aware(order.placed_at)
    span = (order.eta_minutes * 60.0) / max(settings.simulator_speedup, 0.001)
    elapsed_fraction = min(max((now - placed).total_seconds() / span, 0.0), 1.0)
    return max(0, int(round(order.eta_minutes * (1.0 - elapsed_fraction))))
