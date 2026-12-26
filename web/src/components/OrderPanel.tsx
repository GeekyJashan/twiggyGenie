import type { Order } from "../api";

const FLOW = ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"];
const LABELS: Record<string, string> = {
  PLACED: "Placed",
  ACCEPTED: "Restaurant accepted",
  PREPARING: "Preparing",
  OUT_FOR_DELIVERY: "Out for delivery",
  DELIVERED: "Delivered",
};

/** Live order tracking (G3) - driven by SSE, not polling. */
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

  return (
    <div className="card">
      <h3>
        <span>Order</span>
        <span className="dim">
          {cancelled ? "cancelled" : `${order.minutes_remaining} min left`}
        </span>
      </h3>
      <div className="inner">
        <div className="dim" style={{ fontSize: 12.5, marginBottom: 10 }}>
          {order.restaurant_name} · Rs {order.total}
        </div>

        {cancelled ? (
          <div className="empty">This order was cancelled.</div>
        ) : (
          <div className="steps">
            {FLOW.map((status) => {
              const event = order.timeline.find((t) => t.status === status);
              return (
                <div
                  className={`step ${reached.has(status) ? "done" : ""}`}
                  key={status}
                >
                  <span className="dot" />
                  <span className="label">{LABELS[status]}</span>
                  {event && (
                    <span className="when">
                      {new Date(event.at).toLocaleTimeString([], {
                        hour: "2-digit",
                        minute: "2-digit",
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
            style={{ marginTop: 12, width: "100%" }}
            onClick={() => onCancel(order.order_id)}
          >
            Cancel order
          </button>
        )}
      </div>
    </div>
  );
}
