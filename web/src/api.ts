/**
 * Everything the browser knows how to ask the Twiggy backend.
 *
 * The bearer token is the same one an MCP client would use - Genie is not a
 * privileged client, it just happens to be ours.
 */

export const API_BASE = import.meta.env.VITE_API_URL ?? "";

export type Diet = "veg" | "jain" | "eggetarian" | "nonveg";

export interface Profile {
  user_id: string;
  display_name: string;
  city: string;
  address_line: string;
  diet: Diet;
  allergens: string[];
  budget_default: number | null;
}

export interface CartItem {
  dish_id: string;
  name: string;
  quantity: number;
  unit_price: number;
  line_total: number;
  veg_type: string;
  spice_level: number;
  allergens: string[];
}

export interface Cart {
  cart_id: string;
  restaurant_id: string | null;
  restaurant_name: string | null;
  items: CartItem[];
  item_count: number;
  subtotal: number;
  total: number;
  eta_minutes: number | null;
}

export interface Order {
  order_id: string;
  status: string;
  restaurant_name: string | null;
  items: { dish_id: string; name: string; quantity: number }[];
  total: number;
  eta_minutes: number;
  minutes_remaining: number;
  cancellable: boolean;
  placed_at?: string;
  timeline: { status: string; note: string; at: string }[];
}

export interface ToolCall {
  name: string;
  input: Record<string, unknown>;
  ok: boolean;
  result: string;
  latency_ms: number;
}

function authHeaders(token: string): HeadersInit {
  return { Authorization: `Bearer ${token}`, "Content-Type": "application/json" };
}

async function json<T>(response: Response): Promise<T> {
  if (!response.ok) {
    const body = await response.text();
    throw new Error(body || `${response.status} ${response.statusText}`);
  }
  return response.json() as Promise<T>;
}

export async function createDemoUser(profile: {
  diet: Diet;
  allergens: string[];
  city: string;
  budget: number | null;
}): Promise<{ token: string; profile: Profile }> {
  const response = await fetch(`${API_BASE}/api/eval/token`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(profile),
  });
  return json(response);
}

export async function login(email: string, password: string) {
  const response = await fetch(`${API_BASE}/api/auth/login`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ email, password }),
  });
  return json<{ token: string; profile: Profile }>(response);
}

export async function signup(body: Record<string, unknown>) {
  const response = await fetch(`${API_BASE}/api/auth/signup`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  return json<{ token: string; profile: Profile }>(response);
}

export async function updateProfile(
  token: string,
  changes: Record<string, unknown>,
): Promise<Profile> {
  const response = await fetch(`${API_BASE}/api/auth/me`, {
    method: "PATCH",
    headers: authHeaders(token),
    body: JSON.stringify(changes),
  });
  return json(response);
}

export async function getProfile(token: string) {
  return json<Profile>(
    await fetch(`${API_BASE}/api/auth/me`, { headers: authHeaders(token) }),
  );
}

export async function getCart(token: string) {
  return json<Cart>(
    await fetch(`${API_BASE}/api/cart`, { headers: authHeaders(token) }),
  );
}

export interface ServerConfig {
  enable_swap: boolean;
  /** `undefined` when the server could not be asked - let it decide. */
  genie_thinking: boolean | undefined;
}

/**
 * Feature flags, read from the server once at startup.
 *
 * The swap chips are drawn from search results the browser already has, so
 * the frontend could decide this alone - but then the flag would live in
 * two places and could disagree. The server owns it; this asks.
 *
 * Defaults to everything off if the call fails, because a missing answer
 * should not switch a feature on.
 */
export async function getConfig(): Promise<ServerConfig> {
  try {
    const response = await fetch(`${API_BASE}/health`);
    const data = await response.json();
    return {
      enable_swap: Boolean(data?.enable_swap),
      genie_thinking:
        typeof data?.genie_thinking === "boolean"
          ? data.genie_thinking
          : undefined,
    };
  } catch {
    // Unknown, not false. The caller leaves `thinking` unset so the server
    // picks - guessing here could contradict the deployed default.
    return { enable_swap: false, genie_thinking: undefined };
  }
}

/**
 * Revoke this bearer token server-side.
 *
 * Dropping it from localStorage only hides it from this browser; the token
 * stayed valid for its full 30-day life. Best-effort by design: if the call
 * fails the user is still signed out locally, which is what they asked for.
 */
export async function signOut(token: string): Promise<void> {
  try {
    await fetch(`${API_BASE}/api/auth/logout`, {
      method: "POST",
      headers: authHeaders(token),
    });
  } catch {
    /* offline, or already revoked - the local sign-out still stands */
  }
}

/**
 * Empty the cart. Used when starting a fresh chat on the same account.
 *
 * `confirm_discard` is required by the server for a cart with items in it.
 * Passing it here is honest rather than a formality: the person pressed
 * "New chat", so the consent the rule asks for genuinely exists. Genie has
 * no such shortcut - it has to ask and be told yes.
 */
export async function clearCart(token: string): Promise<Cart> {
  return json(
    await fetch(`${API_BASE}/api/cart?confirm_discard=true`, {
      method: "DELETE",
      headers: authHeaders(token),
    }),
  );
}

export async function getOrders(token: string, limit = 10) {
  return json<Order[]>(
    await fetch(`${API_BASE}/api/orders?limit=${limit}`, {
      headers: authHeaders(token),
    }),
  );
}

/**
 * Cancel an order.
 *
 * `confirm_cancel` is required by the server for every cancellation. It is
 * honest here rather than a formality: the person pressed a button labelled
 * Cancel on the order they are looking at, which is the agreement the rule
 * asks for. Genie has no such shortcut - it has to say what will be
 * cancelled and be told yes.
 */
export async function cancelOrder(token: string, orderId: string) {
  return json<Order>(
    await fetch(
      `${API_BASE}/api/orders/${orderId}/cancel?confirm_cancel=true`,
      { method: "POST", headers: authHeaders(token) },
    ),
  );
}

/** Live order tracking pushed from the server (G3). */
export function trackOrder(
  token: string,
  orderId: string,
  onStatus: (order: Order) => void,
): () => void {
  const controller = new AbortController();
  (async () => {
    try {
      const response = await fetch(
        `${API_BASE}/api/orders/${orderId}/stream`,
        { headers: authHeaders(token), signal: controller.signal },
      );
      if (!response.body) return;
      for await (const [event, data] of readSse(response.body)) {
        if (event === "status") onStatus(JSON.parse(data) as Order);
        if (event === "done") return;
      }
    } catch {
      /* aborted or disconnected */
    }
  })();
  return () => controller.abort();
}

export type GenieEvent =
  | { type: "gate"; should_ask: boolean; reason: string; place_order_offered: boolean }
  | { type: "text"; text: string }
  | { type: "tool_call"; id: string; name: string; input: Record<string, unknown> }
  | { type: "tool_result"; name: string; ok: boolean; result: string; latency_ms: number }
  | { type: "error"; message: string }
  | { type: "done"; [k: string]: unknown };

/** Stream one Genie turn, yielding typed events as they arrive (G1). */
export async function* chat(
  token: string,
  message: string,
  history: { role: string; content: string }[],
  signal?: AbortSignal,
  thinking?: boolean,
): AsyncGenerator<GenieEvent> {
  const response = await fetch(`${API_BASE}/api/genie/chat`, {
    method: "POST",
    headers: authHeaders(token),
    // `thinking` omitted entirely when undefined, so the server default
    // applies rather than the client asserting one.
    body: JSON.stringify({ message, history, ...(thinking === undefined ? {} : { thinking }) }),
    signal,
  });
  if (!response.ok) throw new Error(await response.text());
  if (!response.body) return;

  for await (const [event, data] of readSse(response.body)) {
    yield { type: event, ...JSON.parse(data) } as GenieEvent;
  }
}

/** Minimal SSE reader - the browser's EventSource cannot send headers. */
async function* readSse(
  body: ReadableStream<Uint8Array>,
): AsyncGenerator<[string, string]> {
  const reader = body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";

  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });

    let split: number;
    while ((split = buffer.indexOf("\n\n")) !== -1) {
      const frame = buffer.slice(0, split);
      buffer = buffer.slice(split + 2);

      let event = "message";
      const dataLines: string[] = [];
      for (const line of frame.split("\n")) {
        if (line.startsWith("event: ")) event = line.slice(7).trim();
        else if (line.startsWith("data: ")) dataLines.push(line.slice(6));
      }
      if (dataLines.length) yield [event, dataLines.join("\n")];
    }
  }
}
