import type { Cart } from "../api";

/** The live cart (M4). Refetched after every turn, so it always reflects the
 *  database rather than what the model claimed it did. */
export function CartPanel({ cart }: { cart: Cart | null }) {
  const empty = !cart || cart.items.length === 0;

  return (
    <div className="card">
      <h3>
        <span>Cart</span>
        {cart?.eta_minutes != null && !empty && (
          <span className="dim">{cart.eta_minutes} min</span>
        )}
      </h3>
      <div className="inner">
        {empty ? (
          <div className="empty">Nothing yet. Ask Genie for something.</div>
        ) : (
          <>
            {cart.restaurant_name && (
              <div className="dim" style={{ fontSize: 12.5, marginBottom: 8 }}>
                {cart.restaurant_name}
              </div>
            )}
            {cart.items.map((item) => (
              <div className="line" key={item.dish_id}>
                <span>
                  <span className="qty">{item.quantity} × </span>
                  {item.name}
                </span>
                <span>Rs {item.line_total}</span>
              </div>
            ))}
            <div className="total">
              <span>Total</span>
              <span>Rs {cart.total}</span>
            </div>
          </>
        )}
      </div>
    </div>
  );
}
