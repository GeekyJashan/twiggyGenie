import { useCallback, useEffect, useRef, useState } from "react";
import {
  cancelOrder,
  chat,
  getCart,
  getOrders,
  trackOrder,
  type Cart,
  type GenieEvent,
  type Order,
  type Profile,
  type ToolCall,
} from "./api";
import { CartPanel } from "./components/CartPanel";
import { OrderPanel } from "./components/OrderPanel";
import { Setup } from "./components/Setup";
import { ToolTrace } from "./components/ToolTrace";

interface Turn {
  role: "user" | "genie";
  text: string;
  calls: ToolCall[];
  gate?: { should_ask: boolean; reason: string; place_order_offered: boolean };
  streaming?: boolean;
}

const SUGGESTIONS = [
  "order something spicy under 300 that arrives in 30 minutes",
  "a dessert under 150",
  "chinese food, I'm allergic to soy",
  "bhaiya ek paneer biryani bhej do",
];

const STORAGE_KEY = "twiggy.session";

export default function App() {
  const [token, setToken] = useState<string | null>(null);
  const [profile, setProfile] = useState<Profile | null>(null);
  const [turns, setTurns] = useState<Turn[]>([]);
  const [draft, setDraft] = useState("");
  const [busy, setBusy] = useState(false);
  const [cart, setCart] = useState<Cart | null>(null);
  const [order, setOrder] = useState<Order | null>(null);
  const bottom = useRef<HTMLDivElement>(null);

  // Restore a session so a refresh does not lose the cart.
  useEffect(() => {
    const saved = localStorage.getItem(STORAGE_KEY);
    if (!saved) return;
    try {
      const { token: t, profile: p } = JSON.parse(saved);
      if (t && p) {
        setToken(t);
        setProfile(p);
      }
    } catch {
      localStorage.removeItem(STORAGE_KEY);
    }
  }, []);

  const refresh = useCallback(async () => {
    if (!token) return;
    try {
      const [nextCart, orders] = await Promise.all([
        getCart(token),
        getOrders(token),
      ]);
      setCart(nextCart);
      setOrder(orders[0] ?? null);
    } catch {
      /* transient */
    }
  }, [token]);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  // Live order tracking over SSE (G3).
  useEffect(() => {
    if (!token || !order) return;
    if (order.status === "DELIVERED" || order.status === "CANCELLED") return;
    return trackOrder(token, order.order_id, (updated) => setOrder(updated));
  }, [token, order?.order_id, order?.status]);

  useEffect(() => {
    bottom.current?.scrollIntoView({ behavior: "smooth" });
  }, [turns]);

  function start(nextToken: string, nextProfile: Profile) {
    localStorage.setItem(
      STORAGE_KEY,
      JSON.stringify({ token: nextToken, profile: nextProfile }),
    );
    setToken(nextToken);
    setProfile(nextProfile);
  }

  function reset() {
    localStorage.removeItem(STORAGE_KEY);
    setToken(null);
    setProfile(null);
    setTurns([]);
    setCart(null);
    setOrder(null);
  }

  async function send(message: string) {
    if (!token || !message.trim() || busy) return;
    setBusy(true);
    setDraft("");

    const history = turns
      .filter((t) => t.text.trim())
      .map((t) => ({ role: t.role === "genie" ? "assistant" : "user", content: t.text }));

    setTurns((prev) => [
      ...prev,
      { role: "user", text: message, calls: [] },
      { role: "genie", text: "", calls: [], streaming: true },
    ]);

    const patch = (fn: (turn: Turn) => Turn) =>
      setTurns((prev) => {
        const next = [...prev];
        next[next.length - 1] = fn(next[next.length - 1]);
        return next;
      });

    try {
      for await (const event of chat(token, message, history)) {
        const e = event as GenieEvent;
        if (e.type === "gate") {
          const gate = e;
          patch((t) => ({ ...t, gate }));
        } else if (e.type === "text") {
          patch((t) => ({ ...t, text: t.text + e.text }));
        } else if (e.type === "tool_call") {
          // Show the call the moment it is issued, so a slow tool is visible
          // while it runs rather than appearing only once it returns.
          patch((t) => ({
            ...t,
            calls: [
              ...t.calls,
              {
                name: e.name,
                input: e.input ?? {},
                ok: true,
                result: "running…",
                latency_ms: 0,
              },
            ],
          }));
        } else if (e.type === "tool_result") {
          patch((t) => {
            const calls = [...t.calls];
            for (let i = calls.length - 1; i >= 0; i -= 1) {
              if (calls[i].name === e.name && calls[i].result === "running…") {
                calls[i] = {
                  ...calls[i],
                  ok: e.ok,
                  result: e.result,
                  latency_ms: e.latency_ms,
                };
                return { ...t, calls };
              }
            }
            calls.push({
              name: e.name,
              input: {},
              ok: e.ok,
              result: e.result,
              latency_ms: e.latency_ms,
            });
            return { ...t, calls };
          });
        } else if (e.type === "error") {
          patch((t) => ({ ...t, text: t.text || `⚠ ${e.message}` }));
        }
      }
    } catch (exc) {
      patch((t) => ({
        ...t,
        text: t.text || `⚠ ${exc instanceof Error ? exc.message : String(exc)}`,
      }));
    } finally {
      patch((t) => ({ ...t, streaming: false }));
      setBusy(false);
      void refresh();
    }
  }

  async function doCancel(orderId: string) {
    if (!token) return;
    try {
      setOrder(await cancelOrder(token, orderId));
    } catch {
      /* ignore */
    }
  }

  if (!token || !profile) return <Setup onReady={start} />;

  return (
    <div className="app">
      <header className="topbar">
        <div className="logo">
          Twiggy <span>Genie</span>
        </div>
        <div className="chips">
          <span className="chip diet">{profile.diet}</span>
          {profile.allergens.map((a) => (
            <span className="chip allergen" key={a}>
              no {a.replace("_", " ")}
            </span>
          ))}
          <span className="chip">{profile.city}</span>
        </div>
        <div className="spacer" />
        <button onClick={reset}>New session</button>
      </header>

      <div className="columns">
        <main className="chat">
          <div className="messages">
            <div className="stack">
              {turns.length === 0 && (
                <div className="msg genie">
                  <div className="avatar">G</div>
                  <div className="body">
                    <div className="who">Genie</div>
                    Hi! What would you like to eat? Your {profile.diet} diet
                    {profile.allergens.length > 0 &&
                      ` and ${profile.allergens.join(", ")} allergy`}{" "}
                    are already applied to everything I search.
                  </div>
                </div>
              )}

              {turns.map((turn, index) => (
                <div className={`msg ${turn.role}`} key={index}>
                  <div className="avatar">{turn.role === "genie" ? "G" : "You"[0]}</div>
                  <div className="body">
                    <div className="who">{turn.role === "genie" ? "Genie" : "You"}</div>
                    {turn.text || (turn.streaming ? "…" : "")}
                    {turn.role === "genie" && (
                      <div style={{ marginTop: 10 }}>
                        <ToolTrace calls={turn.calls} gate={turn.gate} />
                      </div>
                    )}
                  </div>
                </div>
              ))}
              <div ref={bottom} />
            </div>
          </div>

          <div className="composer">
            {turns.length === 0 && (
              <div className="suggestions">
                {SUGGESTIONS.map((s) => (
                  <button key={s} onClick={() => void send(s)} disabled={busy}>
                    {s}
                  </button>
                ))}
              </div>
            )}
            <form
              onSubmit={(e) => {
                e.preventDefault();
                void send(draft);
              }}
            >
              <input
                value={draft}
                onChange={(e) => setDraft(e.target.value)}
                placeholder="Order something, or say yes to confirm…"
                disabled={busy}
                autoFocus
              />
              <button className="primary" type="submit" disabled={busy || !draft.trim()}>
                {busy ? "…" : "Send"}
              </button>
            </form>
          </div>
        </main>

        <aside className="side">
          <CartPanel cart={cart} />
          <OrderPanel order={order} onCancel={doCancel} />
          <div className="card">
            <h3>
              <span>Delivering to</span>
            </h3>
            <div className="inner">
              <div style={{ fontSize: 13.5 }}>{profile.address_line}</div>
              <div className="dim" style={{ fontSize: 12, marginTop: 6 }}>
                Read from your profile on every order. Nothing in a restaurant
                description can change it.
              </div>
            </div>
          </div>
        </aside>
      </div>
    </div>
  );
}
