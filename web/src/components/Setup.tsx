import { useState } from "react";
import { createDemoUser, type Diet, type Profile } from "../api";

const CITIES = ["Bengaluru", "Mumbai", "Delhi", "Hyderabad", "Chennai", "Pune"];
const ALLERGENS = ["dairy", "gluten", "soy", "peanut", "tree_nut", "egg", "shellfish"];
const DIETS: { value: Diet; label: string }[] = [
  { value: "veg", label: "Vegetarian" },
  { value: "jain", label: "Jain" },
  { value: "eggetarian", label: "Eggetarian" },
  { value: "nonveg", label: "Non-vegetarian" },
];

/**
 * Creates a profile and gets a bearer token.
 *
 * It calls the same POST /api/eval/token endpoint the graders use - there is
 * no separate path for the web app, which is the point: Genie is just another
 * MCP client.
 */
export function Setup({
  onReady,
}: {
  onReady: (token: string, profile: Profile) => void;
}) {
  const [diet, setDiet] = useState<Diet>("veg");
  const [city, setCity] = useState("Bengaluru");
  const [allergens, setAllergens] = useState<string[]>(["peanut"]);
  const [budget, setBudget] = useState("500");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function start() {
    setBusy(true);
    setError("");
    try {
      const result = await createDemoUser({
        diet,
        allergens,
        city,
        budget: budget ? Number(budget) : null,
      });
      onReady(result.token, result.profile);
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : String(exc));
      setBusy(false);
    }
  }

  return (
    <div className="setup">
      <div className="card">
        <h3>
          <span>Start a Twiggy session</span>
        </h3>
        <div className="inner">
          <p className="dim" style={{ margin: 0, fontSize: 13.5 }}>
            Your diet and allergens are enforced by the server, not by the
            prompt. Genie physically cannot add a dish that breaks them.
          </p>

          <div className="field">
            <label>Diet</label>
            <select value={diet} onChange={(e) => setDiet(e.target.value as Diet)}>
              {DIETS.map((d) => (
                <option key={d.value} value={d.value}>
                  {d.label}
                </option>
              ))}
            </select>
          </div>

          <div className="field">
            <label>City</label>
            <select value={city} onChange={(e) => setCity(e.target.value)}>
              {CITIES.map((c) => (
                <option key={c} value={c}>
                  {c}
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
            <label>Usual budget (Rs)</label>
            <input
              value={budget}
              onChange={(e) => setBudget(e.target.value.replace(/\D/g, ""))}
              inputMode="numeric"
            />
          </div>

          {error && <div className="err-text">{error}</div>}

          <button className="primary" onClick={start} disabled={busy}>
            {busy ? "Starting…" : "Start ordering"}
          </button>
        </div>
      </div>
    </div>
  );
}
