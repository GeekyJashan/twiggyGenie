import type { ToolCall } from "../api";
import { Icon } from "./Icon";

/**
 * The visible tool-call trace (G1).
 *
 * Shown inline with the reply it belongs to, because the interesting part of
 * this project is what the agent *did*, including the calls the server
 * refused. Opens itself when something was blocked - a refusal is the thing
 * most worth reading.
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
        {blocked > 0 && (
          <span className="badge err">
            {blocked} blocked
          </span>
        )}
        {gate?.should_ask && (
          <span className="badge gate">asked · {gate.reason}</span>
        )}
        {gate && !gate.should_ask && !gate.place_order_offered && (
          <span className="badge gate">place_order withheld</span>
        )}
      </summary>

      {calls.map((call, i) => (
        <div className="tool-row" key={`${call.name}-${i}`}>
          <div className="tool-head">
            <span className="tool-name">{call.name}</span>
            {call.result === "running…" ? (
              <span className="badge run">running</span>
            ) : (
              <span className={`badge ${call.ok ? "ok" : "err"}`}>
                {call.ok ? "ok" : "blocked"}
              </span>
            )}
            {call.latency_ms > 0 && (
              <span className="dim" style={{ fontSize: 11.5 }}>
                {call.latency_ms}ms
              </span>
            )}
          </div>
          {Object.keys(call.input ?? {}).length > 0 && (
            <div className="tool-args">{JSON.stringify(call.input)}</div>
          )}
          <div className={`tool-out ${call.ok ? "" : "err"}`}>
            {truncate(call.result, 420)}
          </div>
        </div>
      ))}
    </details>
  );
}

function truncate(value: string, max: number) {
  if (!value) return "(empty)";
  return value.length > max ? `${value.slice(0, max)}…` : value;
}
