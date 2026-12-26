import { Icon } from "./Icon";

/**
 * The priced bill, rendered inline in the chat from a `preview_order` or
 * `place_order` tool result.
 *
 * The confirmation step is the moment that matters most in the whole flow -
 * it is the last point before money is committed, and the brief requires the
 * user to see the exact items and total first. A paragraph of prose is a poor
 * way to show that, and it also means the user is trusting the model's
 * retelling of the cart. This renders the **tool result itself**, so what is
 * on screen is what the server priced.
 */

interface BillItem {
  dish_id: string;
  name: string;
  quantity: number;
  unit_price: number;
  line_total: number;
}

export interface BillData {
  restaurant_name?: string | null;
  items: BillItem[];
  subtotal?: number;
  delivery_fee?: number;
  taxes?: number;
  total: number;
  eta_minutes?: number | null;
  warnings?: string[];
  high_value?: boolean;
  expires_at?: string;
  /** Present once the order exists, which flips the bill to its placed state. */
  order_id?: string;
  status?: string;
}

export function Bill({ data }: { data: BillData }) {
  const placed = Boolean(data.order_id);
  const fee = data.delivery_fee ?? 0;
  const taxes = data.taxes ?? 0;
  const hasExtras = fee > 0 || taxes > 0;

  return (
    <div className={`bill ${placed ? "placed" : ""}`}>
      <div className="bill-top">
        <div>
          <span className="kicker">
            {placed ? "Order placed" : "Order preview"}
          </span>
          {data.restaurant_name && <strong>{data.restaurant_name}</strong>}
        </div>
        {data.eta_minutes != null && (
          <span className="eta">
            <Icon name="clock" size={12} />
            {data.eta_minutes} min
          </span>
        )}
      </div>

      <div className="bill-items">
        {data.items.map((item) => (
          <div className="bill-row" key={item.dish_id}>
            <span className="q">{item.quantity}</span>
            <span className="n">{item.name}</span>
            <span className="p">₹{item.line_total ?? item.unit_price}</span>
          </div>
        ))}
      </div>

      {hasExtras && (
        <div className="bill-extras">
          <div className="bill-row sub">
            <span className="n">Subtotal</span>
            <span className="p">₹{data.subtotal}</span>
          </div>
          {fee > 0 && (
            <div className="bill-row sub">
              <span className="n">Delivery</span>
              <span className="p">₹{fee}</span>
            </div>
          )}
          {taxes > 0 && (
            <div className="bill-row sub">
              <span className="n">Taxes</span>
              <span className="p">₹{taxes}</span>
            </div>
          )}
        </div>
      )}

      <div className="bill-total">
        <span>Total</span>
        <span>₹{data.total}</span>
      </div>

      {data.warnings?.map((w) => (
        <p className="bill-warn" key={w}>
          <Icon name="alert" size={13} />
          {w}
        </p>
      ))}

      <div className="bill-foot">
        {placed ? (
          <>
            <Icon name="check" size={13} />
            <span>
              Confirmed · <code>{data.order_id}</code>
            </span>
          </>
        ) : (
          <>
            <Icon name="alert" size={13} />
            <span>
              Nothing is ordered yet. Reply <b>yes</b> to place it.
            </span>
          </>
        )}
      </div>
    </div>
  );
}

//: Tools that change the cart or the order. A refusal from one of these
//: means the turn is a recovery conversation, not an offer.
const MUTATING = new Set([
  "add_to_cart",
  "update_cart_item",
  "clear_cart",
  "place_order",
  "cancel_order",
]);

/**
 * The bill to show under a reply, or null.
 *
 * A placed order wins over a preview: if both happened in one turn, the order
 * is the later, truer state. Only successful calls are considered.
 *
 * The footer says "Reply **yes** to place it", so rendering one is a promise
 * that "yes" places *this*. That promise broke when a mutating call was
 * refused: Genie would re-preview the unchanged cart and ask something else
 * entirely - "shall I drop the dosa and start fresh?" - with a bill underneath
 * still offering the dosa. Two different questions, one word to answer them
 * with, and the wrong reading places an order the user never wanted.
 *
 * So a blocked mutation suppresses the preview. A *placed* order is still
 * shown, because that is a receipt for something that already happened rather
 * than an offer, and the user needs to see it whatever else went wrong.
 */
export function billFromCalls(
  calls: { name: string; ok: boolean; result: string }[],
): BillData | null {
  let preview: BillData | null = null;
  let placed: BillData | null = null;
  const blocked = calls.some((c) => !c.ok && MUTATING.has(c.name));

  for (const call of calls) {
    if (!call.ok || !call.result) continue;
    let parsed: Record<string, unknown>;
    try {
      parsed = JSON.parse(call.result);
    } catch {
      continue; // truncated or non-JSON payload
    }
    if (!Array.isArray(parsed.items) || typeof parsed.total !== "number") continue;

    if (call.name === "preview_order") preview = parsed as unknown as BillData;
    if (call.name === "place_order") placed = parsed as unknown as BillData;
  }
  return placed ?? (blocked ? null : preview);
}
