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

type Mode = "login" | "signup" | "demo";

/**
 * Sign up, log in, or start a throwaway demo session (M1).
 *
 * All three end the same way: a bearer token. That is the only credential in
 * the system, and it is exactly what an MCP client uses - Genie is not a
 * privileged client, it just happens to be ours.
 */
export function Auth({
  onReady,
}: {
  onReady: (token: string, profile: Profile) => void;
}) {
  const [mode, setMode] = useState<Mode>("signup");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  // Credentials
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [displayName, setDisplayName] = useState("");

  // Profile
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

  return (
    <div className="auth">
      <div className="auth-card">
        <div className="auth-head">
          <span className="orb">
            <Icon name="sparkle" size={20} />
          </span>
          <h1>Twiggy Genie</h1>
          <p>
            {mode === "login"
              ? "Welcome back."
              : mode === "demo"
                ? "A throwaway account, no password."
                : "Order food by just saying what you want."}
          </p>
        </div>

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

        <form className="auth-body" onSubmit={submit}>
          {mode === "demo" && (
            <p className="note">
              Creates a throwaway account with no password — the same{" "}
              <code>/api/eval/token</code> endpoint the automated tests use.
            </p>
          )}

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
              <div className="field">
                <label htmlFor="password">Password</label>
                <input
                  id="password"
                  type="password"
                  autoComplete={mode === "signup" ? "new-password" : "current-password"}
                  required
                  minLength={8}
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  placeholder={mode === "signup" ? "at least 8 characters" : ""}
                />
              </div>
            </>
          )}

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

          {needsProfile && (
            <>
              <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 12 }}>
                <div className="field">
                  <label htmlFor="diet">Diet</label>
                  <select id="diet" value={diet} onChange={(e) => setDiet(e.target.value as Diet)}>
                    {DIETS.map((d) => (
                      <option key={d.value} value={d.value}>{d.label}</option>
                    ))}
                  </select>
                </div>
                <div className="field">
                  <label htmlFor="city">City</label>
                  <select id="city" value={city} onChange={(e) => setCity(e.target.value)}>
                    {CITIES.map((c) => (
                      <option key={c} value={c}>{c}</option>
                    ))}
                  </select>
                </div>
              </div>

              {mode === "signup" && (
                <div className="field">
                  <label htmlFor="address">Delivery address</label>
                  <input
                    id="address"
                    value={address}
                    onChange={(e) => setAddress(e.target.value)}
                    placeholder="Flat 3, 42 Linking Road"
                  />
                </div>
              )}

              <div className="field">
                <label>Allergens</label>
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

              <div className="field">
                <label htmlFor="budget">Usual budget (₹)</label>
                <input
                  id="budget"
                  inputMode="numeric"
                  value={budget}
                  onChange={(e) => setBudget(e.target.value.replace(/\D/g, ""))}
                />
              </div>

              <p className="note">
                Diet and allergens are enforced on the server, not by the
                prompt. Genie cannot add a dish that breaks them.
              </p>
            </>
          )}

          {error && <div className="err-text">{error}</div>}

          <button className="primary" type="submit" disabled={busy} style={{ minHeight: 42 }}>
            {busy
              ? "…"
              : mode === "login"
                ? "Log in"
                : mode === "signup"
                  ? "Create account"
                  : "Start demo session"}
          </button>
        </form>
      </div>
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
