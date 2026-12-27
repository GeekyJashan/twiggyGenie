import type { ToolCall } from "../api";
import { Icon } from "./Icon";

/**
 * The visible tool-call trace (G1).
 *
 * Shown inline with the reply it belongs to, because the interesting part of
 * this project is what the agent *did*, including the calls the server
 * refused. Opens itself when something was blocked - a refusal is the thing
 * most worth reading.
 *
 * Input and output sit side by side and are pretty-printed, because the
 * question being asked of this panel is almost always "what did it send,
 * and what came back?" - and a single wrapped line of minified JSON cannot
 * answer it. Each pane scrolls on its own so a long result does not push
 * the conversation off screen.
 */
export function ToolTrace({
  calls,
  gate,
}: {
  calls: ToolCall[];
  gate?: { should_ask: boolean; reason: string; place_order_offered: boolean };
}) {
  if (!calls.length && !gate) return null;

  const blocked = calls.filter((c) => !c.ok).length;
  const label = calls.length
    ? `${calls.length} tool call${calls.length === 1 ? "" : "s"}`
    : "no tool calls";

  return (
    <details className="trace" open={blocked > 0}>
      <summary>
        <Icon name="chevron" size={13} className="chev" />
        <span>{label}</span>
        {blocked > 0 && <span className="badge err">{blocked} blocked</span>}
        {gate?.should_ask && (
          <span className="badge gate">asked · {gate.reason}</span>
        )}
        {gate && !gate.should_ask && !gate.place_order_offered && (
          <span className="badge gate">place_order withheld</span>
        )}
      </summary>

      {calls.map((call, i) => {
        const running = call.result === "running…";
        return (
          <div className="tool-row" key={`${call.name}-${i}`}>
            <div className="tool-head">
              <span className={`tool-dot ${call.ok ? "ok" : "err"}`} />
              <span className="tool-name">{call.name}</span>
              <span className="tool-sum">{summarise(call)}</span>
              {running ? (
                <span className="badge run">running</span>
              ) : (
                !call.ok && <span className="badge err">blocked</span>
              )}
              {call.latency_ms > 0 && (
                <span className="tool-ms">{call.latency_ms}ms</span>
              )}
            </div>

            <div className="tool-panes">
              <section className="pane-in">
                <h6>Input</h6>
                <pre>{pretty(call.input)}</pre>
              </section>
              <section className={`pane-out ${call.ok ? "" : "err"}`}>
                <h6>Output</h6>
                <pre>{running ? "…" : pretty(call.result)}</pre>
              </section>
            </div>
          </div>
        );
      })}
    </details>
  );
}

/**
 * Two-space-indented JSON when it parses, the raw text when it does not.
 *
 * A guardrail refusal arrives as a plain sentence rather than JSON, and it
 * is the single most useful line in the panel - so a parse failure must
 * show the text, never an error.
 */
function pretty(value: unknown): string {
  if (value == null || value === "") return "(empty)";
  if (typeof value === "string") {
    const text = value.trim();
    if (text.startsWith("{") || text.startsWith("[")) {
      try {
        return JSON.stringify(JSON.parse(text), null, 2);
      } catch {
        return value; // truncated or not JSON after all
      }
    }
    return value;
  }
  try {
    return JSON.stringify(value, null, 2);
  } catch {
    return String(value);
  }
}

/**
 * The one fact worth reading without unfolding anything: how many results,
 * how much it cost, what was refused. Derived from the payload rather than
 * asserted, so it cannot describe a result the call did not produce.
 */
function summarise(call: ToolCall): string {
  if (!call.ok) {
    const code = /\[([a-z_]+)\]/.exec(call.result ?? "");
    return code ? code[1] : "refused";
  }
  const text = call.result ?? "";
  if (!text.trim().startsWith("{")) return "";
  try {
    const data = JSON.parse(text) as Record<string, unknown>;
    if (Array.isArray(data.restaurants)) {
      return `${data.restaurants.length} found`;
    }
    if (Array.isArray(data.orders)) return `${data.orders.length} orders`;
    if (typeof data.item_count === "number") {
      return `${data.item_count} item${data.item_count === 1 ? "" : "s"}` +
        (typeof data.total === "number" ? ` · ₹${data.total}` : "");
    }
    if (typeof data.order_id === "string") return String(data.status ?? "");
    if (Array.isArray(data.dishes)) return `${data.dishes.length} dishes`;
  } catch {
    /* truncated payload - the panes still show it */
  }
  return "";
}
