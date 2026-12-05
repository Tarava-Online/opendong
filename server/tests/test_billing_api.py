"""The billing routes (ADR-0011, DONG-105): products, intents, binding a purchase, refresh and
entitlements, against the test database and a fake Bazaar transport (no network).

The tests that look at the database while Bazaar is being called use the system view
``pg_stat_activity``: while the fake transport answers, no backend of the application role may
have a transaction open (``xact_start`` not null), because the writing functions lock the user's
row and would stall a token refresh or a profile edit."""

import hashlib
import logging
import uuid
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from sqlalchemy import text

from app.billing.bazaar import BazaarClient
from app.billing.service import MAX_REFRESH_ROWS
from app.db import user_session
from tests.billing_helpers import API_TOKEN, FakeBazaar, Shop, later
from tests.conftest import DbEnv, wipe
from tests.groups_helpers import error

OPEN_TRANSACTIONS = (
    "SELECT count(*) FROM pg_stat_activity WHERE usename = 'opendong_app' "
    "AND datname = current_database() AND xact_start IS NOT NULL AND pid <> pg_backend_pid()"
)
SECRET_TOKEN = "SECRET-purchase-token-4f9a1c"


@pytest.fixture(autouse=True)
async def clean_billing(db_env: DbEnv):
    """Billing rows never stay behind: the downgrade of 0019 refuses while a purchase exists."""
    yield
    await wipe(
        db_env.admin_url,
        "TRUNCATE billing_intents, billing_purchase_tokens, billing_purchases, entitlement_grants",
    )


@pytest.fixture
async def make_shop(make_api, tmp_path):
    async def factory(*, configured: bool = True, **settings) -> Shop:
        bazaar = FakeBazaar()
        if configured:
            token_file = tmp_path / "bazaar-api-token"
            token_file.write_text(API_TOKEN)
            settings["bazaar_api_token_file"] = token_file
        api = await make_api(**settings)
        shop = Shop(api, bazaar)
        shop.created_lazily = api.app.state.billing.client is None
        if configured:
            use_active = settings.get("bazaar_use_active_subscriptions", False)
            api.app.state.billing.client = bazaar.client(use_active_subscriptions=use_active)
        return shop

    return factory


@pytest.fixture
async def shop(make_shop) -> Shop:
    return await make_shop()


async def count(shop: Shop, table: str, where: str = "true") -> int:
    ((n,),) = await shop.sql(f"SELECT count(*) FROM {table} WHERE {where}")  # noqa: S608  # nosec B608
    return n


def expect_inactive(entitlements: dict) -> None:
    assert entitlements["chat"] == {"active": False, "source": None}
    assert entitlements["media"]["active"] is False
    assert entitlements["media"]["source"] is None


# ---------------------------------------------------------------- products, auth, validation
async def test_products_list_the_skus_without_prices(shop: Shop) -> None:
    alice = await shop.user()
    r = await alice.get("/v1/billing/products")
    assert r.status_code == 200
    body = r.json()
    assert body["configured"] is True
    assert body["enforced"] is False
    assert {(p["sku"], p["kind"], p["period_days"]) for p in body["products"]} == {
        ("chat_unlock", "chat", None),
        ("media_30d", "media", 30),
        ("media_90d", "media", 90),
        ("media_180d", "media", 180),
        ("media_365d", "media", 365),
    }
    assert all(set(p) == {"sku", "kind", "period_days"} for p in body["products"])


async def test_every_route_needs_the_signed_in_user(shop: Shop) -> None:
    client = shop.api.client
    for method, path in (
        ("GET", "/v1/billing/products"),
        ("GET", "/v1/billing/entitlements"),
        ("POST", "/v1/billing/intents"),
        ("POST", "/v1/billing/purchases"),
        ("POST", "/v1/billing/refresh"),
    ):
        r = await client.request(method, path, json={} if method == "POST" else None)
        assert (r.status_code, r.json()["error"]) == (401, "unauthenticated"), path


async def test_unknown_sku_is_422_and_bazaar_is_not_asked(shop: Shop) -> None:
    alice = await shop.user()
    r = await alice.post("/v1/billing/intents", {"sku": "gold"})
    assert error(r) == (422, "unknown_sku")
    r = await shop.buy(alice, "gold", "token", "payload")
    assert error(r) == (422, "unknown_sku")
    assert shop.bazaar.calls == []


@pytest.mark.parametrize(
    "body",
    [
        {"sku": "chat_unlock", "purchase_token": "", "payload": "p"},
        {"sku": "chat_unlock", "purchase_token": "t" * 1025, "payload": "p"},
        {"sku": "chat_unlock", "purchase_token": "t", "payload": ""},
        {"sku": "chat_unlock", "purchase_token": "t"},
        {"sku": "chat_unlock", "purchase_token": "t", "payload": "p", "kind": "media"},
        {"sku": "", "purchase_token": "t", "payload": "p"},
    ],
)
async def test_a_malformed_purchase_body_is_422_and_never_echoed(shop: Shop, body: dict) -> None:
    alice = await shop.user()
    r = await alice.post("/v1/billing/purchases", body)
    assert r.status_code == 422
    assert "t" * 1025 not in r.text
    assert shop.bazaar.calls == []


# ---------------------------------------------------------------- intents
async def test_an_intent_is_shown_once_and_only_its_hash_is_stored(shop: Shop) -> None:
    alice = await shop.user()
    r = await alice.post("/v1/billing/intents", {"sku": "media_90d"})
    assert r.status_code == 201
    body = r.json()
    assert set(body) == {"payload", "expires_at"}
    assert len(body["payload"]) >= 43  # 32 random bytes, urlsafe
    ((stored, sku, user_id),) = await shop.sql(
        "SELECT payload_hash, sku, user_id FROM billing_intents"
    )
    assert bytes(stored) == hashlib.sha256(body["payload"].encode()).digest()
    assert sku == "media_90d"
    assert str(user_id) == alice.id
    expires = datetime.fromisoformat(body["expires_at"])
    assert timedelta(minutes=14) < expires - datetime.now(UTC) <= timedelta(minutes=15)
    other = (await alice.post("/v1/billing/intents", {"sku": "media_90d"})).json()["payload"]
    assert other != body["payload"]
    # The payload is not in the database in any other form.
    assert await count(shop, "billing_intents", f"payload_hash = '\\x{'00' * 32}'") == 0


async def test_intents_are_limited_to_ten_an_hour_and_nothing_else(shop: Shop) -> None:
    alice, bob = await shop.user(), await shop.user()
    for _ in range(10):
        assert (await alice.post("/v1/billing/intents", {"sku": "chat_unlock"})).status_code == 201
    r = await alice.post("/v1/billing/intents", {"sku": "chat_unlock"})
    assert error(r) == (429, "rate_limited")
    assert int(r.headers["Retry-After"]) >= 1
    # Per account: another account is not affected, and open intents are never capped.
    assert (await bob.post("/v1/billing/intents", {"sku": "chat_unlock"})).status_code == 201
    assert await count(shop, "billing_intents") == 11


# ---------------------------------------------------------------- one-time purchase
async def test_a_chat_purchase_gives_the_entitlement(shop: Shop) -> None:
    alice = await shop.user()
    r = await shop.pay_chat(alice, SECRET_TOKEN)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["enforced"] is False
    assert body["chat"] == {"active": True, "source": "purchase"}
    assert body["media"]["active"] is False
    assert SECRET_TOKEN not in r.text
    ((sku, kind, token, valid_until, state),) = await shop.sql(
        "SELECT sku, kind, purchase_token, valid_until, state FROM billing_purchases"
    )
    assert (sku, kind, token, valid_until, state) == (
        "chat_unlock",
        "chat",
        SECRET_TOKEN,
        None,
        "active",
    )
    assert shop.bazaar.calls == [("validate_inapp", SECRET_TOKEN)]
    assert shop.bazaar.api_tokens == {API_TOKEN}
    assert await shop.entitlements(alice) == body


async def test_a_wrong_developer_payload_is_refused_and_nothing_is_stored(shop: Shop) -> None:
    alice = await shop.user()
    payload = await shop.intent(alice)
    for sent in ("another-payload", None):
        shop.bazaar.chat("t1", sent)
        r = await shop.buy(alice, "chat_unlock", "t1", payload)
        assert error(r) == (422, "purchase_not_valid")
    assert await count(shop, "billing_purchases") == 0
    expect_inactive(await shop.entitlements(alice))


async def test_a_purchase_that_is_not_a_normal_one_is_refused(shop: Shop) -> None:
    alice = await shop.user()
    payload = await shop.intent(alice)
    shop.bazaar.chat("t1", payload, state=1)
    assert error(await shop.buy(alice, "chat_unlock", "t1", payload)) == (422, "purchase_not_valid")
    shop.bazaar.chat("t2", payload, state=7)
    assert error(await shop.buy(alice, "chat_unlock", "t2", payload)) == (422, "purchase_not_valid")
    assert error(await shop.buy(alice, "chat_unlock", "unknown", payload)) == (
        422,
        "purchase_not_valid",
    )
    assert await count(shop, "billing_purchases") == 0


async def test_an_intent_of_another_sku_or_account_is_403_before_bazaar_is_asked(
    shop: Shop,
) -> None:
    alice, bob = await shop.user(), await shop.user()
    media_payload = await shop.intent(alice, "media_30d")
    shop.bazaar.chat("t1", media_payload)
    # Another SKU.
    assert error(await shop.buy(alice, "chat_unlock", "t1", media_payload)) == (
        403,
        "unknown_intent",
    )
    # Another account's payload.
    chat_payload = await shop.intent(alice, "chat_unlock")
    shop.bazaar.chat("t2", chat_payload)
    assert error(await shop.buy(bob, "chat_unlock", "t2", chat_payload)) == (403, "unknown_intent")
    # A payload nobody issued.
    assert error(await shop.buy(alice, "chat_unlock", "t2", "made-up")) == (403, "unknown_intent")
    assert shop.bazaar.calls == []
    assert await count(shop, "billing_purchases") == 0


async def test_a_restore_with_a_used_and_expired_intent_works(shop: Shop) -> None:
    alice = await shop.user()
    payload = await shop.intent(alice)
    await shop.sql(
        "UPDATE billing_intents SET created_at = now() - interval '3 hours', "
        "expires_at = now() - interval '2 hours', used_at = now() - interval '2 hours'"
    )
    shop.bazaar.chat("t1", payload)
    r = await shop.buy(alice, "chat_unlock", "t1", payload)
    assert r.status_code == 200, r.text
    assert r.json()["chat"] == {"active": True, "source": "purchase"}


async def test_the_same_token_twice_by_the_same_account_is_idempotent(shop: Shop) -> None:
    alice = await shop.user()
    payload = await shop.intent(alice)
    shop.bazaar.chat("t1", payload)
    first = await shop.buy(alice, "chat_unlock", "t1", payload)
    second = await shop.buy(alice, "chat_unlock", "t1", payload)
    assert (first.status_code, second.status_code) == (200, 200)
    assert second.json() == first.json()
    assert await count(shop, "billing_purchases") == 1


async def test_a_token_of_another_account_is_409(shop: Shop) -> None:
    alice, bob = await shop.user(), await shop.user()
    assert (await shop.pay_media(alice, "sub-token", linked="first-token")).status_code == 200
    # The same token, and a subscription token of the same family (no developer payload exists
    # for a subscription: the binding is the protection).
    for token in ("sub-token", "first-token"):
        payload = await shop.intent(bob, "media_30d")
        shop.bazaar.sub("media_30d", token, later(days=30), linked="first-token")
        r = await shop.buy(bob, "media_30d", token, payload)
        assert error(r) == (409, "purchase_bound_to_another_account")
        assert "sub-token" not in r.text
        assert "first-token" not in r.text
    expect_inactive(await shop.entitlements(bob))
    assert (await shop.entitlements(alice))["media"]["active"] is True
    assert await count(shop, "billing_purchases") == 1


async def test_a_one_time_token_of_another_account_is_409(shop: Shop) -> None:
    alice, bob = await shop.user(), await shop.user()
    assert (await shop.pay_chat(alice, "t1")).status_code == 200
    # Bazaar returns the payload that Bob sends: only a forged state reaches the binding.
    payload = await shop.intent(bob)
    shop.bazaar.chat("t1", payload)
    assert error(await shop.buy(bob, "chat_unlock", "t1", payload)) == (
        409,
        "purchase_bound_to_another_account",
    )
    assert await count(shop, "billing_purchases") == 1


async def test_a_refunded_purchase_is_refused(shop: Shop) -> None:
    alice = await shop.user()
    payload = await shop.intent(alice)
    shop.bazaar.chat("t1", payload, state=1)
    assert error(await shop.buy(alice, "chat_unlock", "t1", payload)) == (422, "purchase_not_valid")
    expect_inactive(await shop.entitlements(alice))


# ---------------------------------------------------------------- Bazaar failures
async def test_bazaar_down_is_503_with_retry_after_and_nothing_is_stored(shop: Shop) -> None:
    alice = await shop.user()
    payload = await shop.intent(alice)
    shop.bazaar.chat("t1", payload)
    shop.bazaar.down = True
    r = await shop.buy(alice, "chat_unlock", "t1", payload)
    assert error(r) == (503, "billing_unavailable")
    assert r.headers["Retry-After"] == "60"
    assert await count(shop, "billing_purchases") == 0
    # Nothing is lost: the same call works when Bazaar is back.
    shop.bazaar.down = False
    r = await shop.buy(alice, "chat_unlock", "t1", payload)
    assert r.status_code == 200
    assert r.json()["chat"]["active"] is True


@pytest.mark.parametrize("status", [500, 429, 408])
async def test_bazaar_errors_that_may_pass_are_503(shop: Shop, status: int) -> None:
    alice = await shop.user()
    payload = await shop.intent(alice)
    shop.bazaar.chat("t1", payload)
    shop.bazaar.status = status
    r = await shop.buy(alice, "chat_unlock", "t1", payload)
    assert error(r) == (503, "billing_unavailable")
    assert r.headers["Retry-After"] == "60"


@pytest.mark.parametrize("status", [401, 403])
@pytest.mark.parametrize("sku", ["chat_unlock", "media_30d"])
async def test_our_own_bad_api_token_is_503_never_a_refused_purchase(
    shop: Shop, caplog: pytest.LogCaptureFixture, status: int, sku: str
) -> None:
    alice = await shop.user()
    payload = await shop.intent(alice, sku)
    shop.bazaar.chat("t1", payload)
    shop.bazaar.sub("media_30d", "t1", later(days=30))
    shop.bazaar.status = status
    with caplog.at_level(logging.INFO):
        r = await shop.buy(alice, sku, "t1", payload)
    assert error(r) == (503, "billing_unavailable")
    assert "Retry-After" not in r.headers  # trying again does not help until the operator acts
    assert await count(shop, "billing_purchases") == 0
    errors = [
        rec for rec in caplog.records if rec.levelno >= logging.ERROR and "API token" in rec.message
    ]
    assert len(errors) == 1
    assert API_TOKEN not in caplog.text


async def test_unconfigured_billing_sells_nothing(make_shop) -> None:
    shop = await make_shop(configured=False)
    alice = await shop.user()
    body = (await alice.get("/v1/billing/products")).json()
    assert body["configured"] is False
    assert len(body["products"]) == 5
    assert error(await alice.post("/v1/billing/intents", {"sku": "chat_unlock"})) == (
        503,
        "billing_unavailable",
    )
    assert error(await shop.buy(alice, "chat_unlock", "t1", "payload")) == (
        503,
        "billing_unavailable",
    )
    # Reading and refreshing work: the state is what it is.
    assert (await alice.post("/v1/billing/refresh")).status_code == 200
    expect_inactive(await shop.entitlements(alice))
    assert shop.bazaar.calls == []


async def test_the_bazaar_client_is_created_on_first_use_from_the_settings(shop: Shop) -> None:
    assert shop.created_lazily is True
    shop.billing.client = None
    client = shop.billing._bazaar()  # no call is made: only the client is built
    assert isinstance(client, BazaarClient)
    assert shop.billing._bazaar() is client
    await shop.billing.aclose()


# ---------------------------------------------------------------- subscriptions
async def test_a_subscription_binds_with_its_end_and_linked_token(shop: Shop) -> None:
    alice = await shop.user()
    until = later(days=30)
    r = await shop.pay_media(alice, "renewal-token", until=until, linked="first-token")
    assert r.status_code == 200, r.text
    media = r.json()["media"]
    assert media["active"] is True
    assert media["source"] == "purchase"
    assert media["ends_in_days"] == 30
    assert abs(datetime.fromisoformat(media["valid_until"]) - until) < timedelta(seconds=1)
    assert r.json()["chat"]["active"] is False
    ((sku, kind, token, linked, valid_until),) = await shop.sql(
        "SELECT sku, kind, purchase_token, linked_token, valid_until FROM billing_purchases"
    )
    assert (sku, kind, token, linked) == ("media_30d", "media", "renewal-token", "first-token")
    assert abs(valid_until - until) < timedelta(seconds=1)
    assert shop.bazaar.calls == [("get_subscription", "renewal-token")]
    assert "renewal-token" not in r.text
    assert "first-token" not in r.text


async def test_a_token_bazaar_does_not_know_is_422_not_found(shop: Shop) -> None:
    alice = await shop.user()
    payload = await shop.intent(alice, "media_30d")
    r = await shop.buy(alice, "media_30d", "renewal-only", payload)
    assert error(r) == (422, "purchase_not_found")
    assert await count(shop, "billing_purchases") == 0
    assert shop.bazaar.count("get_active_subscriptions") == 0  # the flag is off


async def test_the_active_subscriptions_fallback_is_used_only_when_enabled(make_shop) -> None:
    shop = await make_shop(bazaar_use_active_subscriptions=True)
    alice = await shop.user()
    payload = await shop.intent(alice, "media_90d")
    # The initial-token call is rejected; the fallback knows the token, but for another SKU.
    shop.bazaar.active_for("renewal", "media_30d", later(days=30))
    r = await shop.buy(alice, "media_90d", "renewal", payload)
    assert error(r) == (422, "purchase_not_found")
    assert await count(shop, "billing_purchases") == 0
    # ... and now for the right one.
    shop.bazaar.active_for("renewal", "media_90d", later(days=90), linked="first")
    r = await shop.buy(alice, "media_90d", "renewal", payload)
    assert r.status_code == 200, r.text
    assert r.json()["media"]["ends_in_days"] == 90
    assert shop.bazaar.count("get_active_subscriptions") == 2
    ((linked,),) = await shop.sql("SELECT linked_token FROM billing_purchases")
    assert linked == "first"


async def test_the_fallback_failing_is_503_and_a_bad_api_token_there_too(make_shop) -> None:
    shop = await make_shop(bazaar_use_active_subscriptions=True)
    alice = await shop.user()
    payload = await shop.intent(alice, "media_30d")
    shop.bazaar.active_for("renewal", "media_30d", later(days=30))
    original = shop.bazaar.transport.handle_async_request

    async def active_subscriptions_denied(request: httpx.Request) -> httpx.Response:
        if "active-subscriptions" in request.url.path:
            return httpx.Response(401, json={"error": "denied"})
        return await original(request)

    shop.billing.client._transport = httpx.MockTransport(active_subscriptions_denied)
    assert error(await shop.buy(alice, "media_30d", "renewal", payload)) == (
        503,
        "billing_unavailable",
    )
    assert await count(shop, "billing_purchases") == 0


# ---------------------------------------------------------------- no transaction across Bazaar
async def open_transactions(shop: Shop) -> int:
    ((n,),) = await shop.sql(OPEN_TRANSACTIONS)
    return n


async def test_the_probe_sees_an_open_transaction(shop: Shop) -> None:
    """A control for the two tests below: the probe is not blind."""
    alice = await shop.user()
    assert await open_transactions(shop) == 0
    async with user_session(
        uuid.UUID(alice.id), sessionmaker=shop.api.app.state.sessionmaker
    ) as session:
        await session.execute(text("SELECT 1"))
        assert await open_transactions(shop) == 1
    assert await open_transactions(shop) == 0


async def test_no_database_transaction_is_open_while_purchases_calls_bazaar(shop: Shop) -> None:
    alice = await shop.user()
    seen: list[int] = []

    async def probe() -> None:
        seen.append(await open_transactions(shop))

    shop.bazaar.before = probe
    assert (await shop.pay_chat(alice, "t1")).status_code == 200
    assert (await shop.pay_media(alice, "m1")).status_code == 200
    assert len(seen) == 2
    assert seen == [0, 0]


async def test_no_database_transaction_is_open_while_refresh_calls_bazaar(shop: Shop) -> None:
    alice = await shop.user()
    assert (await shop.pay_chat(alice, "t1")).status_code == 200
    assert (await shop.pay_media(alice, "m1", until=later(hours=6))).status_code == 200
    await shop.sql("UPDATE billing_purchases SET checked_at = now() - interval '2 days'")
    shop.bazaar.sub("media_30d", "m1", later(days=30))
    seen: list[int] = []

    async def probe() -> None:
        seen.append(await open_transactions(shop))

    shop.bazaar.before = probe
    r = await alice.post("/v1/billing/refresh")
    assert r.status_code == 200
    assert len(seen) == 2  # both rows were due
    assert seen == [0, 0]


# ---------------------------------------------------------------- refresh
async def test_refresh_updates_the_end_of_a_subscription_with_the_first_token(shop: Shop) -> None:
    alice = await shop.user()
    await shop.pay_media(alice, "renewal", until=later(hours=12), linked="first")
    assert (await shop.entitlements(alice))["media"]["ends_in_days"] == 1
    shop.bazaar.calls.clear()
    shop.bazaar.sub("media_30d", "first", later(days=30))
    r = await alice.post("/v1/billing/refresh")
    assert r.status_code == 200
    assert r.json()["media"]["ends_in_days"] == 30
    assert shop.bazaar.calls == [("get_subscription", "first")]  # never the renewal token
    # Not due any more.
    shop.bazaar.calls.clear()
    assert (await alice.post("/v1/billing/refresh")).status_code == 200
    assert shop.bazaar.calls == []


async def test_refresh_keeps_the_last_state_when_bazaar_fails(shop: Shop) -> None:
    alice = await shop.user()
    await shop.pay_chat(alice, "t1")
    await shop.pay_media(alice, "m1", until=later(hours=12))
    await shop.sql("UPDATE billing_purchases SET checked_at = now() - interval '2 days'")
    before = await shop.sql("SELECT id, valid_until, state, checked_at FROM billing_purchases")
    shop.bazaar.down = True
    start = shop.bazaar.attempts
    r = await alice.post("/v1/billing/refresh")
    assert r.status_code == 200
    assert r.json()["chat"]["active"] is True
    assert r.json()["media"]["active"] is True
    # The first outage ends the round: the rest would wait for the same timeout.
    assert shop.bazaar.attempts == start + 1
    assert sorted(
        await shop.sql("SELECT id, valid_until, state, checked_at FROM billing_purchases")
    ) == sorted(before)


async def test_a_subscription_never_extends_past_its_end_when_bazaar_fails(shop: Shop) -> None:
    alice = await shop.user()
    await shop.pay_media(alice, "m1", until=later(hours=12))
    await shop.sql("UPDATE billing_purchases SET valid_until = now() - interval '1 hour'")
    shop.bazaar.down = True
    r = await alice.post("/v1/billing/refresh")
    assert r.status_code == 200
    media = r.json()["media"]
    assert media["active"] is False
    assert media["source"] is None
    assert media["valid_until"] is not None  # when it ended
    assert media["ends_in_days"] is None


@pytest.mark.parametrize("status", [401, 403])
async def test_refresh_with_a_bad_api_token_changes_nothing_and_stops(
    shop: Shop, status: int
) -> None:
    alice = await shop.user()
    for i in range(3):
        await shop.pay_media(alice, f"m{i}", until=later(hours=12))
    shop.bazaar.status = status
    shop.bazaar.calls.clear()
    r = await alice.post("/v1/billing/refresh")
    assert r.status_code == 200
    assert r.json()["media"]["active"] is True
    assert len(shop.bazaar.calls) == 1


async def test_refresh_leaves_a_row_unchanged_when_bazaar_does_not_know_the_token(
    shop: Shop,
) -> None:
    alice = await shop.user()
    await shop.pay_media(alice, "m1", until=later(hours=12))
    await shop.pay_media(alice, "m2", until=later(hours=12))
    before = await shop.sql("SELECT purchase_token, valid_until FROM billing_purchases")
    del shop.bazaar.subs[("media_30d", "m1")]
    shop.bazaar.sub("media_30d", "m2", later(days=30))
    r = await alice.post("/v1/billing/refresh")
    assert r.status_code == 200
    after = dict(await shop.sql("SELECT purchase_token, valid_until FROM billing_purchases"))
    assert after["m1"] == dict(before)["m1"]
    assert after["m2"] > dict(before)["m2"] + timedelta(days=29)


async def test_refresh_marks_a_refunded_one_time_purchase(shop: Shop) -> None:
    alice = await shop.user()
    await shop.pay_chat(alice, "t1")
    assert (await alice.post("/v1/billing/refresh")).json()["chat"]["active"] is True
    assert shop.bazaar.count("validate_inapp") == 1  # checked a minute ago: not due
    await shop.sql("UPDATE billing_purchases SET checked_at = now() - interval '25 hours'")
    shop.bazaar.chat("t1", "whatever", state=1)
    r = await alice.post("/v1/billing/refresh")
    assert r.status_code == 200
    assert r.json()["chat"] == {"active": False, "source": None}
    ((state,),) = await shop.sql("SELECT state FROM billing_purchases")
    assert state == "refunded"
    # A refund is final: it is not asked about again, and it cannot be undone by Bazaar.
    shop.bazaar.chat("t1", "whatever", state=0)
    await shop.sql("UPDATE billing_purchases SET checked_at = now() - interval '25 hours'")
    assert (await alice.post("/v1/billing/refresh")).json()["chat"]["active"] is False


async def test_a_normal_one_time_purchase_is_checked_again_after_a_day(shop: Shop) -> None:
    alice = await shop.user()
    await shop.pay_chat(alice, "t1")
    await shop.sql("UPDATE billing_purchases SET checked_at = now() - interval '25 hours'")
    assert (await alice.post("/v1/billing/refresh")).json()["chat"]["active"] is True
    ((checked,),) = await shop.sql("SELECT checked_at FROM billing_purchases")
    assert datetime.now(UTC) - checked < timedelta(minutes=1)


async def test_refresh_asks_bazaar_about_at_most_five_rows(shop: Shop) -> None:
    alice = await shop.user()
    for i in range(7):
        assert (await shop.pay_media(alice, f"m{i}", until=later(hours=12))).status_code == 200
    shop.bazaar.calls.clear()
    r = await alice.post("/v1/billing/refresh")
    assert r.status_code == 200
    assert len(shop.bazaar.calls) == MAX_REFRESH_ROWS == 5
    # The five oldest are extended; the next call takes the other two.
    for i in range(7):
        shop.bazaar.sub("media_30d", f"m{i}", later(days=30))
    shop.bazaar.calls.clear()
    await alice.post("/v1/billing/refresh")
    assert len(shop.bazaar.calls) == 5
    shop.bazaar.calls.clear()
    await alice.post("/v1/billing/refresh")
    assert {token for _, token in shop.bazaar.calls} == {"m5", "m6"}


async def test_refresh_is_limited_to_six_an_hour_with_the_usual_body(shop: Shop) -> None:
    alice, bob = await shop.user(), await shop.user()
    for _ in range(6):
        assert (await alice.post("/v1/billing/refresh")).status_code == 200
    r = await alice.post("/v1/billing/refresh")
    assert error(r) == (429, "rate_limited")
    assert int(r.headers["Retry-After"]) >= 1
    assert (await bob.post("/v1/billing/refresh")).status_code == 200


# ---------------------------------------------------------------- entitlements
async def test_a_new_account_holds_nothing(shop: Shop) -> None:
    alice = await shop.user()
    body = await shop.entitlements(alice)
    assert body == {
        "enforced": False,
        "chat": {"active": False, "source": None},
        "media": {"active": False, "valid_until": None, "source": None, "ends_in_days": None},
    }


async def test_entitlements_tell_purchases_from_grants(shop: Shop) -> None:
    alice = await shop.user()
    await shop.sql(
        "INSERT INTO entitlement_grants (kind, user_id, reason, granted_by) "
        "VALUES ('chat', :u, 'team', 'cli:test'), ('media', :u, 'team', 'cli:test')",
        u=uuid.UUID(alice.id),
    )
    body = await shop.entitlements(alice)
    assert body["chat"] == {"active": True, "source": "grant"}
    assert body["media"] == {
        "active": True,
        "valid_until": None,
        "source": "grant",
        "ends_in_days": None,
    }
    # A purchase on top: the purchase is named.
    await shop.pay_chat(alice)
    await shop.pay_media(alice, until=later(days=10))
    body = await shop.entitlements(alice)
    assert body["chat"]["source"] == "purchase"
    assert body["media"]["source"] == "purchase"
    assert body["media"]["ends_in_days"] == 10


async def test_an_ended_subscription_reports_when_it_ended(shop: Shop) -> None:
    alice = await shop.user()
    await shop.pay_media(alice, until=later(days=10))
    await shop.sql("UPDATE billing_purchases SET valid_until = now() - interval '3 days'")
    media = (await shop.entitlements(alice))["media"]
    assert media["active"] is False
    assert media["source"] is None
    assert media["ends_in_days"] is None
    assert datetime.fromisoformat(media["valid_until"]) < datetime.now(UTC)


async def test_the_flag_changes_only_the_report_not_the_state(make_shop) -> None:
    shop = await make_shop(entitlement_enforced=True)
    alice = await shop.user()
    assert (await alice.get("/v1/billing/products")).json()["enforced"] is True
    assert (await shop.entitlements(alice))["enforced"] is True
    await shop.pay_chat(alice)
    body = await shop.entitlements(alice)
    assert body["enforced"] is True
    assert body["chat"]["active"] is True


async def test_entitlement_active_for_passes_every_check_when_not_enforced(shop: Shop) -> None:
    alice = await shop.user()
    alice_id = uuid.UUID(alice.id)
    # Off: every check passes, with no purchase.
    assert await shop.billing.entitlement_active_for(alice_id, "chat") is True
    assert await shop.billing.entitlement_active_for(alice_id, "media") is True
    # ... and without asking the database: a session that would fail is never used.
    assert await shop.billing.entitlement_active_for(object(), "chat") is True  # type: ignore[arg-type]
    with pytest.raises(ValueError):  # noqa: PT011
        await shop.billing.entitlement_active_for(alice_id, "gold")
    # The report still tells the truth.
    expect_inactive(await shop.entitlements(alice))


async def test_entitlement_active_for_answers_from_the_database_when_enforced(make_shop) -> None:
    shop = await make_shop(entitlement_enforced=True)
    alice, bob = await shop.user(), await shop.user()
    service = shop.billing
    alice_id, bob_id = uuid.UUID(alice.id), uuid.UUID(bob.id)
    assert await service.entitlement_active_for(alice_id, "chat") is False
    await shop.pay_chat(alice)
    assert await service.entitlement_active_for(alice_id, "chat") is True
    assert await service.entitlement_active_for(alice_id, "media") is False
    assert await service.entitlement_active_for(bob_id, "chat") is False
    # With a session: the caller's own account by default, another account when named (the
    # organizer of an event is asked about from a member's session).
    sessionmaker = shop.api.app.state.sessionmaker
    async with user_session(bob_id, sessionmaker=sessionmaker) as session:
        assert await service.entitlement_active_for(session, "chat") is False
        assert await service.entitlement_active_for(session, "chat", alice_id) is True
        assert await service.entitlement_active_for(session, "media", alice_id) is False


# ---------------------------------------------------------------- two accounts
async def test_one_account_never_sees_or_acts_on_the_purchases_of_another(shop: Shop) -> None:
    alice, bob = await shop.user(), await shop.user()
    await shop.pay_chat(alice, "alice-chat")
    await shop.pay_media(alice, "alice-media", until=later(hours=12))
    expect_inactive(await shop.entitlements(bob))
    assert (await shop.entitlements(alice))["chat"]["active"] is True
    # Bob's refresh does not touch Alice's rows (nor ask Bazaar about them).
    before = await shop.sql("SELECT id, valid_until, checked_at FROM billing_purchases")
    shop.bazaar.calls.clear()
    shop.bazaar.sub("media_30d", "alice-media", later(days=30))
    r = await bob.post("/v1/billing/refresh")
    assert r.status_code == 200
    assert shop.bazaar.calls == []
    assert await shop.sql("SELECT id, valid_until, checked_at FROM billing_purchases") == before
    # Bob cannot use Alice's intent, nor her tokens.
    payload = await shop.intent(alice, "chat_unlock")
    shop.bazaar.chat("alice-chat", payload)
    assert error(await shop.buy(bob, "chat_unlock", "alice-chat", payload)) == (
        403,
        "unknown_intent",
    )
    own = await shop.intent(bob, "media_30d")
    assert error(await shop.buy(bob, "media_30d", "alice-media", own)) == (
        409,
        "purchase_bound_to_another_account",
    )
    expect_inactive(await shop.entitlements(bob))
    assert await count(shop, "billing_purchases", f"user_id = '{bob.id}'") == 0


async def test_a_deleted_and_created_again_account_gets_403_and_no_bypass(shop: Shop) -> None:
    """ADR-0011, decided: the deletion removes the intents, so the restore of the new account
    is refused with 403 even though Bazaar says the token is paid and nobody holds it. The
    operator fixes it with a CLI grant."""
    alice = await shop.user()
    payload = await shop.intent(alice)
    shop.bazaar.chat("t1", payload)
    assert (await shop.buy(alice, "chat_unlock", "t1", payload)).status_code == 200
    assert (await alice.delete_account()).status_code == 204
    assert await count(shop, "billing_purchases") == 0
    assert await count(shop, "billing_intents") == 0
    again = await shop.users.new(phone=alice.phone)
    r = await shop.buy(again, "chat_unlock", "t1", payload)
    assert error(r) == (403, "unknown_intent")
    assert await count(shop, "billing_purchases") == 0
    expect_inactive(await shop.entitlements(again))


# ---------------------------------------------------------------- secrets
async def test_no_secret_reaches_a_log_a_response_or_the_database_in_the_clear(
    shop: Shop, caplog: pytest.LogCaptureFixture
) -> None:
    alice, bob = await shop.user(), await shop.user()
    texts: list[str] = []
    payloads: list[str] = []
    tokens = ["SECRET-chat-token-1", "SECRET-sub-token-2", "SECRET-linked-3", "SECRET-other-4"]
    with caplog.at_level(logging.DEBUG):

        async def flow() -> None:
            payload = await shop.intent(alice)
            payloads.append(payload)
            shop.bazaar.chat(tokens[0], payload)
            for r in (
                await shop.buy(alice, "chat_unlock", tokens[0], payload),  # 200
                await shop.buy(alice, "chat_unlock", tokens[0], payload),  # 200 again
                await shop.buy(alice, "chat_unlock", tokens[3], payload),  # 422: not valid
                await shop.buy(alice, "chat_unlock", tokens[0], "made-up"),  # 403
                await shop.pay_media(alice, tokens[1], linked=tokens[2]),  # 200
                await shop.pay_media(bob, tokens[1], linked=tokens[2]),  # 409
                await alice.post("/v1/billing/refresh"),
                await bob.post("/v1/billing/refresh"),
                await alice.get("/v1/billing/entitlements"),
                await alice.get("/v1/billing/products"),
            ):
                texts.append(r.text)
            shop.bazaar.down = True
            p = await shop.intent(alice, "media_30d")
            payloads.append(p)
            texts.append((await shop.buy(alice, "media_30d", tokens[3], p)).text)  # 503
            shop.bazaar.down = False
            shop.bazaar.status = 401
            texts.append((await shop.buy(alice, "media_30d", tokens[3], p)).text)  # 503
            await shop.sql("UPDATE billing_purchases SET checked_at = now() - interval '2 days'")
            texts.append((await alice.post("/v1/billing/refresh")).text)

        await flow()
    assert caplog.records
    secrets_ = [
        *tokens,
        API_TOKEN,
        *payloads,
        *(hashlib.sha256(p.encode()).hexdigest() for p in payloads),
    ]
    for secret in secrets_:
        assert secret not in caplog.text
        assert all(secret not in body for body in texts)
    # The payload is shown by the intents route only (the helper reads it from there).
    assert all("purchase_token" not in body and "payload_hash" not in body for body in texts)
    stored = await shop.sql("SELECT payload_hash FROM billing_intents")
    assert all(len(bytes(h)) == 32 for (h,) in stored)
    assert {r.name for r in caplog.records} & {"opendong.billing"}


async def test_a_database_error_does_not_leak_the_token(
    shop: Shop, caplog: pytest.LogCaptureFixture
) -> None:
    """A bind refused by the database (here: the account is gone) answers with a fixed code."""
    alice = await shop.user()
    payload = await shop.intent(alice)
    shop.bazaar.chat(SECRET_TOKEN, payload)

    async def delete_during_bazaar_call() -> None:
        await shop.sql("UPDATE users SET deleted_at = now() WHERE id = :u", u=uuid.UUID(alice.id))

    shop.bazaar.before = delete_during_bazaar_call
    with caplog.at_level(logging.DEBUG):
        r = await shop.buy(alice, "chat_unlock", SECRET_TOKEN, payload)
    assert r.status_code == 401
    assert r.json() == {"error": "unauthenticated"}
    assert SECRET_TOKEN not in r.text
    assert SECRET_TOKEN not in caplog.text
