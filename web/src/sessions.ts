import type { Profile } from "./api";
import type { TurnMetrics } from "./components/TurnMeta";

/**
 * Recent sessions, kept in the browser.
 *
 * A "session" here is one Twiggy user plus the transcript held against it.
 * Each demo signup mints a fresh user server-side, so switching sessions
 * switches *account* - the cart, orders and preference history all follow the
 * token, because they are keyed to the user row rather than to anything the
 * browser holds.
 *
 * Browser storage is the right home for this: the list is a convenience for
 * one person on one device, nothing here is authoritative, and losing it
 * costs the user only the transcript. Tokens do live here, which is the same
 * exposure as staying signed in anywhere else - "Forget" removes one,
 * "Sign out" removes the active one.
 */

export interface StoredCall {
  name: string;
  input: Record<string, unknown>;
  ok: boolean;
  result: string;
  latency_ms: number;
}

export interface StoredTurn {
  role: "user" | "genie";
  text: string;
  /** The tool trace, so switching back shows what the agent actually did. */
  calls?: StoredCall[];
  gate?: { should_ask: boolean; reason: string; place_order_offered: boolean };
  /** Model, cost, latency - the per-turn footer. */
  metrics?: TurnMetrics;
}

/**
 * Per tool result kept in storage.
 *
 * Results are sent to the browser in full now, and a single
 * `search_restaurants` is ~9KB. Five sessions of those would pass the
 * ~5MB localStorage quota and the whole history would silently stop
 * saving. 3KB keeps a `preview_order` payload whole - which is what the
 * bill is rendered from, the part worth protecting - while truncating the
 * large searches, where the trace is informative rather than load-bearing.
 */
const MAX_STORED_RESULT = 3000;

/** Strip a live turn down to what is worth keeping, and bound its size. */
export function forStorage(turn: {
  role: "user" | "genie";
  text: string;
  calls?: StoredCall[];
  gate?: StoredTurn["gate"];
  metrics?: TurnMetrics;
}): StoredTurn {
  const stored: StoredTurn = { role: turn.role, text: turn.text };
  if (turn.calls?.length) {
    stored.calls = turn.calls.map((c) => ({
      name: c.name,
      input: c.input ?? {},
      ok: c.ok,
      result:
        c.result && c.result.length > MAX_STORED_RESULT
          ? `${c.result.slice(0, MAX_STORED_RESULT)}\n\n[… truncated for storage]`
          : c.result,
      latency_ms: c.latency_ms,
    }));
  }
  if (turn.gate) stored.gate = turn.gate;
  if (turn.metrics) stored.metrics = turn.metrics;
  return stored;
}

export interface Session {
  id: string;
  token: string;
  profile: Profile;
  /** Enough transcript to recognise it in a list, not the whole history. */
  turns: StoredTurn[];
  createdAt: number;
  updatedAt: number;
}

const KEY = "twiggy.sessions";
const ACTIVE = "twiggy.active";
const LEGACY = "twiggy.session";

/** Deliberately small: this is a recent-list, not an archive. */
export const MAX_SESSIONS = 5;

function read<T>(key: string, fallback: T): T {
  try {
    const raw = localStorage.getItem(key);
    return raw ? (JSON.parse(raw) as T) : fallback;
  } catch {
    // Corrupt or unavailable storage must not take the app down with it.
    return fallback;
  }
}

function write(key: string, value: unknown): void {
  try {
    localStorage.setItem(key, JSON.stringify(value));
  } catch {
    /* private mode, or quota - the app works without persistence */
  }
}

export function loadSessions(): Session[] {
  const sessions = read<Session[]>(KEY, []);

  // One-time lift of the single-session format this replaced, so an open tab
  // does not get signed out by the upgrade.
  if (!sessions.length) {
    const legacy = read<{ token?: string; profile?: Profile } | null>(LEGACY, null);
    if (legacy?.token && legacy.profile) {
      const migrated: Session = {
        id: crypto.randomUUID(),
        token: legacy.token,
        profile: legacy.profile,
        turns: [],
        createdAt: Date.now(),
        updatedAt: Date.now(),
      };
      write(KEY, [migrated]);
      write(ACTIVE, migrated.id);
      localStorage.removeItem(LEGACY);
      return [migrated];
    }
  }
  return sessions.sort((a, b) => b.updatedAt - a.updatedAt);
}

export function activeSession(): Session | null {
  const id = read<string | null>(ACTIVE, null);
  if (!id) return null;
  return loadSessions().find((s) => s.id === id) ?? null;
}

/**
 * A fresh conversation on the account that is already signed in.
 *
 * Distinct from `startSession`, which mints a new Twiggy user. "New chat"
 * should not sign anyone out - that was the original mistake here: it sent
 * the user back to the auth screen when all they wanted was a clean slate.
 */
export function newChat(token: string, profile: Profile): Session {
  return startSession(token, profile);
}

export function startSession(token: string, profile: Profile): Session {
  const session: Session = {
    id: crypto.randomUUID(),
    token,
    profile,
    turns: [],
    createdAt: Date.now(),
    updatedAt: Date.now(),
  };
  // Newest first, oldest beyond the cap dropped.
  const next = [session, ...loadSessions()].slice(0, MAX_SESSIONS);
  write(KEY, next);
  write(ACTIVE, session.id);
  return session;
}

export function saveSession(
  id: string,
  patch: Partial<Pick<Session, "turns" | "profile">>,
): void {
  const next = loadSessions().map((s) =>
    s.id === id ? { ...s, ...patch, updatedAt: Date.now() } : s,
  );
  write(KEY, next);
}

export function switchTo(id: string): Session | null {
  const found = loadSessions().find((s) => s.id === id);
  if (found) write(ACTIVE, id);
  return found ?? null;
}

export function forgetSession(id: string): Session | null {
  const next = loadSessions().filter((s) => s.id !== id);
  write(KEY, next);
  const stillActive = read<string | null>(ACTIVE, null);
  if (stillActive === id) {
    const promoted = next[0] ?? null;
    if (promoted) write(ACTIVE, promoted.id);
    else localStorage.removeItem(ACTIVE);
    return promoted;
  }
  return activeSession();
}

/** A one-line description for the switcher. */
export function describe(session: Session): string {
  const firstUser = session.turns.find((t) => t.role === "user");
  if (firstUser?.text) {
    return firstUser.text.length > 38
      ? `${firstUser.text.slice(0, 38)}…`
      : firstUser.text;
  }
  return "New conversation";
}

export function relativeTime(ms: number): string {
  const mins = Math.round((Date.now() - ms) / 60000);
  if (mins < 1) return "just now";
  if (mins < 60) return `${mins}m ago`;
  const hours = Math.round(mins / 60);
  if (hours < 24) return `${hours}h ago`;
  return `${Math.round(hours / 24)}d ago`;
}
