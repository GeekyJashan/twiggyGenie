import { useCallback, useEffect, useRef, useState } from "react";
import {
  cancelOrder,
  chat,
  clearCart,
  getConfig,
  signOut,
  getCart,
  getOrders,
  trackOrder,
  type Cart,
  type Diet,
  type GenieEvent,
  type Order,
  type Profile,
  type ToolCall,
} from "./api";
import { CartPanel } from "./components/CartPanel";
import { OrderPanel } from "./components/OrderPanel";
import { Auth } from "./components/Auth";
import { ProfilePanel } from "./components/ProfilePanel";
import { PastOrders } from "./components/PastOrders";
import {
  listen,
  speak,
  speechInputSupported,
  speechOutputSupported,
  stopSpeaking,
  primeVoices,
  type Listener,
} from "./voice";
import { ToolTrace } from "./components/ToolTrace";
import { Icon } from "./components/Icon";
import { Markdown } from "./components/Markdown";
import { Bill, billFromCalls } from "./components/Bill";
import { Thinking } from "./components/Thinking";
import { Alternatives, alternativesFromCalls } from "./components/Alternatives";
import { Sidebar } from "./components/Sidebar";
import { TurnMeta, type TurnMetrics } from "./components/TurnMeta";
import {
  activeSession,
  newChat,
  forgetSession,
  loadSessions,
  forStorage,
  saveSession,
  startSession,
  switchTo,
  type Session,
  type StoredTurn,
} from "./sessions";

interface Turn {
  role: "user" | "genie";
  text: string;
  calls: ToolCall[];
  gate?: { should_ask: boolean; reason: string; place_order_offered: boolean };
  streaming?: boolean;
  /** When the request went out, so the wait can be narrated honestly. */
  startedAt?: number;
  /** Cost, model and tool count, filled in when the turn completes. */
  metrics?: TurnMetrics;
}

const SUGGESTIONS = [
  "Something spicy under ₹300, here in 30 minutes",
  "A dessert under ₹150",
  "Chinese food — I'm allergic to soy",
  "Bhaiya ek paneer biryani bhej do",
];


/** A stored turn, back in the shape the chat renders. */
function fromStorage(turn: StoredTurn): Turn {
  return {
    role: turn.role,
    text: turn.text,
    calls: (turn.calls ?? []) as ToolCall[],
    gate: turn.gate,
    metrics: turn.metrics,
  };
}

function autoGrow(el: HTMLTextAreaElement) {
  el.style.height = "auto";
  el.style.height = `${Math.min(el.scrollHeight, 160)}px`;
}

/**
 * The name to greet, or an empty string when there isn't one worth using.
 *
 * `display_name` defaults to "Guest" on the server for an account that
 * never set one (`models.py:177`), and "What are you hungry for, Guest?"
 * is worse than no greeting at all. A full name is trimmed to its first
 * word, because "hungry for, Jashan Sehgal?" reads like a summons.
 */
/**
 * What the empty state promises, in the user's terms.
 *
 * This used to read "...applied to everything I search - enforced on the
 * server, not by a prompt". True, and the right thing to tell an engineer
 * reading the repo, but a person ordering dinner has no idea what either
 * half means. The guarantee belongs in the README; the screen should just
 * say what will happen to their food.
 *
 * "nonveg" is the absence of a restriction rather than one of its own, so
 * it is never mentioned - "I'll stick to nonveg food" promises nothing.
 */
function dietPromise(diet: Diet, allergens: string[]): string {
  const avoid =
    allergens.length > 1
      ? `${allergens.slice(0, -1).join(", ")} or ${allergens.at(-1)}`
      : allergens[0];
  const keeps = diet !== "nonveg" ? `I'll stick to ${diet} food` : "";
  const skips = avoid ? `skip anything with ${avoid}` : "";

  if (keeps && skips) return `${keeps} and ${skips}.`;
  if (keeps) return `${keeps}.`;
  if (skips) return `I'll ${skips}.`;
  return "Tell me what you feel like and I'll find it.";
}

function greetingName(displayName: string | undefined): string {
  const first = (displayName ?? "").trim().split(/\s+/)[0] ?? "";
  return first.toLowerCase() === "guest" ? "" : first;
}

export default function App() {
  const [sessions, setSessions] = useState<Session[]>([]);
  const [activeId, setActiveId] = useState<string | null>(null);
  const [token, setToken] = useState<string | null>(null);
  const [profile, setProfile] = useState<Profile | null>(null);
  // Set when the user explicitly asks for a new session, so the auth screen
  // shows even though a usable session already exists.
  const [startingNew, setStartingNew] = useState(false);
  const [turns, setTurns] = useState<Turn[]>([]);
  const [draft, setDraft] = useState("");
  const [busy, setBusy] = useState(false);
  const [cart, setCart] = useState<Cart | null>(null);
  const [order, setOrder] = useState<Order | null>(null);
  const [pastOrders, setPastOrders] = useState<Order[]>([]);
  // Only meaningful below 1000px, where the rail collapses into a drawer.
  const [railOpen, setRailOpen] = useState(false);
  // Server-owned feature flags; swap chips stay off unless the API
  // says otherwise, so the flag cannot disagree between the two halves.
  const [swapEnabled, setSwapEnabled] = useState(false);
  // Extended thinking. Seeded from the server, then the user's choice wins
  // and sticks - it is a speed/quality dial they can feel, not a secret.
  const [thinking, setThinking] = useState<boolean | undefined>(undefined);

  // Voice. Input is push-to-talk; output is a preference that sticks,
  // because having every reply read aloud is a strong opinion either way.
  const [listening, setListening] = useState(false);
  const [voiceError, setVoiceError] = useState("");
  const [speakReplies, setSpeakReplies] = useState(() => {
    try {
      return localStorage.getItem("twiggy.speak") === "on";
    } catch {
      return false;
    }
  });
  const listener = useRef<Listener | null>(null);
  const canHear = speechInputSupported();
  const canSpeak = speechOutputSupported();
  const bottom = useRef<HTMLDivElement>(null);
  const input = useRef<HTMLTextAreaElement>(null);

  // The voice list loads asynchronously; ask for it now so the first spoken
  // reply already has the Indian voice rather than the default American one.
  useEffect(primeVoices, []);

  useEffect(() => {
    void getConfig().then((c) => {
      setSwapEnabled(c.enable_swap);
      let stored: string | null = null;
      try {
        stored = localStorage.getItem("twiggy.thinking");
      } catch {
        /* private mode - fall back to the server default */
      }
      // The user's own choice wins; otherwise follow the server. If the
      // server could not be reached, stay undefined so the request omits
      // the field and the server still decides.
      setThinking(stored === null ? c.genie_thinking : stored === "on");
    });
  }, []);

  // Restore the last active session so a refresh does not lose the cart.
  useEffect(() => {
    setSessions(loadSessions());
    const current = activeSession();
    if (current) {
      setActiveId(current.id);
      setToken(current.token);
      setProfile(current.profile);
      setTurns(current.turns.map(fromStorage));
    }
  }, []);

  // Persist the transcript as it grows, so switching away and back keeps it.
  useEffect(() => {
    if (!activeId || !turns.length) return;
    saveSession(activeId, {
      // The whole turn, not just its text: the tool trace, the bill and
      // the per-turn cost are the interesting part of this interface, and
      // dropping them made switching sessions look like data loss.
      turns: turns
        .filter((t) => t.text.trim() && !t.streaming)
        .map(forStorage),
    });
    setSessions(loadSessions());
  }, [activeId, turns]);

  const refresh = useCallback(async () => {
    if (!token) return;
    try {
      const [nextCart, orders] = await Promise.all([
        getCart(token),
        getOrders(token),
      ]);
      setCart(nextCart);
      setOrder(orders[0] ?? null);
      // Everything after the newest one: the live order has its own card.
      setPastOrders(orders.slice(1));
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
    const session = startSession(nextToken, nextProfile);
    setSessions(loadSessions());
    setActiveId(session.id);
    setToken(nextToken);
    setProfile(nextProfile);
    setTurns([]);
    setCart(null);
    setOrder(null);
    setPastOrders([]);
    setStartingNew(false);
  }

  function apply(session: Session | null) {
    setActiveId(session?.id ?? null);
    setToken(session?.token ?? null);
    setProfile(session?.profile ?? null);
    setTurns(session ? session.turns.map(fromStorage) : []);
    setCart(null);
    setOrder(null);
    setPastOrders([]);
    setSessions(loadSessions());
  }

  /**
   * A clean slate on the same account. The cart is emptied server-side as
   * well: leaving items behind means the next "yes" could place an order the
   * user had mentally abandoned, and the cart panel would show lines with no
   * conversation explaining them.
   */
  async function beginNewChat() {
    if (!token || !profile) return;
    try {
      await clearCart(token);
    } catch {
      /* a stale cart is not worth blocking a new chat over */
    }
    const session = newChat(token, profile);
    setSessions(loadSessions());
    setActiveId(session.id);
    setTurns([]);
    setCart(null);
    setOrder(null);
    setPastOrders([]);
  }

  /** Sign out: revoke the token on the server, then drop it locally. */
  function reset() {
    if (token) void signOut(token);
    if (activeId) apply(forgetSession(activeId));
    else apply(null);
  }

  /**
   * Drop one stored session. Revoked server-side too, because "Forget" on a
   * list of saved logins should mean the credential stops working, not that
   * this browser stops showing it.
   */
  function forget(id: string) {
    const victim = sessions.find((s) => s.id === id);
    if (victim) void signOut(victim.token);
    apply(forgetSession(id));
  }

  /**
   * Push to talk. Partial results land in the composer so the words are
   * visible as they are recognised; the final transcript sends itself,
   * because having to reach for the keyboard defeats ordering by voice.
   */
  function toggleMic() {
    setVoiceError("");
    if (listening) {
      listener.current?.stop();
      return;
    }
    stopSpeaking(); // never listen to our own voice
    const handle = listen({
      onPartial: (text) => setDraft(text),
      onFinal: (text) => {
        setDraft("");
        void send(text);
      },
      onError: (message) => setVoiceError(message),
      onEnd: () => {
        setListening(false);
        listener.current = null;
      },
    });
    if (!handle) {
      setVoiceError("This browser cannot listen. Try Chrome or Edge.");
      return;
    }
    listener.current = handle;
    setListening(true);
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
      for await (const event of chat(token, message, history, undefined, thinking)) {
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
          const d = e as Record<string, any>;
          const usage = d.usage ?? {};
          patch((t) => ({
            ...t,
            metrics: {
              model: d.model ?? "",
              servedModel: d.served_model,
              toolCalls: (d.tool_calls ?? []).length,
              latencyMs: d.latency_ms ?? 0,
              costUsd: usage.cost_usd ?? 0,
              costInr: usage.cost_inr,
              inputTokens: usage.input_tokens,
              outputTokens: usage.output_tokens,
              steps: d.steps_used,
              maxSteps: d.max_steps,
              hitStepLimit: Boolean(d.hit_step_limit),
            },
          }));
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
      let spoken = "";
      patch((t) => {
        spoken = t.text;
        return { ...t, streaming: false };
      });
      // Only the final reply, and only once the turn is settled - speaking
      // the stream would read half-sentences as they arrive.
      if (speakReplies && spoken) speak(spoken);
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

  if (!token || !profile || startingNew)
    return (
      <Auth
        onReady={start}
        // Only offered when there is actually a session behind this screen.
        onCancel={
          startingNew && token && profile
            ? () => setStartingNew(false)
            : undefined
        }
      />
    );

  // Computed once; the empty state reads it and nothing else does.
  const hello = greetingName(profile.display_name);

  return (
    <div className="app">
      <Sidebar
        sessions={sessions}
        activeId={activeId}
        profile={profile}
        open={railOpen}
        onClose={() => setRailOpen(false)}
        onSwitch={(id) => {
          apply(switchTo(id));
          setRailOpen(false);
        }}
        onNewChat={() => {
          void beginNewChat();
          setRailOpen(false);
        }}
        onAddAccount={() => setStartingNew(true)}
        onForget={forget}
        onSignOut={reset}
      />

      <div className="main">
        <header className="topbar">
          <button
            className="ghost rail-toggle"
            aria-label="Show conversations"
            onClick={() => setRailOpen(true)}
          >
            <Icon name="menu" size={16} />
          </button>
          <span className="enforced">Enforced for you</span>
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
          <button
            className={`ghost think-toggle ${thinking ? "on" : ""}`}
            aria-pressed={Boolean(thinking)}
            title={
              thinking
                ? "Thinking on — more careful, slower"
                : "Thinking off — faster, may choose less well"
            }
            onClick={() => {
              const next = !thinking;
              setThinking(next);
              try {
                localStorage.setItem("twiggy.thinking", next ? "on" : "off");
              } catch {
                /* private mode - the toggle still works for this session */
              }
            }}
          >
            {thinking ? "Thinking" : "Fast"}
          </button>
          {canSpeak && (
            <button
              className={`ghost speak-toggle ${speakReplies ? "on" : ""}`}
              aria-pressed={speakReplies}
              title={
                speakReplies ? "Replies are read aloud" : "Read replies aloud"
              }
              onClick={() => {
                const next = !speakReplies;
                setSpeakReplies(next);
                if (!next) stopSpeaking();
                try {
                  localStorage.setItem("twiggy.speak", next ? "on" : "off");
                } catch {
                  /* private mode - the toggle still works for this session */
                }
              }}
            >
              <Icon name={speakReplies ? "speaker" : "muted"} size={15} />
            </button>
          )}
        </header>

        <div className="columns">
          <main className="chat">
            <div className={`messages ${turns.length === 0 ? "empty" : ""}`}>
              <div className="stack">
                {turns.length === 0 && (
                  <div className="hello">
                    <span className="orb">
                      <Icon name="sparkle" size={22} />
                    </span>
                    <h2>{`What are you hungry for${hello ? `, ${hello}` : ""}?`}</h2>
                    <p>{dietPromise(profile.diet, profile.allergens)}</p>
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
                            const alts =
                              placed || !swapEnabled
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
                          {turn.metrics && <TurnMeta m={turn.metrics} />}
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
                  {canHear && (
                    <button
                      type="button"
                      className={`mic ${listening ? "on" : ""}`}
                      onClick={toggleMic}
                      disabled={busy}
                      aria-pressed={listening}
                      aria-label={listening ? "Stop listening" : "Order by voice"}
                      title={listening ? "Stop listening" : "Order by voice"}
                    >
                      <Icon name="mic" size={15} />
                    </button>
                  )}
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
                {voiceError && <p className="hint err">{voiceError}</p>}
                <p className="hint">
                  {listening
                    ? "Listening… speak your order, it sends when you stop."
                    : "Enter to send · Shift + Enter for a new line"}
                </p>
              </div>
            </div>
          </main>

          <aside className="side">
            <CartPanel cart={cart} />
            <OrderPanel order={order} onCancel={doCancel} />
            <PastOrders
              orders={pastOrders}
              busy={busy}
              onReorder={(previous) =>
                void send(
                  `order the ${previous.items
                    .map((i) => i.name)
                    .join(" and ")} from ${previous.restaurant_name} again`,
                )
              }
            />
            <ProfilePanel
              profile={profile}
              token={token}
              onUpdated={(next) => {
                setProfile(next);
                // Keep the stored session in step, so the switcher shows the
                // edited diet rather than the one it was created with.
                if (activeId) {
                  saveSession(activeId, { profile: next });
                  setSessions(loadSessions());
                }
              }}
            />
          </aside>
        </div>
      </div>
    </div>
  );
}
