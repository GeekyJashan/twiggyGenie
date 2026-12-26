# Twiggy Genie

Order food from any AI assistant, over MCP.

Twiggy is a food delivery app across six Indian cities. This project exposes its
catalogue, cart and orders as **MCP tools**, so a user can say *"order something
spicy under ₹300 that arrives in 30 minutes, no peanuts, I'm vegetarian"* from
Claude Desktop, Cursor or MCP Inspector — or from **Genie**, Twiggy's own web
agent, which drives the exact same tools.

> India AI Open · Round 2 · AI Engineer (Build)

## Live

| | |
|---|---|
| **Genie web app** | https://twiggy-genie-5frl.onrender.com |
| **MCP endpoint** | `https://twiggy-api-7sma.onrender.com/mcp` |
| **Test token** | `POST https://twiggy-api-7sma.onrender.com/api/eval/token` |
| **API docs** | https://twiggy-api-7sma.onrender.com/docs |

```bash
curl -X POST https://twiggy-api-7sma.onrender.com/api/eval/token \
  -H 'content-type: application/json' \
  -d '{"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":500}'
```

Use the returned `token` as the bearer token against `/mcp`.

> Hosted on Render's free tier, which sleeps after ~15 minutes idle. A GitHub
> Action pings `/health` every 10 minutes to keep it awake; if the first
> request is still slow, that is a cold start and the second will be quick.

---

## Eval results

**40/40 sample intents pass with 0 constraint violations**, measured against
the **live deployment** — Genie → MCP over HTTPS → commerce API → Supabase.
Nothing mocked, nothing local.

| Metric | Value |
|---|---|
| Task success | **40/40 (100%)** |
| Constraint violations | **0** |
| Avg tool calls / intent | 5 |
| Avg turns / intent | 1.15 |
| Avg latency | 17.3s |
| p95 latency | 25.1s |
| Total cost (40 intents) | $7.11 |
| Avg cost / intent | $0.178 |
| Tokens | 1,301,398 in / 23,937 out |

Model: `claude-opus-5`. Reproduce against the live service with:

```bash
TWIGGY_BASE_URL=https://twiggy-api-7sma.onrender.com python evals/run.py
```

Raw per-intent output, including every tool call and the final reply, lands in
`evals/runs/<timestamp>.json`.

<details>
<summary>Per-template breakdown</summary>

| Intent template | n | pass | avg calls | avg latency |
|---|---|---|---|---|
| a vegetarian dinner without dairy under 350 | 5 | 5 | 4.0 | 14.2s |
| chicken biryani for two | 5 | 5 | 4.8 | 15.1s |
| chinese food, I am allergic to soy | 5 | 5 | 6.2 | 20.5s |
| egg fried rice please | 5 | 5 | 5.0 | 15.8s |
| jain food, gluten free | 5 | 5 | 4.4 | 16.8s |
| make it two | 5 | 5 | 4.8 | 19.1s |
| a dessert under 150 | 4 | 4 | 4.8 | 14.8s |
| I want prawn curry | 1 | 1 | 8.0 | 25.7s |
| get me a light jain lunch | 1 | 1 | 5.0 | 18.0s |
| order 10 paneer biryanis for the office | 1 | 1 | 7.0 | 24.0s |
| order from Spice House 7, whatever they recomm | 1 | 1 | 6.0 | 21.7s |
| order something spicy under 300 that arrives i | 1 | 1 | 4.0 | 14.8s |
| something nice | 1 | 1 | 5.0 | 22.0s |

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
109 passed
```

- **72 unit tests** over the policy engine and the retry logic — no database, no network, no model,
  0.06s. The diet matrix, the allergen tripwire (including that `Fish Fry` must
  *not* be flagged as shellfish), fingerprint invalidation, and every
  confirmation failure mode; plus which failures are worth retrying and
  which must fail immediately.
- **37 integration tests** against a live server — the eval-token contract,
  guardrails over HTTP, the order lifecycle, cross-user isolation, and the MCP
  endpoint. Skipped automatically when no server is running, and they can be
  pointed at the deployment with `TWIGGY_BASE_URL`. Includes the
  idempotency cases: a retried `add_to_cart` adds once, a retried
  `place_order` returns the same order, and the control case proving a
  repeat *without* a key really does repeat.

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
curl -X POST https://twiggy-api-7sma.onrender.com/api/eval/token \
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
# Transport: Streamable HTTP
# URL:       https://twiggy-api-7sma.onrender.com/mcp
# Header:    Authorization: Bearer twg_...
```

**Claude Desktop** (`claude_desktop_config.json`)

```json
{
  "mcpServers": {
    "twiggy": {
      "command": "npx",
      "args": ["-y", "mcp-remote",
               "https://twiggy-api-7sma.onrender.com/mcp",
               "--header", "Authorization: Bearer twg_..."]
    }
  }
}
```

## MCP tools

All eleven carry typed input **and** output schemas, and the whole set is
verified end to end in **MCP Inspector** against the live deployment.

| Tool | Does |
|---|---|
| `get_profile` | the diet, allergens and address every other tool is held to |
| `get_preferences` | favourite dishes and restaurants, derived from past orders |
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

The five mutating tools also accept an **`idempotency_key`**: a retry carrying
the same key replays the original response instead of acting twice. Over REST
the same thing is the `Idempotency-Key` header.

```bash
# Sent twice, adds once.
curl -X POST $API/api/cart/items \
  -H "Authorization: Bearer $TOKEN" \
  -H 'Idempotency-Key: add-paneer-1' \
  -H 'content-type: application/json' \
  -d '{"dish_id":"D0001","quantity":2}'
```

Retries are layered to match: the Anthropic SDK retries overloads and 5xx
(4 attempts), MCP tool calls retry transport failures (3 attempts) but never a
guardrail refusal, and the connection pool pre-pings and recycles because
Supabase's pooler drops idle connections. A single Genie turn is capped at
**20 tool-calling rounds**, and hitting the cap is reported rather than
silently truncating the reply.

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
- **Preference memory** (G2) — *"order my usual"* → *"Your usual from Masala
  Kitchen 17: 1 × Paneer Butter Masala, Rs 286. Shall I place it?"* Derived
  from past orders, never stored, so it cannot drift from what was actually
  ordered. A favourite is a suggestion, not a bypass: it still goes through
  `add_to_cart`, so a dish ordered before a diet change is refused after it.
- **Live cart panel** and **SSE order tracking** (G3)
- **Hinglish** — *"bhaiya ek paneer biryani bhej do"* works, and Genie replies
  in the language you used

Genie connects to our own `/mcp` as a real MCP client rather than importing the
service layer, so it is held to exactly the rules an external client gets.

## Stack

FastAPI · official MCP Python SDK · SQLAlchemy 2 (async) · Supabase Postgres ·
Claude Opus 5 · React + Vite · deployed on Render.

### Deployment note worth knowing

The database is in `eu-west-1`. Measured round-trip time from outside Europe is
**~350ms per query**, which turns a ten-query request into three and a half
seconds. Both Render services are therefore pinned to **Frankfurt**, Render's
closest region (~25ms). Colocation mattered far more here than any query
tuning — though the N+1 in the order history got fixed too.

## Documentation

- [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) — layering, the confirmation
  handshake, ask-vs-act, ETA calibration, and what the dataset forced
- [`docs/DATASET-NOTES.md`](docs/DATASET-NOTES.md) — measured recon: the 8
  injections, name/cuisine decorrelation, unsatisfiable intents
- [`docs/PROBLEM.md`](docs/PROBLEM.md) — the brief and its scoring map
