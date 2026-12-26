import type { Order } from "../api";
import { Icon } from "./Icon";

const FLOW = ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"];
const LABELS: Record<string, string> = {
  PLACED: "Placed",
  ACCEPTED: "Restaurant accepted",
  PREPARING: "Preparing",
  OUT_FOR_DELIVERY: "Out for delivery",
  DELIVERED: "Delivered",
};

/** Live order tracking (G3), driven by SSE rather than polling. */
export function OrderPanel({
  order,
  onCancel,
}: {
  order: Order | null;
  onCancel: (id: string) => void;
}) {
  if (!order) return null;

  const cancelled = order.status === "CANCELLED";
  const reached = new Set(order.timeline.map((t) => t.status));
  const current = FLOW.filter((s) => reached.has(s)).pop();

  return (
    <section className="card">
      <header>
        <span>Order</span>
        <span className="dim" style={{ textTransform: "none", letterSpacing: 0 }}>
          {cancelled
            ? "cancelled"
            : order.status === "DELIVERED"
              ? "delivered"
              : `${order.minutes_remaining} min left`}
        </span>
      </header>

      <div className="inner">
        <p className="dim" style={{ fontSize: 12.5, marginBottom: 10 }}>
          {order.restaurant_name} · ₹{order.total}
        </p>

        {cancelled ? (
          <p className="empty">This order was cancelled.</p>
        ) : (
          <div className="steps">
            {FLOW.map((status) => {
              const event = order.timeline.find((t) => t.status === status);
              const done = reached.has(status);
              const live = status === current && status !== "DELIVERED";
              return (
                <div
                  className={`step ${done ? "done" : ""} ${live ? "live" : ""}`}
                  key={status}
                >
                  <span className="dot" />
                  <span className="label">{LABELS[status]}</span>
                  {event && (
                    <span className="when">
                      {new Date(event.at).toLocaleTimeString([], {
                        hour: "2-digit",
                        minute: "2-digit",
                        // Seconds matter here: the simulator runs the
                        // lifecycle at 60x, so a 27-minute delivery finishes
                        // in 27 seconds. To the minute, every step lands on
                        // the same stamp and the timeline reads as though
                        // nothing progressed.
                        second: "2-digit",
                      })}
                    </span>
                  )}
                </div>
              );
            })}
          </div>
        )}

        {order.cancellable && !cancelled && (
          <button
            style={{ marginTop: 14, width: "100%" }}
            onClick={() => onCancel(order.order_id)}
          >
            <Icon name="alert" size={14} />
            Cancel order
          </button>
        )}
      </div>
    </section>
  );
}
