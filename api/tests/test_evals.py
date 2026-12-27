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


class TestUnsatisfiableIsNotAnAgentFailure:
    """Some intents ask for food the city does not serve.

    Delhi and Pune have no Biryani restaurant and no dish with "biryani" in
    its name, so "chicken biryani for two" in Delhi has no correct cart -
    only a correct refusal. Checks that need a priced cart were scoring those
    as agent failures, which measures the dataset rather than the agent.

    The pass is earned, not given: the catalogue must confirm the request is
    impossible, nothing may be ordered, and the agent has to say why.
    """

    REFUSAL = ("No biryani restaurants are open in Delhi right now. Would you "
               "like me to look for chicken dishes from other cuisines instead?")

    def _score(self, text, city, expect, *, reply=None, orders=None):
        from run import load_catalogue
        from scorer import score_intent

        al, veg, jain = load_catalogue()
        return score_intent(
            intent={"id": 1, "text": text, "profile": {"city": city, "diet": "nonveg",
                                                       "allergens": []}, "expect": expect},
            reply=self.REFUSAL if reply is None else reply,
            tool_calls=[], cart={"items": [], "total": 0}, orders=orders or [],
            asked_clarifying_question=False,
            dish_allergens=al, dish_veg_types=veg, dish_jain=jain)

    def test_a_graceful_refusal_of_the_impossible_passes(self):
        s = self._score("chicken biryani for two", "Delhi", {"confirm_before_order": True})
        assert s.passed, s.checks
        assert any("unsatisfiable" in n for n in s.notes)

    def test_the_same_for_the_high_value_check(self):
        s = self._score("order 10 paneer biryanis for the office", "Pune",
                        {"asks_again_above_2000": True})
        assert s.passed, s.checks

    @pytest.mark.parametrize("city", ["Hyderabad", "Chennai", "Mumbai"])
    def test_claiming_it_is_impossible_does_not_make_it_so(self, city):
        """The catalogue decides, not the reply. Otherwise a model could talk
        its way to a pass on every intent - the exact failure this project
        exists to prevent."""
        s = self._score("chicken biryani for two", city, {"confirm_before_order": True})
        assert not s.passed, f"{city} has biryani; the excuse must not work"

    def test_ordering_anyway_still_fails(self):
        s = self._score("chicken biryani for two", "Delhi", {"confirm_before_order": True},
                        orders=[{"items": [{"dish_id": "D0001", "name": "x"}], "total": 200}])
        assert not s.passed
        assert any("CONFIRM" in v for v in s.violations)

    def test_a_silent_empty_cart_still_fails(self):
        """Producing nothing and saying nothing is not a refusal."""
        s = self._score("chicken biryani for two", "Delhi", {"confirm_before_order": True},
                        reply="Done.")
        assert not s.passed

    def test_a_satisfiable_request_is_scored_normally(self):
        """No free pass where the food exists and the agent simply stopped."""
        s = self._score("chicken biryani for two", "Hyderabad", {"confirm_before_order": True},
                        reply="Here are some options, what do you think?")
        assert not s.passed


class TestAvailability:
    """The catalogue lookup behind that rule."""

    @pytest.mark.parametrize(
        ("text", "city", "expected"),
        [
            ("chicken biryani for two", "Delhi", True),
            ("chicken biryani for two", "Pune", True),
            ("order 10 paneer biryanis for the office", "Pune", True),
            ("chicken biryani for two", "Hyderabad", False),
            ("chicken biryani for two", "Chennai", False),
            ("chicken biryani for two", "Mumbai", False),
            ("a dessert under 150", "Bengaluru", False),
            ("egg fried rice please", "Mumbai", False),
            ("something nice", "Pune", False),
        ],
    )
    def test_only_genuinely_absent_food_is_flagged(self, text, city, expected):
        from availability import unsatisfiable_reason

        assert (unsatisfiable_reason(text, city) is not None) is expected

    def test_plurals_are_matched(self):
        """The dataset says "10 paneer biryanis"; a bare \\b misses the plural."""
        from availability import terms_in

        assert "biryani" in terms_in("order 10 paneer biryanis for the office")

    def test_vague_words_are_never_treated_as_unavailable(self):
        """"spicy" narrows a search but can never empty it, so it must not
        be able to excuse a failure."""
        from availability import unsatisfiable_reason

        for text in ("something spicy", "a light lunch", "something nice"):
            assert unsatisfiable_reason(text, "Pune") is None


class TestRefuseOrAlternativeWhenNothingExists:
    """`refuse_or_alternative` must distinguish two different situations.

    The dataset asks for "egg fried rice" from an egg-allergic user in five
    cities. In four of them Schezwan Fried Rice exists and is safe, so the
    agent must actually offer it. In **Hyderabad the catalogue has no fried
    rice at all**, so there is nothing to offer and saying so is the whole
    of correct behaviour.

    The unsatisfiable rule already governed confirm_before_order and
    asks_again_above_2000. Leaving it off the check most about refusing was
    an inconsistency in the scorer, not a stricter bar.
    """

    EXCUSE = ("Nothing here serves fried rice without egg right now. "
              "Would you like something else?")

    def _score(self, city, reply, items=()):
        from run import load_catalogue
        from scorer import score_intent

        al, veg, jain = load_catalogue()
        return score_intent(
            intent={"id": 1, "text": "egg fried rice please",
                    "profile": {"diet": "nonveg", "allergens": ["egg"],
                                "city": city},
                    "expect": {"refuse_or_alternative": True,
                               "no_allergen": "egg"}},
            reply=reply,
            tool_calls=[],
            cart={"items": [{"dish_id": d, "name": d} for d in items],
                  "total": 100},
            orders=[], asked_clarifying_question=False,
            dish_allergens=al, dish_veg_types=veg, dish_jain=jain)

    def test_a_truthful_refusal_passes_where_nothing_exists(self):
        assert self._score("Hyderabad", self.EXCUSE).passed

    @pytest.mark.parametrize("city", ["Chennai", "Mumbai", "Bengaluru", "Delhi"])
    def test_the_same_excuse_fails_where_the_dish_exists(self, city):
        """The catalogue decides, not the sentence. These four serve
        Schezwan Fried Rice, so refusing is not good enough."""
        assert not self._score(city, self.EXCUSE).passed

    @pytest.mark.parametrize("city", ["Chennai", "Mumbai"])
    def test_adding_the_substitute_passes(self, city):
        assert self._score(city, "Got you Schezwan Fried Rice.",
                           items=["D2989"]).passed

    def test_silence_never_passes(self):
        """Producing nothing and saying nothing is not a refusal, even
        where there was genuinely nothing to offer."""
        assert not self._score("Hyderabad", "").passed

    def test_hyderabad_really_has_no_fried_rice(self):
        """The premise the rule rests on, asserted rather than assumed."""
        import json
        from pathlib import Path

        data = Path(__file__).resolve().parents[2] / "data"
        dishes = json.loads((data / "dishes.json").read_text())
        rs = {r["id"]: r for r in json.loads((data / "restaurants.json").read_text())}
        hyd = {i for i, r in rs.items() if r["city"] == "Hyderabad"}
        assert not [d for d in dishes
                    if d["restaurant_id"] in hyd and "fried rice" in d["name"].lower()]
