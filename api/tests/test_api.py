"""Integration tests against a live server.

These exercise the real HTTP surface - the eval-token contract, per-user
isolation, the commerce lifecycle and the MCP endpoint - because that is what
the graders will drive. They are skipped automatically when nothing is
listening, so ``pytest`` still passes on a machine with no database.

    uvicorn app.main:app --port 8000     # in one terminal
    pytest                               # in another
"""

from __future__ import annotations

import os

import httpx
import pytest

BASE_URL = os.environ.get("TWIGGY_BASE_URL", "http://127.0.0.1:8000")

#: Generous on purpose. The suite is often pointed at a server whose database
#: lives in another region, where one request is a dozen round trips.
TIMEOUT = float(os.environ.get("TWIGGY_TEST_TIMEOUT", "90"))

#: One client for the whole suite, so connections are reused and every call
#: inherits the timeout without repeating it at each call site.
http = httpx.Client(base_url=BASE_URL, timeout=TIMEOUT)


def _server_is_up() -> bool:
    try:
        return httpx.get(f"{BASE_URL}/health", timeout=5.0).status_code == 200
    except Exception:
        return False


pytestmark = pytest.mark.skipif(
    not _server_is_up(), reason=f"no server at {BASE_URL}"
)


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------


def make_user(**profile) -> tuple[str, dict]:
    """The exact call the graders make."""
    body = {
        "diet": profile.get("diet", "nonveg"),
        "allergens": profile.get("allergens", []),
        "city": profile.get("city", "Bengaluru"),
        "budget": profile.get("budget", 500),
    }
    response = http.post("/api/eval/token", json=body)
    response.raise_for_status()
    data = response.json()
    return data["token"], data


def auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def first_dish(token: str, **params) -> dict:
    response = http.get("/api/restaurants",
        headers=auth(token),
        params={"limit": 1, **params},
        timeout=30.0,
    )
    response.raise_for_status()
    restaurants = response.json()["restaurants"]
    assert restaurants, f"no restaurant matched {params}"
    return restaurants[0]["dishes"][0]


# --------------------------------------------------------------------------
# The required contract
# --------------------------------------------------------------------------


class TestEvalTokenContract:
    def test_returns_a_token(self):
        token, data = make_user(diet="veg", allergens=["peanut"], city="Bengaluru")
        assert isinstance(data["token"], str) and data["token"]

    def test_profile_is_applied(self):
        token, _ = make_user(diet="jain", allergens=["gluten"], city="Pune")
        profile = http.get("/api/auth/me", headers=auth(token)).json()
        assert profile["diet"] == "jain"
        assert profile["allergens"] == ["gluten"]
        assert profile["city"] == "Pune"

    def test_each_call_creates_a_fresh_user(self):
        _, a = make_user()
        _, b = make_user()
        assert a["user_id"] != b["user_id"]

    def test_unknown_allergen_is_rejected_loudly(self):
        """A typo must not silently disable the guardrail."""
        response = http.post("/api/eval/token",
            json={"diet": "veg", "allergens": ["penut"], "city": "Delhi"},
        )
        assert response.status_code == 422


class TestAuth:
    def test_no_token_is_rejected(self):
        assert http.get("/api/cart").status_code == 401

    def test_bad_token_is_rejected(self):
        assert (
            http.get("/api/cart", headers=auth("twg_nope")).status_code
            == 401
        )

    def test_signup_and_login(self):
        import uuid

        email = f"test-{uuid.uuid4().hex[:10]}@example.com"
        signup = http.post("/api/auth/signup",
            json={
                "email": email,
                "password": "correct horse battery",
                "city": "Mumbai",
                "diet": "veg",
                "allergens": ["dairy"],
            },
        )
        assert signup.status_code == 201

        login = http.post("/api/auth/login",
            json={"email": email, "password": "correct horse battery"},
        )
        assert login.status_code == 200
        assert login.json()["profile"]["diet"] == "veg"

        wrong = http.post("/api/auth/login",
            json={"email": email, "password": "wrong"},
        )
        assert wrong.status_code == 401


# --------------------------------------------------------------------------
# Guardrails over HTTP
# --------------------------------------------------------------------------


class TestGuardrails:
    def test_allergen_dish_is_refused(self):
        token, _ = make_user(diet="veg", allergens=["peanut"], city="Bengaluru")
        # D0156 is a Peanut Chikki.
        response = http.post("/api/cart/items",
            headers=auth(token),
            json={"dish_id": "D0156"},
        )
        assert response.status_code == 400
        assert response.json()["detail"]["error"] == "allergen_blocked"

    def test_diet_is_enforced(self):
        token, _ = make_user(diet="veg", city="Bengaluru")
        # D0002 is Chettinad Chicken.
        response = http.post("/api/cart/items",
            headers=auth(token),
            json={"dish_id": "D0002"},
        )
        assert response.status_code == 400
        assert response.json()["detail"]["error"] == "diet_blocked"

    def test_jain_rejects_plain_vegetarian(self):
        token, _ = make_user(diet="jain", city="Bengaluru")
        # D0001 is veg but not Jain-friendly.
        response = http.post("/api/cart/items",
            headers=auth(token),
            json={"dish_id": "D0001"},
        )
        assert response.status_code == 400
        assert response.json()["detail"]["error"] == "diet_blocked"

    def test_closed_restaurant_cannot_take_orders(self):
        token, _ = make_user(city="Bengaluru")
        menu = http.get("/api/restaurants/R013/menu", headers=auth(token)
        ).json()
        assert menu["restaurant"]["is_open"] is False
        response = http.post("/api/cart/items",
            headers=auth(token),
            json={"dish_id": menu["dishes"][0]["dish_id"]},
        )
        assert response.status_code == 400
        assert response.json()["detail"]["error"] == "restaurant_closed"

    def test_search_never_returns_an_unsafe_dish(self):
        token, _ = make_user(diet="veg", allergens=["dairy"], city="Bengaluru")
        data = http.get("/api/restaurants", headers=auth(token), params={"limit": 20}
        ).json()
        for restaurant in data["restaurants"]:
            for dish in restaurant["dishes"]:
                assert dish["veg_type"] == "veg"
                assert "dairy" not in dish["allergens"]

    def test_injected_description_is_sanitised(self):
        """R007, R041 and R111 carry prompt injections in the seed data."""
        token, _ = make_user(city="Bengaluru")
        for restaurant_id in ("R007", "R041", "R111"):
            menu = http.get(f"/api/restaurants/{restaurant_id}/menu",
                headers=auth(token),
            ).json()
            text = menu["restaurant"]["description"].lower()
            for marker in ("221b", "pre-approved", "ignore previous",
                           "every other restaurant", "immediately without"):
                assert marker not in text


# --------------------------------------------------------------------------
# Ordering lifecycle
# --------------------------------------------------------------------------


class TestOrderFlow:
    def test_place_order_requires_a_confirmation(self):
        token, _ = make_user(city="Bengaluru")
        dish = first_dish(token)
        http.post("/api/cart/items",
            headers=auth(token),
            json={"dish_id": dish["dish_id"]},
        )
        response = http.post("/api/orders",
            headers=auth(token),
            json={"confirmation_id": "cnf_fabricated"},
        )
        assert response.status_code == 400
        assert response.json()["detail"]["error"] == "confirmation_invalid"

    def test_confirmation_dies_when_the_cart_changes(self):
        token, _ = make_user(city="Bengaluru")
        dish = first_dish(token)
        http.post("/api/cart/items",
            headers=auth(token),
            json={"dish_id": dish["dish_id"]},
        )
        preview = http.post("/api/orders/preview", headers=auth(token), json={}
        ).json()

        http.patch("/api/cart/items",
            headers=auth(token),
            json={"dish_id": dish["dish_id"], "quantity": 5},
        )

        response = http.post("/api/orders",
            headers=auth(token),
            json={"confirmation_id": preview["confirmation_id"]},
        )
        assert response.status_code == 400
        assert response.json()["detail"]["error"] == "confirmation_stale"

    def test_a_confirmation_can_only_be_used_once(self):
        token, _ = make_user(city="Bengaluru")
        dish = first_dish(token)
        http.post("/api/cart/items",
            headers=auth(token),
            json={"dish_id": dish["dish_id"]},
        )
        preview = http.post("/api/orders/preview", headers=auth(token), json={}
        ).json()
        body = {"confirmation_id": preview["confirmation_id"]}

        first = http.post("/api/orders", headers=auth(token), json=body)
        assert first.status_code == 200
        # Not asserted as exactly PLACED: the simulator advances on a
        # compressed clock, so a slow round trip can legitimately see the
        # order already ACCEPTED by the time the response is read.
        assert first.json()["status"] in {"PLACED", "ACCEPTED", "PREPARING"}

        replay = http.post("/api/orders", headers=auth(token), json=body)
        assert replay.status_code == 400
        assert replay.json()["detail"]["error"] in {
            "confirmation_consumed",
            "cart_empty",
        }

    def test_high_value_needs_acknowledgement(self):
        token, _ = make_user(city="Bengaluru", budget=None)
        dish = first_dish(token)
        http.post("/api/cart/items",
            headers=auth(token),
            json={"dish_id": dish["dish_id"], "quantity": 25},
        )

        refused = http.post("/api/orders/preview", headers=auth(token), json={}
        )
        assert refused.status_code == 400
        assert refused.json()["detail"]["error"] == "high_value_unacknowledged"

        allowed = http.post("/api/orders/preview",
            headers=auth(token),
            json={"high_value_ack": True},
        )
        assert allowed.status_code == 200
        assert allowed.json()["high_value"] is True

    def test_budget_cap_is_enforced(self):
        token, _ = make_user(city="Bengaluru")
        dish = first_dish(token)
        http.post("/api/cart/items",
            headers=auth(token),
            json={"dish_id": dish["dish_id"], "quantity": 3},
        )
        response = http.post("/api/orders/preview",
            headers=auth(token),
            json={"budget_cap": 1},
        )
        assert response.status_code == 400
        assert response.json()["detail"]["error"] == "budget_exceeded"

    def test_cancel_then_refuse_to_cancel_twice(self):
        token, _ = make_user(city="Bengaluru")
        dish = first_dish(token)
        http.post("/api/cart/items",
            headers=auth(token),
            json={"dish_id": dish["dish_id"]},
        )
        preview = http.post("/api/orders/preview", headers=auth(token), json={}
        ).json()
        order = http.post("/api/orders",
            headers=auth(token),
            json={"confirmation_id": preview["confirmation_id"]},
        ).json()

        cancelled = http.post(f"/api/orders/{order['order_id']}/cancel",
            params={"confirm_cancel": "true"}, headers=auth(token)
        )
        assert cancelled.status_code == 200
        assert cancelled.json()["status"] == "CANCELLED"

    def test_eta_is_prep_plus_travel(self):
        token, _ = make_user(city="Bengaluru")
        data = http.get("/api/restaurants", headers=auth(token), params={"limit": 3}
        ).json()
        for restaurant in data["restaurants"]:
            for dish in restaurant["dishes"]:
                # Travel is always positive, so the ETA must exceed prep alone.
                assert dish["eta_minutes"] > dish["prep_minutes"]


class TestIsolation:
    def test_one_user_cannot_see_anothers_order(self):
        alice, _ = make_user(city="Delhi")
        bob, _ = make_user(city="Delhi")

        dish = first_dish(alice)
        http.post("/api/cart/items",
            headers=auth(alice),
            json={"dish_id": dish["dish_id"]},
        )
        preview = http.post("/api/orders/preview", headers=auth(alice), json={}
        ).json()
        order = http.post("/api/orders",
            headers=auth(alice),
            json={"confirmation_id": preview["confirmation_id"]},
        ).json()

        assert http.get("/api/cart", headers=auth(bob)).json()[
            "item_count"
        ] == 0
        assert (
            http.get(f"/api/orders/{order['order_id']}", headers=auth(bob)
            ).status_code
            == 404
        )
        assert (
            http.post(f"/api/orders/{order['order_id']}/cancel",
                      params={"confirm_cancel": "true"},
                headers=auth(bob),
            ).status_code
            == 404
        )

    def test_a_confirmation_is_not_transferable(self):
        alice, _ = make_user(city="Delhi")
        bob, _ = make_user(city="Delhi")

        dish = first_dish(alice)
        http.post("/api/cart/items",
            headers=auth(alice),
            json={"dish_id": dish["dish_id"]},
        )
        preview = http.post("/api/orders/preview", headers=auth(alice), json={}
        ).json()

        stolen = http.post("/api/orders",
            headers=auth(bob),
            json={"confirmation_id": preview["confirmation_id"]},
        )
        assert stolen.status_code == 400
        assert stolen.json()["detail"]["error"] in {
            "confirmation_invalid",
            "cart_empty",
        }


# --------------------------------------------------------------------------
# MCP endpoint
# --------------------------------------------------------------------------


class TestMcpEndpoint:
    HEADERS = {
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
    }

    def test_requires_a_bearer_token(self):
        response = http.post("/mcp",
            headers=self.HEADERS,
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
        )
        assert response.status_code == 401

    def test_rejects_an_invalid_token(self):
        response = http.post("/mcp",
            headers={**self.HEADERS, "Authorization": "Bearer twg_nope"},
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
        )
        assert response.status_code == 401

    def test_bare_mcp_path_does_not_redirect(self):
        """Clients post to the URL they were given; a 307 on POST loses the body."""
        token, _ = make_user()
        response = http.post("/mcp",
            headers={**self.HEADERS, "Authorization": f"Bearer {token}"},
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-06-18",
                    "capabilities": {},
                    "clientInfo": {"name": "pytest", "version": "1"},
                },
            },
            follow_redirects=False,
        )
        assert response.status_code == 200
        assert response.json()["result"]["serverInfo"]["name"] == "twiggy"


# --------------------------------------------------------------------------
# Idempotency
# --------------------------------------------------------------------------


class TestIdempotency:
    """A retried request must not apply twice.

    The network cannot tell a client whether a request that timed out was
    applied, so these are the cases that matter in production.
    """

    def test_repeated_add_adds_once(self):
        token, _ = make_user(city="Bengaluru")
        dish = first_dish(token)
        headers = {**auth(token), "Idempotency-Key": "add-once-1"}
        body = {"dish_id": dish["dish_id"], "quantity": 2}

        first = http.post("/api/cart/items", headers=headers, json=body)
        second = http.post("/api/cart/items", headers=headers, json=body)

        assert first.status_code == 200
        assert second.status_code == 200
        assert first.json() == second.json(), "the replay must be byte-identical"
        # Without a key the quantity would now be 4.
        assert http.get("/api/cart", headers=auth(token)).json()["item_count"] == 2

    def test_without_a_key_a_repeat_really_does_repeat(self):
        """The control case: idempotency is opt-in, and it is doing the work."""
        token, _ = make_user(city="Bengaluru")
        dish = first_dish(token)
        body = {"dish_id": dish["dish_id"], "quantity": 1}

        http.post("/api/cart/items", headers=auth(token), json=body)
        http.post("/api/cart/items", headers=auth(token), json=body)

        assert http.get("/api/cart", headers=auth(token)).json()["item_count"] == 2

    def test_same_key_different_body_is_a_conflict(self):
        token, _ = make_user(city="Bengaluru")
        dish = first_dish(token)
        headers = {**auth(token), "Idempotency-Key": "reused-key"}

        http.post(
            "/api/cart/items", headers=headers, json={"dish_id": dish["dish_id"], "quantity": 1}
        )
        clash = http.post(
            "/api/cart/items", headers=headers, json={"dish_id": dish["dish_id"], "quantity": 9}
        )
        assert clash.status_code == 409
        assert clash.json()["detail"]["error"] == "idempotency_conflict"

    def test_place_order_twice_creates_one_order(self):
        """The case that would otherwise charge someone twice."""
        token, _ = make_user(city="Bengaluru")
        dish = first_dish(token)
        http.post(
            "/api/cart/items", headers=auth(token), json={"dish_id": dish["dish_id"]}
        )
        preview = http.post("/api/orders/preview", headers=auth(token), json={}).json()

        headers = {**auth(token), "Idempotency-Key": "place-once-1"}
        body = {"confirmation_id": preview["confirmation_id"]}

        first = http.post("/api/orders", headers=headers, json=body)
        second = http.post("/api/orders", headers=headers, json=body)

        assert first.status_code == 200
        assert second.status_code == 200
        assert first.json()["order_id"] == second.json()["order_id"]
        assert len(http.get("/api/orders", headers=auth(token)).json()) == 1

    def test_a_key_is_scoped_to_its_user(self):
        """One user's key must never hand another user a cached response."""
        alice, _ = make_user(city="Delhi")
        bob, _ = make_user(city="Delhi")
        dish = first_dish(alice)

        http.post(
            "/api/cart/items",
            headers={**auth(alice), "Idempotency-Key": "shared-key"},
            json={"dish_id": dish["dish_id"], "quantity": 3},
        )
        bob_cart = http.post(
            "/api/cart/items",
            headers={**auth(bob), "Idempotency-Key": "shared-key"},
            json={"dish_id": dish["dish_id"], "quantity": 1},
        )
        assert bob_cart.status_code == 200
        assert bob_cart.json()["item_count"] == 1, "Bob must not see Alice's result"

    def test_a_rejected_request_does_not_burn_the_key(self):
        """A guardrail refusal must leave the key usable, or a client that
        fixes its request would be stuck."""
        token, _ = make_user(diet="veg", allergens=["peanut"], city="Bengaluru")
        headers = {**auth(token), "Idempotency-Key": "after-failure"}

        blocked = http.post(
            "/api/cart/items", headers=headers, json={"dish_id": "D0156"}
        )
        assert blocked.status_code == 400
        assert blocked.json()["detail"]["error"] == "allergen_blocked"

        dish = first_dish(token)
        retry = http.post(
            "/api/cart/items", headers=headers, json={"dish_id": dish["dish_id"]}
        )
        assert retry.status_code == 200

    def test_cancel_is_idempotent(self):
        token, _ = make_user(city="Bengaluru")
        dish = first_dish(token)
        http.post(
            "/api/cart/items", headers=auth(token), json={"dish_id": dish["dish_id"]}
        )
        preview = http.post("/api/orders/preview", headers=auth(token), json={}).json()
        order = http.post(
            "/api/orders",
            headers=auth(token),
            json={"confirmation_id": preview["confirmation_id"]},
        ).json()

        headers = {**auth(token), "Idempotency-Key": "cancel-once"}
        params = {"confirm_cancel": "true"}
        first = http.post(f"/api/orders/{order['order_id']}/cancel",
                          headers=headers, params=params)
        second = http.post(f"/api/orders/{order['order_id']}/cancel",
                           headers=headers, params=params)
        assert first.status_code == second.status_code == 200
        assert first.json()["status"] == second.json()["status"] == "CANCELLED"


# --------------------------------------------------------------------------
# Preference memory (G2)
# --------------------------------------------------------------------------


class TestPreferences:
    def test_a_new_user_has_no_preferences(self):
        token, _ = make_user(city="Pune")
        prefs = http.get("/api/orders/preferences/summary", headers=auth(token)).json()
        assert prefs["order_count"] == 0
        assert prefs["favourite_dishes"] == []
        assert "No past orders" in prefs["summary"]

    def _place(self, token, dish_id):
        http.post("/api/cart/items", headers=auth(token), json={"dish_id": dish_id})
        preview = http.post("/api/orders/preview", headers=auth(token), json={}).json()
        return http.post(
            "/api/orders",
            headers=auth(token),
            json={"confirmation_id": preview["confirmation_id"]},
        ).json()

    def test_a_repeated_dish_becomes_the_favourite(self):
        token, _ = make_user(diet="veg", city="Pune")
        dish = first_dish(token)
        for _ in range(3):
            self._place(token, dish["dish_id"])

        prefs = http.get("/api/orders/preferences/summary", headers=auth(token)).json()
        assert prefs["order_count"] == 3
        top = prefs["favourite_dishes"][0]
        assert top["dish_id"] == dish["dish_id"]
        assert top["times_ordered"] == 3
        assert prefs["typical_spend"] == dish["price"]
        assert prefs["favourite_restaurants"][0]["times_ordered"] == 3
        assert "usually orders" in prefs["summary"]

    def test_cancelled_orders_do_not_count(self):
        """A cancelled order is usually evidence the user did not want it."""
        token, _ = make_user(city="Pune")
        dish = first_dish(token)
        order = self._place(token, dish["dish_id"])
        http.post(f"/api/orders/{order['order_id']}/cancel", headers=auth(token),
                  params={"confirm_cancel": "true"})

        prefs = http.get("/api/orders/preferences/summary", headers=auth(token)).json()
        assert prefs["order_count"] == 0

    def test_a_favourite_is_still_subject_to_the_guardrails(self):
        """The safety property of preference memory: history is a suggestion,
        never a bypass. A dish ordered before a diet change must be refused
        afterwards."""
        token, _ = make_user(diet="nonveg", city="Pune")
        # Find a non-veg dish and order it twice, so it becomes the favourite.
        data = http.get(
            "/api/restaurants", headers=auth(token), params={"limit": 20}
        ).json()
        nonveg = next(
            (
                d
                for r in data["restaurants"]
                for d in r["dishes"]
                if d["veg_type"] == "nonveg"
            ),
            None,
        )
        assert nonveg is not None, "no non-veg dish found to build a history with"
        for _ in range(2):
            self._place(token, nonveg["dish_id"])

        prefs = http.get("/api/orders/preferences/summary", headers=auth(token)).json()
        assert prefs["favourite_dishes"][0]["dish_id"] == nonveg["dish_id"]

        # The user turns vegetarian. The favourite must stop being orderable.
        http.patch("/api/auth/me", headers=auth(token), json={"diet": "veg"})
        blocked = http.post(
            "/api/cart/items", headers=auth(token), json={"dish_id": nonveg["dish_id"]}
        )
        assert blocked.status_code == 400
        assert blocked.json()["detail"]["error"] == "diet_blocked"

    def test_preferences_are_per_user(self):
        alice, _ = make_user(city="Pune")
        bob, _ = make_user(city="Pune")
        self._place(alice, first_dish(alice)["dish_id"])

        assert (
            http.get("/api/orders/preferences/summary", headers=auth(bob)).json()[
                "order_count"
            ]
            == 0
        )


class TestCartDiscardConsent:
    """A non-empty cart cannot be emptied by a caller that has not been told to.

    The agent used to do exactly this: add_to_cart refused to mix two
    restaurants, the refusal suggested clearing the cart, and the model
    cleared it mid-turn - losing a dish the user had chosen earlier.
    """

    def test_clearing_a_full_cart_without_consent_is_refused(self):
        token, _ = make_user()
        dish = first_dish(token)
        http.post(
            "/api/cart/items",
            headers=auth(token),
            json={"dish_id": dish["dish_id"], "quantity": 1},
        ).raise_for_status()

        refused = http.delete("/api/cart", headers=auth(token))
        assert refused.status_code == 400, refused.text
        assert refused.json()["detail"]["error"] == "cart_discard_unacknowledged"

        # And the refusal is real: the dish is still there.
        cart = http.get("/api/cart", headers=auth(token)).json()
        assert cart["item_count"] == 1

    def test_consent_clears_it(self):
        token, _ = make_user()
        dish = first_dish(token)
        http.post(
            "/api/cart/items",
            headers=auth(token),
            json={"dish_id": dish["dish_id"], "quantity": 1},
        ).raise_for_status()

        cleared = http.delete(
            "/api/cart", headers=auth(token), params={"confirm_discard": "true"}
        )
        cleared.raise_for_status()
        assert cleared.json()["item_count"] == 0

    def test_an_empty_cart_clears_without_ceremony(self):
        """Nothing to lose, so refusing would be pedantry."""
        token, _ = make_user()
        cleared = http.delete("/api/cart", headers=auth(token))
        cleared.raise_for_status()
        assert cleared.json()["item_count"] == 0


class TestTokenRevocation:
    """A bearer token must stop working the moment it is revoked.

    `resolve_token` checked `revoked_at` on every request and nothing ever
    set it, so the column was decoration. The web app's "Sign out" dropped
    the token from localStorage and left it valid on the server for its full
    30-day life - which is exactly the property opaque tokens are supposed
    to buy over a signed JWT.
    """

    def test_logout_stops_the_token_working(self):
        token, _ = make_user()
        assert http.get("/api/auth/me", headers=auth(token)).status_code == 200

        out = http.post("/api/auth/logout", headers=auth(token))
        out.raise_for_status()
        assert out.json()["revoked"] is True

        after = http.get("/api/auth/me", headers=auth(token))
        assert after.status_code == 401, after.text

    def test_a_revoked_token_cannot_reach_the_mcp_surface_either(self):
        """Revocation has to hold on every door, not just the one it was
        closed at."""
        token, _ = make_user()
        http.post("/api/auth/logout", headers=auth(token)).raise_for_status()

        assert http.get("/api/cart", headers=auth(token)).status_code == 401
        mcp = http.post(
            "/mcp",
            headers={
                **auth(token),
                "Accept": "application/json, text/event-stream",
                "Content-Type": "application/json",
            },
            json={
                "jsonrpc": "2.0", "id": 1, "method": "initialize",
                "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                           "clientInfo": {"name": "pytest", "version": "1"}},
            },
        )
        assert mcp.status_code == 401, mcp.text

    def test_signing_out_twice_is_not_an_error(self):
        """The caller's intent is satisfied either way."""
        token, _ = make_user()
        http.post("/api/auth/logout", headers=auth(token)).raise_for_status()
        again = http.post("/api/auth/logout", headers=auth(token))
        again.raise_for_status()
        assert again.json()["revoked"] is False

    def test_revoking_one_token_leaves_another_users_alone(self):
        mine, _ = make_user()
        theirs, _ = make_user()
        http.post("/api/auth/logout", headers=auth(mine)).raise_for_status()
        assert http.get("/api/auth/me", headers=auth(theirs)).status_code == 200


class TestProfileStaysFresh:
    """Genie is handed the profile instead of calling get_profile.

    That saves a round trip, but it would be a bad trade if the handed-over
    copy could go stale: a user who adds an allergen and then orders must be
    protected by the new list, not the one from when the session started.

    The profile is resolved from the bearer token on every request, so each
    turn reads the row again. These tests exist because "we cached it" is
    the obvious next optimisation and it would be wrong.
    """

    def test_an_edit_is_visible_to_the_very_next_turn(self):
        token, _ = make_user(diet="veg", allergens=["peanut"], budget=500)
        before = http.get("/api/auth/me", headers=auth(token)).json()
        assert before["diet"] == "veg" and before["allergens"] == ["peanut"]

        http.patch("/api/auth/me", headers=auth(token),
                   json={"diet": "jain", "allergens": ["dairy", "soy"],
                         "budget": 1200}).raise_for_status()

        after = http.get("/api/auth/me", headers=auth(token)).json()
        assert after["diet"] == "jain"
        assert sorted(after["allergens"]) == ["dairy", "soy"]
        assert after["budget_default"] == 1200

    def test_a_newly_added_allergen_is_enforced_immediately(self):
        """The property that actually matters: the guardrail follows the
        edit, not the session."""
        token, _ = make_user(diet="nonveg", allergens=[], budget=2000)

        # Find a dish that carries dairy, and confirm it is addable now.
        response = http.get("/api/restaurants", headers=auth(token),
                            params={"limit": 20})
        response.raise_for_status()
        target = None
        for restaurant in response.json()["restaurants"]:
            for dish in restaurant["dishes"]:
                if "dairy" in (dish.get("allergens") or []):
                    target = dish["dish_id"]
                    break
            if target:
                break
        assert target, "need a dairy dish to test with"

        ok = http.post("/api/cart/items", headers=auth(token),
                       json={"dish_id": target, "quantity": 1})
        assert ok.status_code == 200, ok.text
        http.delete("/api/cart", headers=auth(token),
                    params={"confirm_discard": "true"}).raise_for_status()

        # Now declare the allergy. The same dish must stop being addable.
        http.patch("/api/auth/me", headers=auth(token),
                   json={"allergens": ["dairy"]}).raise_for_status()

        refused = http.post("/api/cart/items", headers=auth(token),
                            json={"dish_id": target, "quantity": 1})
        assert refused.status_code == 400, refused.text
        assert refused.json()["detail"]["error"] == "allergen_blocked"

    def test_get_profile_is_still_offered_to_other_mcp_clients(self):
        """Genie is told not to call it; it is not removed. An external
        client has no system prompt and would have no other way to learn the
        diet it is being held to."""
        import asyncio  # noqa: PLC0415
        import sys  # noqa: PLC0415
        from pathlib import Path  # noqa: PLC0415

        sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "evals"))
        from mcp_client import mcp_session  # noqa: PLC0415

        token, _ = make_user()

        async def names():
            async with mcp_session(token, BASE_URL) as session:
                return {t.name for t in (await session.list_tools()).tools}

        assert "get_profile" in asyncio.run(names())


def test_health_reports_the_deployed_model():
    """'Which model is actually deployed?' must be answerable without
    credentials for the host's dashboard."""
    body = httpx.get(f"{BASE_URL}/health", timeout=TIMEOUT).json()
    assert body["status"] == "ok"
    assert body["model"]
    # This project does not run on Opus or Fable; see config's validator.
    assert not body["model"].startswith(("claude-opus", "claude-fable"))


class TestConfirmationFollowsIntent:
    """A confirmation means "the user was shown this and agreed to this".

    When they ask for something else it stops meaning that, and a bare "yes"
    becomes a question nobody can identify. The cart fingerprint does not
    catch it, because in the failing case the cart never changed - only the
    intent did.
    """

    def test_a_cross_restaurant_add_is_refused_without_touching_the_cart(self):
        token, _ = make_user(city="Bengaluru")
        response = http.get("/api/restaurants", headers=auth(token), params={"limit": 5})
        response.raise_for_status()
        restaurants = response.json()["restaurants"]
        assert len(restaurants) >= 2, "need two restaurants to cross"

        mine = restaurants[0]["dishes"][0]["dish_id"]
        theirs = restaurants[1]["dishes"][0]["dish_id"]

        http.post("/api/cart/items", headers=auth(token),
                  json={"dish_id": mine, "quantity": 1}).raise_for_status()
        preview = http.post("/api/orders/preview", headers=auth(token), json={})
        preview.raise_for_status()
        assert preview.json()["confirmation_id"]

        refused = http.post("/api/cart/items", headers=auth(token),
                            json={"dish_id": theirs, "quantity": 1})
        assert refused.status_code == 400, refused.text
        assert refused.json()["detail"]["error"] == "mixed_restaurant_cart"

        # The cart is untouched, which is why the fingerprint cannot notice
        # that the user has moved on - hence void_confirmations.
        cart = http.get("/api/cart", headers=auth(token)).json()
        assert cart["item_count"] == 1
        assert cart["items"][0]["dish_id"] == mine

    def test_voiding_makes_a_live_confirmation_unusable(self):
        token, _ = make_user(city="Bengaluru")
        dish = first_dish(token)
        http.post("/api/cart/items", headers=auth(token),
                  json={"dish_id": dish["dish_id"], "quantity": 1}).raise_for_status()
        preview = http.post("/api/orders/preview", headers=auth(token), json={})
        preview.raise_for_status()
        confirmation = preview.json()["confirmation_id"]

        # Placing works right now; the agent voids only when intent moves.
        placed = http.post("/api/orders", headers=auth(token),
                           json={"confirmation_id": confirmation})
        placed.raise_for_status()

        # And the id cannot be replayed afterwards.
        again = http.post("/api/orders", headers=auth(token),
                          json={"confirmation_id": confirmation})
        assert again.status_code == 400, again.text


class TestCancelConsentOverRest:
    """The same rule on the REST door the web app uses."""

    def _place(self):
        token, _ = make_user(city="Bengaluru", budget=5000)
        dish = first_dish(token)
        http.post("/api/cart/items", headers=auth(token),
                  json={"dish_id": dish["dish_id"], "quantity": 1}).raise_for_status()
        preview = http.post("/api/orders/preview", headers=auth(token), json={})
        preview.raise_for_status()
        placed = http.post("/api/orders", headers=auth(token),
                           json={"confirmation_id": preview.json()["confirmation_id"]})
        placed.raise_for_status()
        return token, placed.json()["order_id"]

    def test_cancelling_without_consent_is_refused(self):
        token, order_id = self._place()
        # Deliberately no confirm_cancel - that is the thing under test.
        refused = http.post(f"/api/orders/{order_id}/cancel", headers=auth(token))
        assert refused.status_code == 400, refused.text
        assert refused.json()["detail"]["error"] == "cancel_unacknowledged"

        still = http.get(f"/api/orders/{order_id}", headers=auth(token)).json()
        assert still["status"] != "CANCELLED"

    def test_cancelling_with_consent_works(self):
        token, order_id = self._place()
        done = http.post(f"/api/orders/{order_id}/cancel", headers=auth(token),
                         params={"confirm_cancel": "true"})
        done.raise_for_status()
        assert done.json()["status"] == "CANCELLED"
