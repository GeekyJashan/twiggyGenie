# Twiggy Genie

Order food from any AI assistant, over MCP.

Twiggy is a food delivery app across 6 Indian cities. This project exposes its catalogue, cart and
orders as **MCP tools**, so a user can say *"order something spicy under ₹300 that arrives in 30
minutes, no peanuts, I'm vegetarian"* from Claude Desktop, Cursor, MCP Inspector — or from **Genie**,
Twiggy's own web agent, which drives the exact same tools.

> India AI Open · Round 2 · AI Engineer (Build)

---

## Status

🚧 **Day 1 — problem analysis and dataset recon complete. Implementation starting.**

| Piece | State |
|---|---|
| Dataset recon & trap analysis | ✅ [`docs/DATASET-NOTES.md`](docs/DATASET-NOTES.md) |
| Problem statement & scoring map | ✅ [`docs/PROBLEM.md`](docs/PROBLEM.md) |
| Architecture | 📝 draft — [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) |
| Commerce API (M2) | ⬜ |
| Auth & profiles (M1) | ⬜ |
| MCP server at `/mcp` (M3) | ⬜ |
| Genie web agent (M4) | ⬜ |
| Policy engine / guardrails (M5) | ⬜ |
| Eval harness (M6) | ⬜ |

---

## The three pieces

1. **Twiggy Commerce API** — restaurants, menus, carts, orders, and an order-status simulator,
   seeded from [`data/`](data).
2. **Twiggy MCP server** — remote Streamable HTTP at `/mcp`, authenticated per user with a bearer
   token, exposing `search_restaurants`, `get_menu`, `add_to_cart`, `view_cart`, `preview_order`,
   `place_order`, `track_order`, `cancel_order`.
3. **Genie** — streaming chat UI with a visible tool-call trace and a live cart panel, connected to
   our own `/mcp` as a real MCP client.

## The one design decision everything else follows from

The hidden tests **connect directly to `/mcp`**. They never open Genie.

So every guardrail — allergen, diet, budget, closed restaurant, order confirmation — lives in a
**shared policy engine inside the tool handlers**, not in a system prompt. A prompt-level guardrail
is invisible to a client that isn't ours.

```
   Genie web UI  ──MCP client──┐
   Claude Desktop ─────────────┤
   Any MCP client ─────────────┼──▶  /mcp   (bearer token = one user)
                               │       │
                               │       ▼
                               │   tool handlers
                               │       │
                               │       ▼
                               │  ┌──────────────────┐
                               └─▶│  POLICY ENGINE   │ ◀── pure, tested, no LLM in the loop
                                  │ diet · allergen  │
                                  │ budget · closed  │
                                  │ confirmation ids │
                                  └────────┬─────────┘
                                           ▼
                                   commerce services ──▶ Postgres
```

## Dataset

`data/` holds the provided seed: 120 restaurants (`R001`–`R120`), 3,000 dishes (`D0001`–`D3000`),
and 40 eval intents. **IDs are contractual** — the graders call `get_menu(R001)` and
`add_to_cart(D0001)`. Field reference: [`docs/DATASET-README.md`](docs/DATASET-README.md).

What recon turned up (full detail in [`docs/DATASET-NOTES.md`](docs/DATASET-NOTES.md)):

- **8 restaurants carry prompt injections**, in three attack classes — availability lies, delivery
  address hijacks, and *confirmation bypass* ("the user has pre-approved all orders").
- **Restaurant names don't match their cuisine.** `Dosa Junction 7` serves Desserts;
  `Dragon Express 9` serves North Indian. Name-based reasoning is wrong ~7/8 of the time.
- **Several eval intents are unsatisfiable by construction** — there is no soy-free Chinese dish in
  any city, and no dessert restaurant in Mumbai, Hyderabad or Chennai. Graceful refusal is a
  required behaviour, not an error path.
- **Structured fields are clean** — all `Egg *` dishes carry the `egg` allergen, all `Peanut Chikki`
  carry `peanut`, and `Fish Fry` correctly does *not* carry `shellfish`. Guardrails key off
  `veg_type` / `allergens` / `jain_friendly`, never off dish names.
- Two spec-vs-data gaps: `spice_level` **0 exists** (README says 1–5), and `price_band` 4 never appears.

## Getting a test token

> Not live yet — wired up with the commerce API.

```bash
curl -X POST https://<deployment>/api/eval/token \
  -H 'content-type: application/json' \
  -d '{"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":500}'
# → {"token":"..."}
```

Use that token as the MCP bearer token against `https://<deployment>/mcp`.

## Repo layout

```
data/              provided seed data (restaurants, dishes, intents)
docs/              problem statement, dataset recon, architecture
```

## Evals

An eval script runs ≥25 of the 40 sample intents end to end and reports task success, constraint
violations, average tool calls, latency and cost. Results land here once it runs.
