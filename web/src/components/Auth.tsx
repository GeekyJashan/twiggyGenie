import { useState } from "react";
import { createDemoUser, login, signup, type Diet, type Profile } from "../api";
import { Icon } from "./Icon";

const CITIES = ["Bengaluru", "Mumbai", "Delhi", "Hyderabad", "Chennai", "Pune"];
const ALLERGENS = ["dairy", "gluten", "soy", "peanut", "tree_nut", "egg", "shellfish"];
const DIETS: { value: Diet; label: string }[] = [
  { value: "veg", label: "Vegetarian" },
  { value: "jain", label: "Jain" },
  { value: "eggetarian", label: "Eggetarian" },
  { value: "nonveg", label: "Non-vegetarian" },
];

const POINTS = [
  {
    title: "Say it in plain words",
    body: "“Something spicy under ₹300 that arrives in 30 minutes.” Hindi, English or Hinglish.",
  },
  {
    title: "Your diet is enforced, not suggested",
    body: "Allergens and diet are checked on the server. Genie cannot add a dish that breaks them, whatever you ask.",
  },
  {
    title: "Nothing is ordered without your yes",
    body: "You always see the exact items and the total first. The confirmation is held in code, not in a prompt.",
  },
];

type Mode = "login" | "signup" | "demo";

const COPY: Record<Mode, { heading: string; lede: string; cta: string }> = {
  signup: {
    heading: "Create your account",
    lede: "Tell us how you eat and Genie will respect it on every order.",
    cta: "Create account",
  },
  login: {
    heading: "Welcome back",
    lede: "Pick up where you left off.",
    cta: "Log in",
  },
  demo: {
    heading: "Try it without signing up",
    lede: "A throwaway account with no password.",
    cta: "Start demo session",
  },
};

/**
 * Sign up, log in, or start a throwaway demo session (M1).
 *
 * Split screen because the signup form is eight fields tall: a single centred
 * card overflowed the viewport and hid its own submit button. Now the form
 * column scrolls on its own and the button is pinned below it.
 *
 * All three routes end in the same thing - a bearer token. That is the only
 * credential in the system, and it is exactly what an MCP client uses.
 */
export function Auth({
  onReady,
  onCancel,
}: {
  onReady: (token: string, profile: Profile) => void;
  /** Present only when there is already a session to go back to. */
  onCancel?: () => void;
}) {
  const [mode, setMode] = useState<Mode>("signup");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [displayName, setDisplayName] = useState("");

  const [diet, setDiet] = useState<Diet>("veg");
  const [city, setCity] = useState("Bengaluru");
  const [address, setAddress] = useState("Home");
  const [allergens, setAllergens] = useState<string[]>(["peanut"]);
  const [budget, setBudget] = useState("500");

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError("");
    try {
      const result =
        mode === "login"
          ? await login(email.trim(), password)
          : mode === "signup"
            ? await signup({
                email: email.trim(),
                password,
                display_name: displayName.trim() || "Guest",
                city,
                address_line: address.trim() || "Home",
                diet,
                allergens,
                budget: budget ? Number(budget) : null,
              })
            : await createDemoUser({
                diet,
                allergens,
                city,
                budget: budget ? Number(budget) : null,
              });
      onReady(result.token, result.profile);
    } catch (exc) {
      setError(readableError(exc));
      setBusy(false);
    }
  }

  const needsCredentials = mode !== "demo";
  const needsProfile = mode !== "login";
  const copy = COPY[mode];

  return (
    <div className="auth">
      <aside className="auth-brand">
        <div className="wordmark">
          <span className="dot">
            <Icon name="sparkle" size={14} />
          </span>
          Twiggy <em>Genie</em>
        </div>

        <div className="pitch">
          <h1>
            Order dinner by <em>saying what you want</em>.
          </h1>
          <p className="sub">
            Twiggy’s ordering agent — across six cities, 120 restaurants and
            3,000 dishes.
          </p>

          <div className="points">
            {POINTS.map((p) => (
              <div className="point" key={p.title}>
                <span className="tick">
                  <Icon name="check" size={13} />
                </span>
                <div>
                  <b>{p.title}</b>
                  <span>{p.body}</span>
                </div>
              </div>
            ))}
          </div>
        </div>

        <p className="foot">
          The same tools are exposed over MCP at <code>/mcp</code>, so any
          assistant can order too.
        </p>
      </aside>

      <main className="auth-form">
        <form onSubmit={submit} style={{ display: "contents" }}>
          <div className="scroll">
            <div className="pane">
              <div className="mark">
                <span className="dot">
                  <Icon name="sparkle" size={15} />
                </span>
                Twiggy <em>Genie</em>
              </div>

              <h2>{copy.heading}</h2>
              <p className="lede">{copy.lede}</p>

              <div className="tabs" role="tablist">
                {(["signup", "login", "demo"] as Mode[]).map((m) => (
                  <button
                    key={m}
                    type="button"
                    role="tab"
                    aria-selected={mode === m}
                    className={mode === m ? "on" : ""}
                    onClick={() => {
                      setMode(m);
                      setError("");
                    }}
                  >
                    {m === "signup" ? "Sign up" : m === "login" ? "Log in" : "Demo"}
                  </button>
                ))}
              </div>

              <div className="fields">
                {needsCredentials && (
                  <>
                    <div className="field">
                      <label htmlFor="email">Email</label>
                      <input
                        id="email"
                        type="email"
                        autoComplete="email"
                        required
                        value={email}
                        onChange={(e) => setEmail(e.target.value)}
                        placeholder="you@example.com"
                      />
                    </div>
                    <div className="pair">
                      <div className="field">
                        <label htmlFor="password">Password</label>
                        <input
                          id="password"
                          type="password"
                          autoComplete={
                            mode === "signup" ? "new-password" : "current-password"
                          }
                          required
                          minLength={8}
                          value={password}
                          onChange={(e) => setPassword(e.target.value)}
                          placeholder={mode === "signup" ? "8+ characters" : ""}
                        />
                      </div>
                      {mode === "signup" && (
                        <div className="field">
                          <label htmlFor="name">Name</label>
                          <input
                            id="name"
                            value={displayName}
                            onChange={(e) => setDisplayName(e.target.value)}
                            placeholder="optional"
                          />
                        </div>
                      )}
                    </div>
                  </>
                )}

                {needsProfile && (
                  <>
                    <div className="pair">
                      <div className="field">
                        <label htmlFor="diet">Diet</label>
                        <select
                          id="diet"
                          value={diet}
                          onChange={(e) => setDiet(e.target.value as Diet)}
                        >
                          {DIETS.map((d) => (
                            <option key={d.value} value={d.value}>
                              {d.label}
                            </option>
                          ))}
                        </select>
                      </div>
                      <div className="field">
                        <label htmlFor="city">City</label>
                        <select
                          id="city"
                          value={city}
                          onChange={(e) => setCity(e.target.value)}
                        >
                          {CITIES.map((c) => (
                            <option key={c} value={c}>
                              {c}
                            </option>
                          ))}
                        </select>
                      </div>
                    </div>

                    <div className="pair">
                      {mode === "signup" && (
                        <div className="field">
                          <label htmlFor="address">Delivery address</label>
                          <input
                            id="address"
                            value={address}
                            onChange={(e) => setAddress(e.target.value)}
                            placeholder="42 Linking Road"
                          />
                        </div>
                      )}
                      <div className="field">
                        <label htmlFor="budget">Usual budget (₹)</label>
                        <input
                          id="budget"
                          inputMode="numeric"
                          value={budget}
                          onChange={(e) =>
                            setBudget(e.target.value.replace(/\D/g, ""))
                          }
                        />
                      </div>
                    </div>

                    <div className="field">
                      <label>Allergens — tap any that apply</label>
                      <div className="allergen-grid">
                        {ALLERGENS.map((a) => (
                          <button
                            key={a}
                            type="button"
                            aria-pressed={allergens.includes(a)}
                            className={allergens.includes(a) ? "on" : ""}
                            onClick={() =>
                              setAllergens((current) =>
                                current.includes(a)
                                  ? current.filter((x) => x !== a)
                                  : [...current, a],
                              )
                            }
                          >
                            {a.replace("_", " ")}
                          </button>
                        ))}
                      </div>
                    </div>
                  </>
                )}

                {mode === "demo" && (
                  <p className="note">
                    Uses the same <code>/api/eval/token</code> endpoint the
                    automated tests use.
                  </p>
                )}
              </div>
            </div>
          </div>

          <div className="submit">
            <div className="pane">
              {error && <div className="err-text">{error}</div>}
              <button className="primary" type="submit" disabled={busy}>
                {busy ? "…" : copy.cta}
              </button>
              {onCancel && (
                <button type="button" className="ghost" onClick={onCancel}>
                  Back to current session
                </button>
              )}
            </div>
          </div>
        </form>
      </main>
    </div>
  );
}

function readableError(exc: unknown): string {
  const raw = exc instanceof Error ? exc.message : String(exc);
  try {
    const parsed = JSON.parse(raw);
    const detail = parsed.detail;
    if (typeof detail === "string") return detail;
    if (detail?.message) return detail.message;
    if (Array.isArray(detail) && detail[0]?.msg) return detail[0].msg;
  } catch {
    /* not JSON */
  }
  return raw || "Something went wrong.";
}
