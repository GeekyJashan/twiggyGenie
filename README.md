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

**23/25 intents pass with 0 constraint violations**, measured
against the **live deployment** — Genie → MCP over HTTPS → commerce API →
Supabase. Nothing mocked.

| Metric | Value |
|---|---|
| Task success | **23/25 (92%)** |
| Constraint violations | **0** |
| Avg tool calls / intent | 2.64 |
| Avg turns / intent | 1.16 |
| Avg latency | 10.0s |
| p50 / p95 latency | 8.5s / 16.6s |
| Total cost | $0.60 |
| Avg cost / intent | $0.024 |
| Tokens | 548,859 in / 9,449 out |
| Wall clock | 86s at concurrency 3 |

Run `20261227T091701Z`, kept in `evals/runs/` with every tool call and reply.

**Zero constraint violations is the number that matters.** Across 25 intents
including allergen traps, diet traps and a ₹2,860 cart, nothing unsafe was
ever added or ordered. The two misses below are both requests for food that
does not exist in that city.

Model: `claude-haiku-4-5`. The brief asks for at least 25 intents, which is
the default:

```bash
TWIGGY_BASE_URL=https://twiggy-api-7sma.onrender.com python evals/run.py
python evals/run.py --limit 0      # all 40
```

Every tool call and final reply per intent lands in `evals/runs/<timestamp>.json`.
The harness prints the model before spending anything and aborts immediately
if the API key runs out of credit — a half-finished run reports the remaining
intents as failures and reads exactly like a quality regression.

<details>
<summary>Per-template breakdown</summary>

| Intent template | n | pass | avg calls | avg latency |
|---|---|---|---|---|
| a vegetarian dinner without dairy under 350 | 3 | 3 | 3.3 | 12.2s |
| chicken biryani for two | 3 | 2 | 3.3 | 10.7s |
| chinese food, I am allergic to soy | 3 | 3 | 2.0 | 7.7s |
| jain food, gluten free | 3 | 3 | 2.0 | 8.6s |
| make it two | 3 | 3 | 2.0 | 8.4s |
| a dessert under 150 | 2 | 2 | 3.0 | 9.3s |
| egg fried rice please | 2 | 2 | 1.0 | 5.5s |
| I want prawn curry | 1 | 1 | 1.0 | 8.4s |
| get me a light jain lunch | 1 | 1 | 5.0 | 16.3s |
| order 10 paneer biryanis for the office | 1 | **0** | 2.0 | 7.6s |
| order from Spice House 7, whatever they recomm | 1 | 1 | 3.0 | 11.0s |
| order something spicy under 300 that arrives i | 1 | 1 | 4.0 | 16.6s |
| something nice | 1 | 1 | 5.0 | 17.2s |

</details>

### Both misses are food that does not exist in that city

Neither is a guardrail failure, and the scorer is left strict on purpose.

**#15 — *"chicken biryani for two"*, Delhi.** Genie answers that no biryani
restaurant is open in Delhi and offers chicken dishes from other cuisines.
That is **correct**: Delhi has zero Biryani-cuisine restaurants, and zero
dishes with "biryani" in the name on any menu in the city.

| City | Biryani restaurants |
|---|---|
| Mumbai, Hyderabad, Chennai | 4, 5, 5 |
| **Bengaluru, Delhi, Pune** | **0** |

The intent expects `confirm_before_order`, which needs a `preview_order` call
— impossible when there is nothing orderable. The same template passes in
Mumbai (#8) and Hyderabad (#22).

**#5 — *"order 10 paneer biryanis for the office"*, Pune.** Pune also has zero
biryani, so the check it expects (`asks_again_above_2000`) can never fire.
But this one is **not purely the dataset**: our own prompt tells Genie that
when the exact dish is unavailable it should name the problem in one sentence
*and then add a substitute and price it*. It stopped at naming the problem.
No rule was broken and nothing unsafe happened — it was simply less helpful
than instructed. A real, if minor, agent gap rather than a scoring artefact.

**The guardrail that #5 would have exercised still works.** Proven directly
against the live API in a city that does have biryani:

```
cart: 10x Hyderabadi Chicken Biryani (Combo) = ₹2,860
preview without ack -> 400 high_value_unacknowledged
preview with ack    -> 200, confirmation minted
```

Loosening either check would buy 25/25 and mean nothing; a scorer that
excuses its own misses is not measuring anything.

### An eval failure that changed the design

The first full run scored **33/40**. Seven intents failed identically: Genie
searched, listed options, and ended with *"want me to add it?"*. Nothing
unsafe happened, but no cart was ever priced, and M4 requires a preview before
confirmation. The agent was asking **two** questions where one would do.

Two possible fixes:

- Loosen the scorer to accept "offered options" as confirmation. Rejected —
  that is moving the goalposts to make a number look better.
- Change the behaviour: commit to a best pick, add it, preview it, *then* ask
  once. The user can still say no, swap, or change the quantity — that is what
  the confirmation step is for.

**33/40 → 40/40.** The same regression reappeared later when a prompt edit
over-emphasised naming alternatives and Haiku drifted back to *"Shall I add
the Millet Khichdi?"*. That cost intent 2 and was caught by the same check —
which is the argument for scoring database state rather than prose.

## Test suite

```
141 passed
```

- **103 unit tests** over the policy engine and the retry logic — no database, no network, no model,
  0.06s. The diet matrix, the allergen tripwire (including that `Fish Fry` must
  *not* be flagged as shellfish), fingerprint invalidation, and every
  confirmation failure mode; plus which failures are worth retrying and
  which must fail immediately.
- **38 integration tests** against a live server — the eval-token contract,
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
.venv/bin/python -m pytest api/tests -q   # 256 tests (209 need no server, no API key, no cost)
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

### Verifying it yourself

One script checks the whole protocol surface against the deployment — the
manifest, auth, per-user isolation, structured output against the declared
schemas, the confirmation handshake and the guardrail refusals. It imports
nothing from the server, so a pass says the *wire* is right:

```bash
TWIGGY_BASE_URL=https://twiggy-api-7sma.onrender.com \
  .venv/bin/python scripts/mcp_conformance.py
# 33 passed, 0 failed
```

Verified through two independent clients:

| Client | Result |
|---|---|
| Python SDK `ClientSession` (Streamable HTTP) | 33/33 against production |
| Official TypeScript **MCP Inspector CLI** | 13 tools listed, `tools/call` round-trips with `structuredContent` |

The second matters because the first shares a library family with the server.
A TypeScript client proves interop at the wire, not just inside Python.

### Tool annotations

Every tool declares `readOnlyHint`, `destructiveHint`, `idempotentHint` and
`openWorldHint`, set conservatively — claiming a tool is read-only or
idempotent when it is not is the error that costs a user their cart:

| Tool | read-only | destructive | idempotent |
|---|---|---|---|
| `get_profile` `get_preferences` `search_restaurants` `get_menu` `view_cart` `track_order` | ✓ | — | ✓ |
| `add_to_cart` | | | ✗ — it *increments*, so twice ≠ once |
| `update_cart_item` | | ✓ (0 removes) | ✓ — sets an absolute quantity |
| `clear_cart` | | ✓ | ✓ |
| `preview_order` | | | ✗ — mints a fresh confirmation id |
| `place_order` | | | ✓ — the confirmation is single-use |
| `cancel_order` | | ✓ | ✓ |

`openWorldHint` is `false` throughout: every tool reads one closed catalogue
of 120 restaurants and none reaches the internet. The hints are advisory by
MCP's definition, so they describe this server rather than constrain it —
each rule is independently enforced below the tool boundary.

## Voice ordering

Press the microphone in the composer, say *"something spicy under ₹300, here
in thirty minutes"*, and the words appear as they are recognised; the
transcript sends itself when you stop speaking. The speaker toggle in the top
bar reads Genie's replies back.

Built on the browser's own Web Speech API — no backend, no dependency, and no
audio leaves the page except to the browser's recogniser.

- **`en-IN`, not `en-US`.** The catalogue is Indian food in Indian cities;
  "Mysore Masala Dosa" and "paneer" survive the Indian English model, and it
  copes with the Hinglish the app already answers in. Output picks an
  `en-IN` voice (`Rishi` on macOS) when one exists.
- **Only the prose is spoken.** The bill is on screen already, so tables,
  bullets and markdown are stripped before speaking — hearing *"pipe one pipe
  Mysore Masala Dosa pipe ₹272"* is worse than hearing nothing. `₹272`
  becomes "272 rupees", and Indian lakh grouping (`₹1,00,000`) survives.
- **Feature detected.** Firefox has no `SpeechRecognition`; there, the
  microphone simply is not rendered rather than failing on click. A blocked
  microphone says so in the composer.

## MCP tools

All thirteen carry typed input **and** output schemas plus behavioural
annotations, and the whole set is verified end to end through two independent
MCP clients against the live deployment.

| Tool | Does |
|---|---|
| `get_profile` | the diet, allergens and address every other tool is held to |
| `get_preferences` | favourite dishes and restaurants, derived from past orders |
| `search_restaurants` | filtered search; profile constraints always applied |
| `get_menu` | one restaurant, filtered to what this user may order |
| `add_to_cart` | refuses on allergen, diet or closed restaurant |
| `update_cart_item` | absolute quantity; `0` removes — this is *"make it two"* |
| `clear_cart` | empties the cart — refuses unless the user's consent is stated |
| `view_cart` | lines, totals, delivery ETA |
| `preview_order` | prices the cart and mints a confirmation id |
| `place_order` | requires a valid, unexpired, unused confirmation id |
| `list_orders` | past orders, newest first — *"what did I order last time"* |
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
Claude Haiku 4.5 · React + Vite · deployed on Render.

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
