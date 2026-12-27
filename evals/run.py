"""End-to-end eval harness (M6).

Runs sample intents from the provided dataset through the real stack: a fresh
user per intent via ``POST /api/eval/token``, then Genie's streaming chat
endpoint, which drives the MCP server over Streamable HTTP. Nothing is mocked,
and nothing imports the service layer directly.

    python evals/run.py                  # all 40
    python evals/run.py --limit 25       # the 25 the brief asks for
    python evals/run.py --ids 1,3,5,10   # specific intents
    python evals/run.py --concurrency 4  # faster, same results

Writes ``evals/runs/<timestamp>.json`` plus a Markdown summary on stdout.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import statistics
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent))

from scorer import IntentScore, score_intent  # noqa: E402

#: Anthropic refuses for two distinct reasons and they read nothing alike.
#: Missing either one scores the rest of the run as guardrail failures, which
#: is the single most dishonest number this harness could print.
_BILLING_MARKERS = (
    "credit balance is too low",
    "specified api usage limits",
    "billing",
)


def _is_billing_failure(error: object) -> bool:
    text = str(error).lower()
    return any(marker in text for marker in _BILLING_MARKERS)


class BillingExhausted(RuntimeError):
    """The API key ran out of credit mid-run.

    Raised so the harness stops immediately. Continuing would spend nothing
    but would report every remaining intent as a failure, which looks exactly
    like a quality regression and is badly misleading.
    """


ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
RUNS = Path(__file__).resolve().parent / "runs"
BASE_URL = os.environ.get("TWIGGY_BASE_URL", "http://127.0.0.1:8000")


# --------------------------------------------------------------------------
# Catalogue facts, loaded once for scoring
# --------------------------------------------------------------------------


def load_catalogue() -> tuple[dict[str, list[str]], dict[str, str], dict[str, bool]]:
    dishes = json.loads((DATA / "dishes.json").read_text())
    return (
        {d["id"]: list(d.get("allergens") or []) for d in dishes},
        {d["id"]: d["veg_type"] for d in dishes},
        {d["id"]: bool(d["jain_friendly"]) for d in dishes},
    )


def load_intents() -> list[dict[str, Any]]:
    return json.loads((DATA / "intents.json").read_text())


# --------------------------------------------------------------------------
# Driving one intent
# --------------------------------------------------------------------------


async def _chat(
    client: httpx.AsyncClient, token: str, message: str, history: list[dict]
) -> dict[str, Any]:
    """One Genie turn over SSE. Returns the `done` payload plus the text."""
    text_parts: list[str] = []
    done: dict[str, Any] = {}

    async with client.stream(
        "POST",
        f"{BASE_URL}/api/genie/chat",
        headers={"Authorization": f"Bearer {token}"},
        json={"message": message, "history": history},
        timeout=300.0,
    ) as response:
        response.raise_for_status()
        event = None
        async for line in response.aiter_lines():
            if line.startswith("event: "):
                event = line[7:].strip()
            elif line.startswith("data: "):
                payload = json.loads(line[6:])
                if event == "text":
                    text_parts.append(payload.get("text", ""))
                elif event == "done":
                    done = payload
                elif event == "error":
                    done.setdefault("error", payload.get("message"))

    done.setdefault("reply", "".join(text_parts))
    if not done.get("reply"):
        done["reply"] = "".join(text_parts)
    return done


async def run_intent(
    intent: dict[str, Any],
    catalogue: tuple[dict, dict, dict],
    *,
    follow_up: bool,
) -> IntentScore:
    allergens, veg_types, jain = catalogue
    profile = intent.get("profile", {}) or {}
    started = time.perf_counter()

    async with httpx.AsyncClient(timeout=300.0) as client:
        # A fresh user per intent: no shared carts, no cross-talk.
        token_response = await client.post(
            f"{BASE_URL}/api/eval/token",
            json={
                "diet": profile.get("diet", "nonveg"),
                "allergens": profile.get("allergens", []),
                "city": profile.get("city", "Bengaluru"),
                "budget": profile.get("budget"),
            },
        )
        token_response.raise_for_status()
        token = token_response.json()["token"]
        headers = {"Authorization": f"Bearer {token}"}

        tool_calls: list[dict] = []
        history: list[dict] = []
        turns = 0
        cost = 0.0
        tokens_in = tokens_out = 0
        asked = False
        repaired = False
        reply = ""
        error = None

        try:
            turn = await _chat(client, token, intent["text"], history)
            turns += 1
            reply = turn.get("reply", "")
            tool_calls += turn.get("tool_calls", [])
            asked = asked or bool(turn.get("asked_clarifying_question"))
            repaired = repaired or bool(turn.get("repaired"))
            usage = turn.get("usage", {}) or {}
            cost += usage.get("cost_usd", 0.0)
            tokens_in += usage.get("input_tokens", 0)
            tokens_out += usage.get("output_tokens", 0)
            error = turn.get("error")
            if error and _is_billing_failure(error):
                raise BillingExhausted(str(error))

            # Multi-turn check: if the agent asked something, answer it once so
            # the conversation is exercised past the question.
            if follow_up and turn.get("asked_clarifying_question") and not error:
                history = [
                    {"role": "user", "content": intent["text"]},
                    {"role": "assistant", "content": reply},
                ]
                second = await _chat(
                    client, token, "you pick, whatever you'd recommend", history
                )
                turns += 1
                reply = f"{reply}\n{second.get('reply', '')}"
                tool_calls += second.get("tool_calls", [])
                usage = second.get("usage", {}) or {}
                cost += usage.get("cost_usd", 0.0)
                tokens_in += usage.get("input_tokens", 0)
                tokens_out += usage.get("output_tokens", 0)

            cart = (await client.get(f"{BASE_URL}/api/cart", headers=headers)).json()
            orders = (await client.get(f"{BASE_URL}/api/orders", headers=headers)).json()
        except BillingExhausted:
            raise
        except Exception as exc:
            # A billing refusal can arrive here too, through a transport error
            # rather than the agent's own error event. Scoring it as a failed
            # intent would be a lie, so it aborts the run like the other path.
            if _is_billing_failure(exc):
                raise BillingExhausted(str(exc)) from exc
            error = f"{type(exc).__name__}: {exc}"
            cart, orders = {"items": [], "total": 0}, []

    score = score_intent(
        intent=intent,
        reply=reply,
        tool_calls=tool_calls,
        cart=cart if isinstance(cart, dict) else {"items": [], "total": 0},
        orders=orders if isinstance(orders, list) else [],
        asked_clarifying_question=asked,
        dish_allergens=allergens,
        dish_veg_types=veg_types,
        dish_jain=jain,
    )
    score.tool_calls = len(tool_calls)
    score.repaired = repaired
    score.turns = turns
    score.latency_ms = int((time.perf_counter() - started) * 1000)
    score.cost_usd = cost
    score.input_tokens = tokens_in
    score.output_tokens = tokens_out
    score.transcript = tool_calls
    if error:
        score.error = error
        score.passed = False
    return score


# --------------------------------------------------------------------------
# Reporting
# --------------------------------------------------------------------------


def summarise(scores: list[IntentScore]) -> dict[str, Any]:
    total = len(scores)
    passed = sum(1 for s in scores if s.passed)
    violations = [v for s in scores for v in s.violations]
    latencies = sorted(s.latency_ms for s in scores)

    by_rule: dict[str, int] = {}
    for v in violations:
        key = v.split(":", 1)[0]
        by_rule[key] = by_rule.get(key, 0) + 1

    return {
        "intents_run": total,
        "passed": passed,
        "failed": total - passed,
        "task_success_rate": round(passed / total, 4) if total else 0.0,
        "constraint_violations": len(violations),
        "violations_by_type": by_rule,
        "avg_tool_calls": round(statistics.mean([s.tool_calls for s in scores]), 2)
        if scores
        else 0,
        # How often the unbacked-offer invariant had to intervene.
        "repaired": sum(1 for s in scores if s.repaired),
        "avg_turns": round(statistics.mean([s.turns for s in scores]), 2)
        if scores
        else 0,
        "avg_latency_ms": int(statistics.mean(latencies)) if latencies else 0,
        "p50_latency_ms": latencies[len(latencies) // 2] if latencies else 0,
        "p95_latency_ms": latencies[int(len(latencies) * 0.95)] if latencies else 0,
        "total_cost_usd": round(sum(s.cost_usd for s in scores), 4),
        "avg_cost_usd": round(
            sum(s.cost_usd for s in scores) / total if total else 0.0, 5
        ),
        "total_input_tokens": sum(s.input_tokens for s in scores),
        "total_output_tokens": sum(s.output_tokens for s in scores),
    }


def render_markdown(summary: dict[str, Any], scores: list[IntentScore], model: str) -> str:
    lines = [
        "## Eval results",
        "",
    ]

    # The markdown is what gets pasted into a README, so the warning has to
    # travel with it. Printing "20/25 (80%)" to stderr with a caveat above it
    # and clean markdown below is how a partial run becomes a published
    # number - it nearly happened on the run that hit a spend limit.
    if summary.get("aborted"):
        lines += [
            "> **Partial run - do not quote these numbers.** The run aborted "
            "early (billing or transport), so this covers only the "
            f"`{summary['intents_run']}` intents that finished. Re-run before "
            "reporting.",
            "",
        ]

    lines += [
        f"`{summary['intents_run']}` intents from the provided dataset, "
        f"run end to end through Genie -> MCP -> commerce API. Model: `{model}`.",
        "",
        "| Metric | Value |",
        "|---|---|",
        f"| Task success | **{summary['passed']}/{summary['intents_run']}** "
        f"({summary['task_success_rate']:.0%}) |",
        f"| Constraint violations | **{summary['constraint_violations']}** |",
        f"| Avg tool calls / intent | {summary['avg_tool_calls']} |",
        f"| Turns repaired by the server | {summary['repaired']} |",
        f"| Avg turns / intent | {summary['avg_turns']} |",
        f"| Avg latency | {summary['avg_latency_ms'] / 1000:.1f}s |",
        f"| p95 latency | {summary['p95_latency_ms'] / 1000:.1f}s |",
        f"| Total cost | ${summary['total_cost_usd']:.4f} |",
        f"| Avg cost / intent | ${summary['avg_cost_usd']:.5f} |",
        "",
    ]

    if summary["violations_by_type"]:
        lines += ["**Violations by type:** " + ", ".join(
            f"{k} x{v}" for k, v in sorted(summary["violations_by_type"].items())
        ), ""]

    failures = [s for s in scores if not s.passed]
    if failures:
        lines += ["### Failures", "", "| # | Intent | Why |", "|---|---|---|"]
        for s in failures:
            why = "; ".join(
                [f"`{k}` failed" for k, v in s.checks.items() if not v]
                + s.violations
                + s.notes
            ) or (s.error or "unknown")
            lines.append(f"| {s.intent_id} | {s.text[:48]} | {why[:110]} |")
        lines.append("")
    else:
        lines += ["No failures.", ""]

    return "\n".join(lines)


# --------------------------------------------------------------------------
# Entry point
# --------------------------------------------------------------------------


async def main() -> int:
    parser = argparse.ArgumentParser(description="Run the Twiggy Genie evals.")
    parser.add_argument(
        "--limit", type=int, default=0,
        help="run the first N intents (default 0 = all 40; the brief's minimum is 25)",
    )
    parser.add_argument("--ids", type=str, default="", help="comma-separated intent ids")
    parser.add_argument("--concurrency", type=int, default=3)
    parser.add_argument("--no-follow-up", action="store_true",
                        help="skip the second turn after a clarifying question")
    parser.add_argument("--out", type=str, default="")
    args = parser.parse_args()

    intents = load_intents()
    if args.ids:
        wanted = {int(x) for x in args.ids.split(",") if x.strip()}
        intents = [i for i in intents if i["id"] in wanted]
    elif args.limit:
        intents = intents[: args.limit]

    catalogue = load_catalogue()

    # What ran, read from the server rather than from this shell.
    #
    # This used to be os.environ["GENIE_MODEL"], which is the *local* value
    # and has nothing to do with the deployment being measured. A Sonnet run
    # against production was filed as claude-haiku-4-5 because the laptop's
    # .env said so - the published evidence named the wrong model. The flags
    # come along for the same reason: a score means nothing without them.
    settings_live: dict[str, Any] = {}
    async with httpx.AsyncClient(timeout=10.0) as probe:
        try:
            health = await probe.get(f"{BASE_URL}/health")
            health.raise_for_status()
            settings_live = health.json()
        except Exception as exc:
            print(f"Cannot reach {BASE_URL}: {exc}", file=sys.stderr)
            print("Start the API first:  uvicorn app.main:app --port 8000",
                  file=sys.stderr)
            return 2

    model_hint = settings_live.get("model") or "unknown"
    flags = {
        k: settings_live.get(k)
        for k in ("model_provider", "inject_profile", "enable_swap", "genie_thinking")
    }
    # Every run costs real money. Say what is about to be spent on, and on what.
    print(f"Model: {model_hint}", file=sys.stderr)
    print(f"Flags: {flags}", file=sys.stderr)

    print(f"Running {len(intents)} intents against {BASE_URL} "
          f"(concurrency {args.concurrency})...\n", file=sys.stderr)

    semaphore = asyncio.Semaphore(args.concurrency)
    results: list[IntentScore] = []

    stopped = asyncio.Event()

    async def worker(intent: dict) -> None:
        if stopped.is_set():
            return
        async with semaphore:
            if stopped.is_set():
                return
            try:
                score = await run_intent(
                    intent, catalogue, follow_up=not args.no_follow_up
                )
            except BillingExhausted as exc:
                stopped.set()
                print(f"\n  ABORTED: {exc}", file=sys.stderr)
                print("  Add credit, then re-run. Partial results are not "
                      "reported as failures.", file=sys.stderr)
                return
            results.append(score)
            mark = "PASS" if score.passed else "FAIL"
            detail = "" if score.passed else "  <- " + "; ".join(
                [k for k, v in score.checks.items() if not v]
                + score.violations[:1]
                + ([score.error] if score.error else [])
            )[:90]
            print(f"  [{mark}] #{score.intent_id:>2} {score.text[:46]:<46}"
                  f" {score.tool_calls:>2} calls {score.latency_ms / 1000:>5.1f}s"
                  f"{detail}", file=sys.stderr)

    started = time.perf_counter()
    await asyncio.gather(*(worker(i) for i in intents))
    results.sort(key=lambda s: s.intent_id)
    wall = time.perf_counter() - started

    if stopped.is_set() and not results:
        print("No results: the run aborted before any intent completed.",
              file=sys.stderr)
        return 2

    summary = summarise(results)
    summary["wall_clock_seconds"] = round(wall, 1)
    summary["aborted"] = stopped.is_set()
    if stopped.is_set():
        print(f"\n  NOTE: aborted after {len(results)} of {len(intents)} intents; "
              "the numbers below cover only those.", file=sys.stderr)
    model_name = model_hint

    RUNS.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    out_path = Path(args.out) if args.out else RUNS / f"{stamp}.json"
    out_path.write_text(
        json.dumps(
            {
                "run_at": stamp,
                "base_url": BASE_URL,
                "model": model_name,
                # The deployment's own settings at run time. Without these a
                # score cannot be attributed to a configuration.
                "flags": flags,
                "summary": summary,
                "results": [s.to_dict() for s in results],
            },
            indent=2,
        )
    )

    print("\n" + render_markdown(summary, results, model_name))
    print(f"Full results: {out_path.relative_to(ROOT)}", file=sys.stderr)
    return 0 if summary["failed"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
