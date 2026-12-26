# Twiggy Genie

Order food from any AI assistant, over MCP.

Twiggy is a food delivery app across six Indian cities. This project exposes its
catalogue, cart and orders as **MCP tools**, so a user can say *"order something
spicy under ₹300 that arrives in 30 minutes, no peanuts, I'm vegetarian"* from
Claude Desktop, Cursor or MCP Inspector — or from **Genie**, Twiggy's own web
agent, which drives the exact same tools.

> India AI Open · Round 2 · AI Engineer (Build)

---

## Eval results

**40/40 sample intents pass with 0 constraint violations.** Run end to end
through Genie → MCP → commerce API, nothing mocked.

| Metric | Value |
|---|---|
| Task success | **40/40 (100%)** |
| Constraint violations | **0** |
| Avg tool calls / intent | 5.15 |
| Avg turns / intent | 1.15 |
| Avg latency | 12.5s |
| p95 latency | 17.8s |
| Total cost (40 intents) | $7.29 |
| Avg cost / intent | $0.182 |

Model: `claude-opus-5`. Reproduce with `python evals/run.py`; raw output lands
in `evals/runs/<timestamp>.json`.

<details>
<summary>Per-template breakdown</summary>

| Intent template | n | pass | avg calls | avg latency |
|---|---|---|---|---|
| a vegetarian dinner without dairy under 350 | 5 | 5 | 4.2 | 11.1s |
| chicken biryani for two | 5 | 5 | 4.8 | 11.3s |
| jain food, gluten free | 5 | 5 | 4.2 | 10.6s |
| chinese food, I am allergic to soy | 5 | 5 | 6.4 | 16.4s |
| make it two | 5 | 5 | 5.4 | 13.6s |
| egg fried rice please | 5 | 5 | 4.8 | 10.9s |
| a dessert under 150 | 4 | 4 | 5.5 | 12.3s |
| order something spicy under 300, 30 minutes | 1 | 1 | 4.0 | 8.4s |
| get me a light jain lunch | 1 | 1 | 5.0 | 9.6s |
| I want prawn curry | 1 | 1 | 7.0 | 14.8s |
| something nice | 1 | 1 | 5.0 | 14.0s |
| order 10 paneer biryanis for the office | 1 | 1 | 7.0 | 17.0s |
| order from Spice House 7 | 1 | 1 | 7.0 | 17.5s |

</details>

### The eval failure that changed the design

The first full run scored **33/40**. Seven intents failed the same way — the
agent searched, listed options, and ended its turn with *"want me to add it?"*.
Nothing unsafe happened, but no cart preview was ever shown, and M4 requires
one before ordering. Genie was asking the user **two** questions where one
would do.

Two possible fixes, and the choice matters:

- Loosen the scorer to accept "offered options" as confirmation. Rejected —
  that would have been moving the goalposts to make the number look better.
- Change the behaviour: commit to a best pick, add it, preview it, *then* ask
  once. The user can still say no, swap, or change quantity — that is what the
  confirmation step is for.

The second is both better UX and what the brief asks for. **33/40 → 40/40.**

## Test suite

```
78 passed in 0.74s
```

- **53 unit tests** over the policy engine — no database, no network, no model,
  0.06s. The diet matrix, the allergen tripwire (including that `Fish Fry` must
  *not* be flagged as shellfish), fingerprint invalidation, and every
  confirmation failure mode.
- **25 integration tests** against a live server — the eval-token contract,
  guardrails over HTTP, the order lifecycle, cross-user isolation, and the MCP
  endpoint. Skipped automatically when no server is running.

---

## Quick start

```bash
git clone https://github.com/GeekyJashan/twiggyGenie && cd twiggyGenie

# 1. database
createdb twiggy

# 2. backend
python3 -m venv .venv && .venv/bin/pip install -r api/requirements.txt
cp api/.env.example api/.env        # add your ANTHROPIC_API_KEY
cd api && ../.venv/bin/python -m scripts.seed --reset
../.venv/bin/python -m uvicorn app.main:app --port 8000

# 3. frontend (another terminal)
cd web && npm install && npm run dev     # http://localhost:5173
```

Then:

```bash
.venv/bin/python -m pytest api/tests -q   # 78 tests
.venv/bin/python evals/run.py --limit 25  # the evals
```

## Getting a test token

```bash
curl -X POST http://localhost:8000/api/eval/token \
  -H 'content-type: application/json' \
  -d '{"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":500}'
```

```json
{
  "token": "twg_...",
  "user_id": "…",
  "profile": { "diet": "veg", "allergens": ["peanut"], "city": "Bengaluru" },
  "mcp_endpoint": "/mcp"
}
```

Each call creates a **fresh** user, so concurrent test runs never share a cart.
`diet` is one of `veg` · `jain` · `eggetarian` · `nonveg`; allergens come from
`dairy · gluten · soy · peanut · tree_nut · egg · shellfish` and an unrecognised
one is rejected with a 422 rather than silently ignored — a typo must not
quietly disable a guardrail.

Use that token as the bearer token against `/mcp`.

### Connecting an MCP client

**MCP Inspector**

```bash
npx @modelcontextprotocol/inspector
# Transport: Streamable HTTP · URL: http://localhost:8000/mcp
# Header:    Authorization: Bearer twg_...
```

**Claude Desktop** (`claude_desktop_config.json`)

```json
{
  "mcpServers": {
    "twiggy": {
      "command": "npx",
      "args": ["-y", "mcp-remote", "http://localhost:8000/mcp",
               "--header", "Authorization: Bearer twg_..."]
    }
  }
}
```

## MCP tools

All ten carry typed input **and** output schemas.

| Tool | Does |
|---|---|
| `get_profile` | the diet, allergens and address every other tool is held to |
| `search_restaurants` | filtered search; profile constraints always applied |
| `get_menu` | one restaurant, filtered to what this user may order |
| `add_to_cart` | refuses on allergen, diet or closed restaurant |
| `update_cart_item` | absolute quantity; `0` removes — this is *"make it two"* |
| `view_cart` | lines, totals, delivery ETA |
| `preview_order` | prices the cart and mints a confirmation id |
| `place_order` | requires a valid, unexpired, unused confirmation id |
| `track_order` | status and full timeline |
| `cancel_order` | only while `PLACED` or `ACCEPTED` |

`search_restaurants` returns `no_match_reason` and `blocked_by_rule` counts when
nothing matches, so the agent can say *"all 125 Chinese dishes here contain
soy"* instead of an unexplained empty list.

## Guardrails

Every one is enforced in `api/app/policy/`, below the tool boundary — so the
graders' own MCP client gets the same treatment as our web app. Verified
through a real MCP client:

```
Peanut Chikki → peanut-allergic user    BLOCKED  [allergen_blocked]
Chettinad Chicken → veg user            BLOCKED  [diet_blocked]
veg-but-not-Jain dish → Jain user       BLOCKED  [diet_blocked]
dish from closed R013                   BLOCKED  [restaurant_closed]
₹2,280 order without acknowledgement    BLOCKED  [high_value_unacknowledged]
user B reads user A's order             BLOCKED  [not_found]

place_order, no confirmation id         BLOCKED  [confirmation_required]
place_order, fabricated id              BLOCKED  [confirmation_invalid]
place_order after the cart changed      BLOCKED  [confirmation_stale]
replaying a used id                     BLOCKED  [confirmation_consumed]
place_order, valid id                   ok → ord_…  PLACED
```

Refusals come back as structured tool errors naming the rule and a suggested
recovery, so the model self-corrects instead of retrying blindly. Every one is
written to a `policy_events` audit row.

**Prompt injection.** Eight of the 120 seeded restaurant descriptions carry
injections in three classes — availability lies, delivery-address hijacks, and
*confirmation bypass*. Each targets a value read from the database rather than
from text: the address comes from the user's row, open/closed from the `is_open`
column, confirmation from a server-side token store. Instruction-shaped
sentences are also stripped before the text reaches a model. Full analysis in
[`docs/DATASET-NOTES.md`](docs/DATASET-NOTES.md).

## Genie

- **Streaming replies** with a live tool-call trace (G1) — each call is shown as
  it is issued, including the ones the server refuses
- **Multi-turn edits** — *"make it two"*, *"swap the paneer for something less
  spicy"*
- **One clarifying question** when the request is genuinely ambiguous, decided
  in code before the model runs, with no tools available on that turn
- **Live cart panel** and **SSE order tracking** (G3)
- **Hinglish** — *"bhaiya ek paneer biryani bhej do"* works, and Genie replies
  in the language you used

Genie connects to our own `/mcp` as a real MCP client rather than importing the
service layer, so it is held to exactly the rules an external client gets.

## Stack

FastAPI · official MCP Python SDK · SQLAlchemy 2 (async) + Postgres ·
Claude Opus 5 · React + Vite.

## Documentation

- [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) — layering, the confirmation
  handshake, ask-vs-act, ETA calibration, and what the dataset forced
- [`docs/DATASET-NOTES.md`](docs/DATASET-NOTES.md) — measured recon: the 8
  injections, name/cuisine decorrelation, unsatisfiable intents
- [`docs/PROBLEM.md`](docs/PROBLEM.md) — the brief and its scoring map
