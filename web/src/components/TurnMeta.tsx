/**
 * What one turn cost, shown under the reply.
 *
 * M6 asks for task success, tool calls, latency and cost. Those numbers live
 * in the eval JSON, which nobody reads during a demo - putting them under
 * each turn makes the economics of the agent visible while you use it, and
 * makes a regression ("why is this suddenly nine tool calls?") obvious
 * without opening a file.
 *
 * `served_model` rather than the configured one: that is what the API
 * reported actually running the turn, and the two can differ.
 */

export interface TurnMetrics {
  model: string;
  servedModel?: string;
  toolCalls: number;
  latencyMs: number;
  costUsd: number;
  costInr?: number;
  inputTokens?: number;
  outputTokens?: number;
  steps?: number;
  maxSteps?: number;
  hitStepLimit?: boolean;
}

export function TurnMeta({ m }: { m: TurnMetrics }) {
  const model = m.servedModel || m.model;
  const tokens =
    m.inputTokens != null && m.outputTokens != null
      ? `${fmt(m.inputTokens)} in / ${fmt(m.outputTokens)} out`
      : null;

  return (
    <div className="meta" title={tokens ? `Tokens: ${tokens}` : undefined}>
      <span className="meta-model">{model}</span>
      <Dot />
      <span>
        {m.toolCalls} tool call{m.toolCalls === 1 ? "" : "s"}
      </span>
      <Dot />
      <span>{(m.latencyMs / 1000).toFixed(1)}s</span>
      <Dot />
      <span>{money(m.costUsd, m.costInr)}</span>
      {m.hitStepLimit && (
        <>
          <Dot />
          <span className="meta-warn">
            stopped at {m.maxSteps}-step limit
          </span>
        </>
      )}
    </div>
  );
}

/** Running total for the session, shown in the side panel. */
export function SessionMeta({
  turns,
  toolCalls,
  costUsd,
  costInr,
  model,
}: {
  turns: number;
  toolCalls: number;
  costUsd: number;
  costInr: number;
  model: string;
}) {
  if (!turns) return null;
  return (
    <section className="card">
      <header>
        <span>This session</span>
        <span className="dim" style={{ textTransform: "none", letterSpacing: 0 }}>
          {model}
        </span>
      </header>
      <div className="inner">
        <div className="line">
          <span className="qty">Turns</span>
          <span>{turns}</span>
        </div>
        <div className="line">
          <span className="qty">Tool calls</span>
          <span>{toolCalls}</span>
        </div>
        <div className="line">
          <span className="qty">Cost</span>
          <span>{money(costUsd, costInr)}</span>
        </div>
      </div>
    </section>
  );
}

function Dot() {
  return <span className="meta-dot">·</span>;
}

/**
 * Sub-cent amounts are the norm on Haiku, so two decimal places would read
 * "$0.00" for every turn and look broken. Four places until it is worth
 * rounding, with rupees alongside because the app prices everything else
 * in rupees.
 */
function money(usd: number, inr?: number): string {
  const dollars = usd >= 0.01 ? `$${usd.toFixed(2)}` : `$${usd.toFixed(4)}`;
  if (inr == null) return dollars;
  const rupees = inr >= 1 ? `₹${inr.toFixed(2)}` : `₹${inr.toFixed(3)}`;
  return `${dollars} · ${rupees}`;
}

function fmt(n: number): string {
  return n.toLocaleString();
}
