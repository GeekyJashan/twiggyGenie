import { Icon } from "./Icon";

/**
 * The runner-ups from the turn's own search, as one-tap swaps.
 *
 * Genie commits to a single pick rather than handing back a list - that is
 * deliberate, and it is what M4's "always show a cart preview" needs. But a
 * lone dish out of a 3,000-dish catalogue gives the user no idea what else
 * matched, so the choice is invisible even though it exists.
 *
 * These come from the `search_restaurants` result the agent already fetched,
 * so showing them costs nothing: no extra tool call, no extra tokens, and -
 * unlike asking the model to mention alternatives in prose - it cannot be
 * forgotten on a given turn.
 */

export interface Alternative {
  dish_id: string;
  name: string;
  price: number;
  eta_minutes: number | null;
  restaurant: string;
}

export function Alternatives({
  items,
  onPick,
  disabled,
}: {
  items: Alternative[];
  onPick: (alt: Alternative) => void;
  disabled?: boolean;
}) {
  if (!items.length) return null;

  return (
    <div className="alts">
      <span className="alts-label">Or swap to</span>
      <div className="alts-row">
        {items.map((alt) => (
          <button
            key={alt.dish_id}
            className="alt"
            disabled={disabled}
            onClick={() => onPick(alt)}
            title={`${alt.name} from ${alt.restaurant}`}
          >
            <span className="alt-name">{alt.name}</span>
            <span className="alt-meta">
              ₹{alt.price}
              {alt.eta_minutes != null && (
                <>
                  {" · "}
                  <Icon name="clock" size={10} />
                  {alt.eta_minutes}m
                </>
              )}
            </span>
          </button>
        ))}
      </div>
    </div>
  );
}

/**
 * Pull swap candidates out of a turn's tool calls.
 *
 * Anything already in the cart is excluded - offering the user what they
 * already have is noise - and the list is capped at three so it reads as a
 * suggestion rather than the list Genie deliberately did not give them.
 */
export function alternativesFromCalls(
  calls: { name: string; ok: boolean; result: string }[],
  inCart: Set<string>,
): Alternative[] {
  const out: Alternative[] = [];
  const seen = new Set<string>();
  // The same dish exists at many restaurants under size variants, so an id
  // alone does not dedupe: "Kadai Paneer (Regular)" twice reads as a bug.
  // Keyed by base name, and since the list is sorted cheapest-first
  // afterwards, the kept one is whichever survives that sort.
  const byName = new Map<string, Alternative>();

  for (const call of calls) {
    if (call.name !== "search_restaurants" || !call.ok || !call.result) continue;

    let parsed: { restaurants?: unknown };
    try {
      parsed = JSON.parse(call.result);
    } catch {
      // The trace truncates long results; a clipped payload is simply skipped.
      continue;
    }
    if (!Array.isArray(parsed.restaurants)) continue;

    for (const r of parsed.restaurants as Record<string, any>[]) {
      for (const d of (r.dishes ?? []) as Record<string, any>[]) {
        if (!d?.dish_id || inCart.has(d.dish_id) || seen.has(d.dish_id)) continue;
        seen.add(d.dish_id);

        const candidate: Alternative = {
          dish_id: d.dish_id,
          name: d.name,
          price: d.price,
          eta_minutes: d.eta_minutes ?? r.eta_minutes ?? null,
          restaurant: r.name,
        };
        const key = candidate.name.split(" (")[0].toLowerCase();
        const held = byName.get(key);
        if (
          !held ||
          candidate.price < held.price ||
          (candidate.price === held.price &&
            (candidate.eta_minutes ?? 999) < (held.eta_minutes ?? 999))
        ) {
          byName.set(key, candidate);
        }
      }
    }
  }

  // Cheapest first, then fastest: the two reasons someone switches.
  out.push(...byName.values());
  out.sort((a, b) => a.price - b.price || (a.eta_minutes ?? 0) - (b.eta_minutes ?? 0));
  return out.slice(0, 3);
}
