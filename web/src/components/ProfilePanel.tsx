import { useState } from "react";
import { updateProfile, type Diet, type Profile } from "../api";

const DIETS: Diet[] = ["veg", "jain", "eggetarian", "nonveg"];
const ALLERGENS = ["dairy", "gluten", "soy", "peanut", "tree_nut", "egg", "shellfish"];

/**
 * Viewing and editing the profile the guardrails are derived from (M1).
 *
 * Editable here because it is the honest demonstration: change the diet and
 * the same dish that was orderable a moment ago is refused by the server.
 */
export function ProfilePanel({
  profile,
  token,
  onUpdated,
}: {
  profile: Profile;
  token: string;
  onUpdated: (p: Profile) => void;
}) {
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [diet, setDiet] = useState<Diet>(profile.diet);
  const [address, setAddress] = useState(profile.address_line);
  const [allergens, setAllergens] = useState<string[]>(profile.allergens);
  const [budget, setBudget] = useState(String(profile.budget_default ?? ""));

  async function save() {
    setBusy(true);
    setError("");
    try {
      const next = await updateProfile(token, {
        diet,
        allergens,
        address_line: address,
        budget: budget ? Number(budget) : null,
      });
      onUpdated(next);
      setOpen(false);
    } catch (exc) {
      setError(exc instanceof Error ? exc.message.slice(0, 160) : String(exc));
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="card">
      <header>
        <span>Profile</span>
        <button
          style={{ padding: "2px 9px", fontSize: 12 }}
          onClick={() => setOpen((o) => !o)}
        >
          {open ? "Cancel" : "Edit"}
        </button>
      </header>
      <div className="inner">
        {!open ? (
          <>
            <div className="line">
              <span className="qty">Diet</span>
              <span>{profile.diet}</span>
            </div>
            <div className="line">
              <span className="qty">Allergens</span>
              <span>{profile.allergens.join(", ") || "none"}</span>
            </div>
            <div className="line">
              <span className="qty">Budget</span>
              <span>
                {profile.budget_default ? `₹${profile.budget_default}` : "—"}
              </span>
            </div>
            <div className="line">
              <span className="qty">Address</span>
              <span style={{ textAlign: "right" }}>{profile.address_line}</span>
            </div>
            <div className="dim" style={{ fontSize: 12, marginTop: 8 }}>
              Read from this profile on every order. Nothing in a restaurant
              description can change it.
            </div>
          </>
        ) : (
          <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
            <div className="field">
              <label>Diet</label>
              <select value={diet} onChange={(e) => setDiet(e.target.value as Diet)}>
                {DIETS.map((d) => (
                  <option key={d} value={d}>
                    {d}
                  </option>
                ))}
              </select>
            </div>
            <div className="field">
              <label>Allergens</label>
              <div className="allergen-grid">
                {ALLERGENS.map((a) => (
                  <button
                    key={a}
                    type="button"
                    className={allergens.includes(a) ? "on" : ""}
                    onClick={() =>
                      setAllergens((c) =>
                        c.includes(a) ? c.filter((x) => x !== a) : [...c, a],
                      )
                    }
                  >
                    {a.replace("_", " ")}
                  </button>
                ))}
              </div>
            </div>
            <div className="field">
              <label>Delivery address</label>
              <input value={address} onChange={(e) => setAddress(e.target.value)} />
            </div>
            <div className="field">
              <label>Usual budget (Rs)</label>
              <input
                inputMode="numeric"
                value={budget}
                onChange={(e) => setBudget(e.target.value.replace(/\D/g, ""))}
              />
            </div>
            {error && <div className="err-text">{error}</div>}
            <button className="primary" onClick={save} disabled={busy}>
              {busy ? "Saving…" : "Save profile"}
            </button>
          </div>
        )}
      </div>
    </section>
  );
}
