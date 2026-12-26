import { useEffect, useState } from "react";

/**
 * What the user looks at while waiting for the first token.
 *
 * A bare blinking caret is indistinguishable from a hung request, and on a
 * free Render instance the first call after an idle period really does take
 * about fifty seconds to wake. That silence reads as "it just stopped", so
 * the wait is narrated instead: a live dot, then an explanation once it has
 * gone on long enough to be worth explaining.
 */
export function Thinking({ startedAt }: { startedAt: number }) {
  const [elapsed, setElapsed] = useState(0);

  useEffect(() => {
    const id = setInterval(
      () => setElapsed(Math.round((Date.now() - startedAt) / 1000)),
      500,
    );
    return () => clearInterval(id);
  }, [startedAt]);

  return (
    <div className="thinking">
      <span className="pulse" aria-hidden="true" />
      <span>
        {elapsed < 6
          ? "Thinking"
          : elapsed < 20
            ? "Still working"
            : "Waking the server"}
        {elapsed >= 3 && <span className="secs"> · {elapsed}s</span>}
      </span>
      {elapsed >= 20 && (
        <span className="why">
          free instances sleep after a while — the next one will be quick
        </span>
      )}
    </div>
  );
}
