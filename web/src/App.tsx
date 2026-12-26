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
import { Auth } from "./components/Auth";
import { ProfilePanel } from "./components/ProfilePanel";
import { ToolTrace } from "./components/ToolTrace";
import { Icon } from "./components/Icon";
import { Markdown } from "./components/Markdown";
import { Bill, billFromCalls } from "./components/Bill";
import { Thinking } from "./components/Thinking";
import { Alternatives, alternativesFromCalls } from "./components/Alternatives";

interface Turn {
  role: "user" | "genie";
  text: string;
  calls: ToolCall[];
  gate?: { should_ask: boolean; reason: string; place_order_offered: boolean };
  streaming?: boolean;
  /** When the request went out, so the wait can be narrated honestly. */
  startedAt?: number;
}

const SUGGESTIONS = [
  "Something spicy under ₹300, here in 30 minutes",
  "A dessert under ₹150",
  "Chinese food — I'm allergic to soy",
  "Bhaiya ek paneer biryani bhej do",
];

const STORAGE_KEY = "twiggy.session";

function autoGrow(el: HTMLTextAreaElement) {
  el.style.height = "auto";
  el.style.height = `${Math.min(el.scrollHeight, 160)}px`;
}

export default function App() {
  const [token, setToken] = useState<string | null>(null);
  const [profile, setProfile] = useState<Profile | null>(null);
  const [turns, setTurns] = useState<Turn[]>([]);
  const [draft, setDraft] = useState("");
  const [busy, setBusy] = useState(false);
  const [cart, setCart] = useState<Cart | null>(null);
  const [order, setOrder] = useState<Order | null>(null);
  const bottom = useRef<HTMLDivElement>(null);
  const input = useRef<HTMLTextAreaElement>(null);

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
    if (input.current) input.current.style.height = "auto";

    const history = turns
      .filter((t) => t.text.trim())
      .map((t) => ({ role: t.role === "genie" ? "assistant" : "user", content: t.text }));

    setTurns((prev) => [
      ...prev,
      { role: "user", text: message, calls: [] },
      { role: "genie", text: "", calls: [], streaming: true, startedAt: Date.now() },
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
        } else if (e.type === "done") {
          // Streaming shows every iteration's text, including the model
          // narrating what it is about to do. `reply` is the final
          // iteration only, so settling on it leaves the answer without the
          // running commentary - and does it regardless of how chatty the
          // model is, which prompting alone did not achieve.
          const final = (e as { reply?: string }).reply;
          if (final) patch((t) => ({ ...t, text: final }));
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

  if (!token || !profile) return <Auth onReady={start} />;

  return (
    <div className="app">
      <header className="topbar">
        <div className="wordmark">
          <span className="dot">
            <Icon name="sparkle" size={14} />
          </span>
          Twiggy <em>Genie</em>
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
        <button className="ghost" onClick={reset}>
          <Icon name="user" size={14} />
          Sign out
        </button>
      </header>

      <div className="columns">
        <main className="chat">
          <div className="messages">
            <div className="stack">
              {turns.length === 0 && (
                <div className="hello">
                  <span className="orb">
                    <Icon name="sparkle" size={22} />
                  </span>
                  <h2>What are you hungry for?</h2>
                  <p>
                    Your {profile.diet} diet
                    {profile.allergens.length > 0 &&
                      ` and ${profile.allergens.join(", ")} allergy`}{" "}
                    {profile.allergens.length > 0 ? "are" : "is"} applied to
                    everything I search — enforced on the server, not by a prompt.
                  </p>
                </div>
              )}

              {turns.map((turn, index) => (
                <article className={`msg ${turn.role}`} key={index}>
                  <div className="avatar">
                    {turn.role === "genie" ? <Icon name="sparkle" size={14} /> : "You"[0]}
                  </div>
                  <div className="body">
                    <div className="who">
                      {turn.role === "genie" ? "Genie" : "You"}
                    </div>
                    <div className="prose">
                      <Markdown text={turn.text} />
                      {turn.streaming && !turn.text && (
                        <Thinking startedAt={turn.startedAt ?? Date.now()} />
                      )}
                    </div>
                    {turn.role === "genie" && (
                      <>
                        {(() => {
                          const bill = billFromCalls(turn.calls);
                          if (!bill) return null;
                          // Only offer swaps while the order is still a
                          // preview - once it is placed, swapping is a new
                          // order, not an edit.
                          const placed = Boolean(bill.order_id);
                          const inCart = new Set(bill.items.map((i) => i.dish_id));
                          const alts = placed
                            ? []
                            : alternativesFromCalls(turn.calls, inCart);
                          return (
                            <>
                              <Bill data={bill} />
                              <Alternatives
                                items={alts}
                                disabled={busy}
                                onPick={(alt) =>
                                  void send(
                                    `swap that for the ${alt.name} from ${alt.restaurant}`,
                                  )
                                }
                              />
                            </>
                          );
                        })()}
                        <ToolTrace calls={turn.calls} gate={turn.gate} />
                      </>
                    )}
                  </div>
                </article>
              ))}
              <div ref={bottom} />
            </div>
          </div>

          <div className="composer">
            <div className="inner">
              {cart && cart.items.length > 0 && (
                <div className="cartbar">
                  <span className="count">{cart.item_count}</span>
                  <span className="where">
                    {cart.restaurant_name ?? "Cart"}
                    {cart.eta_minutes != null && ` · ${cart.eta_minutes} min`}
                  </span>
                  <span className="sum">₹{cart.total}</span>
                </div>
              )}
              {turns.length === 0 && (
                <div className="prompts">
                  {SUGGESTIONS.map((s) => (
                    <button key={s} onClick={() => void send(s)} disabled={busy}>
                      {s}
                    </button>
                  ))}
                </div>
              )}
              <form
                className="inputbar"
                onSubmit={(e) => {
                  e.preventDefault();
                  void send(draft);
                }}
              >
                <textarea
                  ref={input}
                  rows={1}
                  value={draft}
                  onChange={(e) => {
                    setDraft(e.target.value);
                    autoGrow(e.target);
                  }}
                  onKeyDown={(e) => {
                    // Enter sends; Shift+Enter is a newline, as in every
                    // chat app people already know.
                    if (e.key === "Enter" && !e.shiftKey) {
                      e.preventDefault();
                      void send(draft);
                    }
                  }}
                  placeholder="Order something, or say yes to confirm…"
                  disabled={busy}
                  aria-label="Message Genie"
                  autoFocus
                />
                <button
                  className="primary send"
                  type="submit"
                  disabled={busy || !draft.trim()}
                  aria-label="Send message"
                  title="Send"
                >
                  <Icon name="send" size={15} />
                </button>
              </form>
              <p className="hint">
                Enter to send · Shift + Enter for a new line
              </p>
            </div>
          </div>
        </main>

        <aside className="side">
          <CartPanel cart={cart} />
          <OrderPanel order={order} onCancel={doCancel} />
          <ProfilePanel
            profile={profile}
            token={token}
            onUpdated={(next) => {
              setProfile(next);
              localStorage.setItem(
                STORAGE_KEY,
                JSON.stringify({ token, profile: next }),
              );
            }}
          />
        </aside>
      </div>
    </div>
  );
}
