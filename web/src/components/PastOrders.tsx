import { useState } from "react";
import { Icon } from "./Icon";
import type { Order } from "../api";

/**
 * What this account has ordered before.
 *
 * The rows existed in the database and in `GET /api/orders` from the start,
 * but nothing showed more than the single most recent one - so "what did I
 * order last time" had no answer anywhere in the interface, and the agent
 * had no tool for it either. Both are fixed; this is the human half.
 *
 * Collapsed by default. The side panel's job is the order in flight, and a
 * list of finished ones pushes the live timeline off screen.
 */
export function PastOrders({
  orders,
  busy,
  onReorder,
}: {
  orders: Order[];
  busy: boolean;
  onReorder: (order: Order) => void;
}) {
  const [open, setOpen] = useState(false);
  if (!orders.length) return null;

  return (
    <section className="card past">
      <header>
        <button
          className="past-toggle"
          aria-expanded={open}
          onClick={() => setOpen((v) => !v)}
        >
          <Icon name="chevron" size={12} className={open ? "flip" : ""} />
          Past orders
        </button>
        <span className="dim">{orders.length}</span>
      </header>

      {open && (
        <div className="inner past-list">
          {orders.map((order) => (
            <div className="past-row" key={order.order_id}>
              <div className="past-head">
                <strong>{order.restaurant_name ?? "Order"}</strong>
                <span className="past-total">₹{order.total}</span>
              </div>
              <p className="past-items">
                {order.items
                  .map((i) => (i.quantity > 1 ? `${i.quantity}× ${i.name}` : i.name))
                  .join(", ")}
              </p>
              <div className="past-foot">
                <span className={`past-status ${order.status.toLowerCase()}`}>
                  {order.status.replace(/_/g, " ").toLowerCase()}
                </span>
                {order.placed_at && (
                  <span className="dim">{whenever(order.placed_at)}</span>
                )}
                <button
                  className="past-again"
                  disabled={busy}
                  onClick={() => onReorder(order)}
                >
                  Order again
                </button>
              </div>
            </div>
          ))}
        </div>
      )}
    </section>
  );
}

/**
 * Dates, not times. The simulator runs the delivery at 60x, so two orders
 * placed a minute apart are "hours" apart in the fiction - a clock here
 * would only invite that comparison.
 */
function whenever(iso: string): string {
  const then = new Date(iso);
  if (Number.isNaN(then.getTime())) return "";
  const days = Math.floor((Date.now() - then.getTime()) / 86_400_000);
  if (days <= 0) return "today";
  if (days === 1) return "yesterday";
  if (days < 7) return `${days} days ago`;
  return then.toLocaleDateString([], { day: "numeric", month: "short" });
}
