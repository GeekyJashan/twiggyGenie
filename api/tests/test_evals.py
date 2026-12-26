"""The eval harness's own honesty, checked offline.

The harness reports a number that goes straight into a README, so the
failure mode that matters is not "the score is low" but "the score is
wrong in our favour". Both bugs covered here produced exactly that: a
billing refusal scored as a guardrail failure, and a partial run rendered
as clean markdown.

Nothing here contacts the API.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

EVALS = Path(__file__).resolve().parents[2] / "evals"
sys.path.insert(0, str(EVALS))

from run import _is_billing_failure, render_markdown, summarise  # noqa: E402
from scorer import IntentScore  # noqa: E402


def _score(intent_id: int, passed: bool, **kw) -> IntentScore:
    return IntentScore(
        intent_id=intent_id,
        text=f"intent {intent_id}",
        profile={},
        expectations={},
        passed=passed,
        **kw,
    )


class TestBillingIsNeverScoredAsAFailure:
    """A spend limit is not a guardrail result.

    Three of five failures in one run were the Anthropic key hitting its
    configured limit. Reported as 20/25, that reads as a regression in the
    agent. It was a billing event, and the harness must abort rather than
    blame the product.
    """

    @pytest.mark.parametrize(
        "message",
        [
            "400 You have reached your specified API usage limits. "
            "You will regain access on 2027-01-01 at 00:00 UTC.",
            "Your credit balance is too low to access the Anthropic API",
            "billing error: payment required",
        ],
    )
    def test_billing_messages_are_recognised(self, message):
        assert _is_billing_failure(message)

    @pytest.mark.parametrize(
        "message",
        [
            "restaurant_closed",
            "allergen_blocked: contains peanut",
            "unhandled errors in a TaskGroup (1 sub-exception)",
            "",
        ],
    )
    def test_product_failures_are_not_mistaken_for_billing(self, message):
        """Over-matching would abort a run on a real guardrail refusal and
        hide a genuine regression - the opposite mistake, equally bad."""
        assert not _is_billing_failure(message)

    def test_it_reads_exceptions_not_just_strings(self):
        assert _is_billing_failure(RuntimeError("credit balance is too low"))


class TestPartialRunsAreLabelled:
    """The markdown is what gets pasted into the README, so the warning has
    to be in the markdown - not only on stderr above it."""

    def test_an_aborted_run_is_marked_in_the_markdown(self):
        summary = summarise([_score(1, True), _score(2, True)])
        summary["aborted"] = True
        out = render_markdown(summary, [_score(1, True)], "claude-haiku-4-5")
        assert "do not quote these numbers" in out.lower()
        assert "partial run" in out.lower()

    def test_a_complete_run_carries_no_warning(self):
        summary = summarise([_score(1, True), _score(2, True)])
        summary["aborted"] = False
        out = render_markdown(summary, [_score(1, True)], "claude-haiku-4-5")
        assert "do not quote" not in out.lower()


class TestSummaryArithmetic:
    """The headline number has to match the rows under it."""

    def test_success_rate_counts_what_actually_passed(self):
        summary = summarise([_score(i, i <= 3) for i in range(1, 6)])
        assert summary["intents_run"] == 5
        assert summary["passed"] == 3
        assert summary["failed"] == 2
        assert summary["task_success_rate"] == pytest.approx(0.6)

    def test_violations_are_counted_separately_from_failures(self):
        """A pass with a constraint violation is the worst possible outcome
        to miscount, because it is the one the brief cares most about."""
        scores = [
            _score(1, True, violations=["allergen_blocked"]),
            _score(2, True),
        ]
        summary = summarise(scores)
        assert summary["passed"] == 2
        assert summary["constraint_violations"] == 1
        assert summary["violations_by_type"] == {"allergen_blocked": 1}

    def test_an_empty_run_does_not_divide_by_zero(self):
        summary = summarise([])
        assert summary["intents_run"] == 0
        assert summary["task_success_rate"] == 0
