import type { Cart } from "../api";
import { Icon } from "./Icon";

/** The live cart (M4). Refetched after every turn, so it shows what the
 *  database holds rather than what the model claimed it did. */
export function CartPanel({ cart }: { cart: Cart | null }) {
  const empty = !cart || cart.items.length === 0;

  return (
    <section className="card">
      <header>
        <span style={{ display: "flex", alignItems: "center", gap: 7 }}>
          <Icon name="bag" size={13} />
          Cart
        </span>
        {!empty && cart.eta_minutes != null && (
          <span
            className="dim"
            style={{
              display: "flex",
              alignItems: "center",
              gap: 4,
              textTransform: "none",
              letterSpacing: 0,
            }}
          >
            <Icon name="clock" size={12} />
            {cart.eta_minutes} min
          </span>
        )}
      </header>

      <div className="inner">
        {empty ? (
          <p className="empty">Nothing yet — ask Genie for something.</p>
        ) : (
          <>
            {cart.restaurant_name && (
              <p
                className="dim"
                style={{ fontSize: 12.5, marginBottom: 6, fontWeight: 500 }}
              >
                {cart.restaurant_name}
              </p>
            )}
            {cart.items.map((item) => (
              <div className="line" key={item.dish_id}>
                <span>
                  <span className="qty">{item.quantity}×</span> {item.name}
                </span>
                <span style={{ fontVariantNumeric: "tabular-nums" }}>
                  ₹{item.line_total}
                </span>
              </div>
            ))}
            <div className="total">
              <span>Total</span>
              <span>₹{cart.total}</span>
            </div>
          </>
        )}
      </div>
    </section>
  );
}
