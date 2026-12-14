"""The billing routes (ADR-0011, DONG-105): products, intents, binding a purchase, refresh and
entitlements, against the test database and a fake Bazaar transport (no network).

The tests that look at the database while Bazaar is being called use the system view
``pg_stat_activity``: while the fake transport answers, no backend of the application role may
have a transaction open (``xact_start`` not null), because the writing functions lock the user's
row and would stall a token refresh or a profile edit."""

import asyncio
import hashlib
import logging
import uuid
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from sqlalchemy import text

from app.auth.setup import StartupConfigError
from app.billing.bazaar import BazaarClient
from app.billing.service import MAX_REFRESH_ROWS
from app.db import user_session
from tests.billing_helpers import API_TOKEN, FakeBazaar, Shop, later
from tests.conftest import DbEnv, set_enforcement, wipe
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
        "TRUNCATE event_chat_unlocks, billing_intents, billing_purchase_tokens, "
        "billing_purchases, entitlement_grants CASCADE",
    )


@pytest.fixture
async def make_shop(make_api, tmp_path, db_env: DbEnv):
    async def factory(*, configured: bool = True, enforced: bool = False, **settings) -> Shop:
        """``enforced`` flips the switch of the database (the owner CLI does the same row)
        before the app starts; make_api puts it back to off for the next test."""
        bazaar = FakeBazaar()
        if configured:
            token_file = tmp_path / "bazaar-api-token"
            token_file.write_text(API_TOKEN)
            settings["bazaar_api_token_file"] = token_file
        if enforced:
            await set_enforcement(db_env.admin_url, True)
        api = await make_api(**settings)
        api.app.state.billing.enforced_ttl = 0  # a flip shows at once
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


@pytest.fixture
async def active_shop(make_shop) -> Shop:
    """The unverified active-subscriptions endpoint is on: the only way to bind a renewal token
    (Bazaar's status API answers for the initial token only)."""
    return await make_shop(bazaar_use_active_subscriptions=True)


async def count(shop: Shop, table: str, where: str = "true") -> int:
    ((n,),) = await shop.sql(f"SELECT count(*) FROM {table} WHERE {where}")  # noqa: S608  # nosec B608
    return n


async def age(shop: Shop, interval: str = "2 hours") -> None:
    """Make every purchase look as if it was last checked ``interval`` ago (a fresh bind counts
    as a check, and a subscription is asked about at most once an hour)."""
    await shop.sql(f"UPDATE billing_purchases SET checked_at = now() - interval '{interval}'")  # noqa: S608  # nosec B608


async def recently_checked(shop: Shop, token: str) -> bool:
    ((checked,),) = await shop.sql(
        "SELECT checked_at FROM billing_purchases WHERE purchase_token = :t", t=token
    )
    return datetime.now(UTC) - checked < timedelta(minutes=1)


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
        {"sku": "chat_unlock", "purchase_token": "t" * 2049, "payload": "p"},
        {"sku": "chat_unlock", "purchase_token": "t", "payload": ""},
        {"sku": "chat_unlock", "purchase_token": "t", "payload": "p" * 257},
        {"sku": "chat_unlock", "payload": "p"},
        {"sku": "chat_unlock", "purchase_token": "t", "payload": "p", "kind": "media"},
        {"sku": "", "purchase_token": "t", "payload": "p"},
    ],
)
async def test_a_malformed_purchase_body_is_422_and_never_echoed(shop: Shop, body: dict) -> None:
    alice = await shop.user()
    r = await alice.post("/v1/billing/purchases", body)
    assert r.status_code == 422
    assert "t" * 2049 not in r.text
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


async def test_a_payload_that_is_not_an_intent_of_this_account_is_a_restore_not_a_403(
    shop: Shop,
) -> None:
    """Owner decision 2026-12-05: a paid purchase bound to no account is bound to the account
    that asks. A payload of another sku, of another account or made up is no intent of this
    account: the request is a restore, and Bazaar's answer decides."""
    alice, bob = await shop.user(), await shop.user()
    media_payload = await shop.intent(alice, "media_30d")
    shop.bazaar.chat("t1", media_payload)
    # Another SKU's payload; the purchase is paid and unbound: bound to Alice.
    r = await shop.buy(alice, "chat_unlock", "t1", media_payload)
    assert r.status_code == 200, r.text
    assert r.json()["chat"] == {"active": True, "source": "purchase"}
    # Another account's payload: Bob restores a different, unbound purchase.
    chat_payload = await shop.intent(alice, "chat_unlock")
    shop.bazaar.chat("t2", chat_payload)
    r = await shop.buy(bob, "chat_unlock", "t2", chat_payload)
    assert r.status_code == 200, r.text
    assert r.json()["chat"] == {"active": True, "source": "purchase"}
    # A payload nobody issued, and no payload at all: the same.
    shop.bazaar.chat("t3", None)
    assert (await shop.buy(alice, "chat_unlock", "t3", "made-up")).status_code == 200
    shop.bazaar.chat("t4", None)
    assert (await shop.buy(bob, "chat_unlock", "t4")).status_code == 200
    assert await count(shop, "billing_purchases") == 4
    # Nothing is paid, nothing is bound.
    assert error(await shop.buy(bob, "chat_unlock", "unknown", "made-up")) == (
        422,
        "purchase_not_valid",
    )
    assert await count(shop, "billing_purchases") == 4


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


async def test_purchases_are_limited_to_twenty_an_hour_per_account_before_bazaar_is_asked(
    shop: Shop,
) -> None:
    alice, bob = await shop.user(), await shop.user()
    payload = await shop.intent(alice)
    shop.bazaar.chat("t1", payload)
    for _ in range(20):  # one intent, the same purchase again and again
        assert (await shop.buy(alice, "chat_unlock", "t1", payload)).status_code == 200
    asked = shop.bazaar.attempts
    r = await shop.buy(alice, "chat_unlock", "t1", payload)
    assert error(r) == (429, "rate_limited")
    assert int(r.headers["Retry-After"]) >= 1
    assert shop.bazaar.attempts == asked  # Bazaar was not asked
    # Per account: another account is not affected.
    assert (await shop.pay_chat(bob, "t3")).status_code == 200


async def test_the_limits_come_before_the_intent_so_a_restore_costs_the_same(shop: Shop) -> None:
    """No payload, or a payload that is no intent of the account, must not cost an unlimited
    number of Bazaar calls: the limit is the same on both paths, and counted before any call."""
    alice, bob = await shop.user(), await shop.user()
    for number in range(20):
        shop.bazaar.chat(f"r{number}", None)
        payload = "made-up" if number % 2 else None  # a restore either way
        assert (await shop.buy(alice, "chat_unlock", f"r{number}", payload)).status_code == 200
    asked = shop.bazaar.attempts
    assert asked == 20
    for payload in (None, "made-up", await shop.intent(alice)):  # even a real intent
        shop.bazaar.chat("r-next", None)
        r = await shop.buy(alice, "chat_unlock", "r-next", payload)
        assert error(r) == (429, "rate_limited")
        assert int(r.headers["Retry-After"]) >= 1
    assert shop.bazaar.attempts == asked  # Bazaar was not called for the rejected calls
    assert await count(shop, "billing_purchases") == 20
    # Per account; Bob restores at once.
    shop.bazaar.chat("b1", None)
    assert (await shop.buy(bob, "chat_unlock", "b1")).status_code == 200


def test_the_per_address_key_is_the_slash_64_network_of_an_ipv6_address() -> None:
    from app.billing.service import ip_key

    assert ip_key("203.0.113.7") == "203.0.113.7"
    assert ip_key("2001:db8:1:2:aaaa:bbbb:cccc:dddd") == "2001:db8:1:2::/64"
    assert ip_key("2001:db8:1:2::1") == ip_key("2001:db8:1:2:ffff::9") == "2001:db8:1:2::/64"
    assert ip_key("2001:db8:1:3::1") == "2001:db8:1:3::/64"
    assert ip_key("::ffff:203.0.113.7") == "203.0.113.7"  # an IPv4 address in IPv6 clothes
    assert ip_key("not-an-address") == "not-an-address"  # as it is


async def test_addresses_of_one_ipv6_slash_64_share_the_per_address_limit(shop: Shop) -> None:
    from app.auth.deps import request_ip

    users = [await shop.user() for _ in range(5)]
    current = {"ip": ""}
    shop.api.app.dependency_overrides[request_ip] = lambda: current["ip"]
    try:
        for index, user in enumerate(users[:3]):
            for number in range(20):
                # A different address of the same /64 every time.
                current["ip"] = f"2001:db8:1:2:{index:x}:{number:x}::1"
                token = f"v6-{user.id}-{number}"
                shop.bazaar.chat(token, None)
                assert (await shop.buy(user, "chat_unlock", token)).status_code == 200
        asked = shop.bazaar.attempts
        current["ip"] = "2001:db8:1:2:dead:beef::7"
        shop.bazaar.chat("v6-last", None)
        r = await shop.buy(users[3], "chat_unlock", "v6-last")
        assert error(r) == (429, "rate_limited")
        assert shop.bazaar.attempts == asked
        # Another /64 is another subscriber; an IPv4 address is counted as it is.
        current["ip"] = "2001:db8:1:3::7"
        assert (await shop.buy(users[3], "chat_unlock", "v6-last")).status_code == 200
        current["ip"] = "203.0.113.7"
        shop.bazaar.chat("v4", None)
        assert (await shop.buy(users[4], "chat_unlock", "v4")).status_code == 200
    finally:
        shop.api.app.dependency_overrides.pop(request_ip, None)


# ---------------------------------------------------------------- the server-wide call cap
async def test_the_hourly_cap_on_bazaar_calls_ends_a_purchase_with_503_and_retry_after_300(
    make_shop,
) -> None:
    shop = await make_shop(bazaar_calls_per_hour=3)
    users = [await shop.user() for _ in range(4)]
    for number, user in enumerate(users[:3]):  # different accounts: no other limit is near
        shop.bazaar.chat(f"cap-{number}", None)
        assert (await shop.buy(user, "chat_unlock", f"cap-{number}")).status_code == 200
    asked = shop.bazaar.attempts
    assert asked == 3
    shop.bazaar.chat("cap-3", None)
    r = await shop.buy(users[3], "chat_unlock", "cap-3")
    assert error(r) == (503, "billing_unavailable")
    assert r.headers["Retry-After"] == "300"
    assert shop.bazaar.attempts == asked  # Bazaar was not called
    assert await count(shop, "billing_purchases") == 3
    # The window ends with the hour: the counter has an expiry.
    ttl = await shop.api.redis.ttl("od:billing:bazaar-calls")
    assert 0 < ttl <= 3600
    await shop.api.redis.delete("od:billing:bazaar-calls")
    assert (await shop.buy(users[3], "chat_unlock", "cap-3")).status_code == 200


async def test_every_bazaar_call_of_a_purchase_counts_against_the_cap(make_shop) -> None:
    shop = await make_shop(bazaar_calls_per_hour=1, bazaar_use_active_subscriptions=True)
    alice = await shop.user()
    shop.bazaar.active_for("renewal", "media_30d", later(days=30), linked="first")
    # The status call is the first, and the fallback would be the second: the cap stops it.
    r = await shop.buy(alice, "media_30d", "renewal")
    assert error(r) == (503, "billing_unavailable")
    assert r.headers["Retry-After"] == "300"
    assert shop.bazaar.calls == [("get_subscription", "renewal")]
    assert await count(shop, "billing_purchases") == 0


async def test_the_refresh_shares_the_cap_writes_what_it_got_and_answers_503(make_shop) -> None:
    shop = await make_shop(bazaar_calls_per_hour=3)
    alice = await shop.user()
    await shop.pay_chat(alice, "c1")  # one call
    await shop.pay_media(alice, "m1", until=later(hours=12))  # a second one
    await age(shop, "2 days")
    shop.bazaar.chat("c1", None, state=1)  # refunded
    shop.bazaar.sub("media_30d", "m1", later(days=30))
    shop.bazaar.calls.clear()
    assert int(await shop.api.redis.get("od:billing:bazaar-calls")) == 2  # one call is left
    r = await alice.post("/v1/billing/refresh")
    assert error(r) == (503, "billing_unavailable")
    assert r.headers["Retry-After"] == "300"
    assert len(shop.bazaar.calls) == 1  # the second row was not asked
    # The answer that was got is written: the row it is about was checked just now.
    assert await shop.sql(
        "SELECT count(*) FROM billing_purchases WHERE checked_at > now() - interval '1 minute'"
    ) == [(1,)]


async def test_a_redis_failure_of_the_cap_fails_closed(shop: Shop) -> None:
    from redis.exceptions import ConnectionError as RedisConnectionError

    from app.billing.cap import BazaarCallCap

    class BrokenRedis:
        def pipeline(self, *args: object, **kwargs: object) -> None:
            raise RedisConnectionError("down")

    alice = await shop.user()
    shop.billing.cap = BazaarCallCap(BrokenRedis(), 300)  # type: ignore[arg-type]
    shop.bazaar.chat("t1", None)
    r = await shop.buy(alice, "chat_unlock", "t1")
    assert error(r) == (503, "billing_unavailable")
    assert shop.bazaar.attempts == 0


async def test_a_restore_is_limited_to_sixty_an_hour_per_address(shop: Shop) -> None:
    users = [await shop.user() for _ in range(4)]
    for user in users[:3]:
        for number in range(20):
            token = f"ip-{user.id}-{number}"
            shop.bazaar.chat(token, None)
            assert (await shop.buy(user, "chat_unlock", token)).status_code == 200
    asked = shop.bazaar.attempts
    shop.bazaar.chat("ip-last", None)
    r = await shop.buy(users[3], "chat_unlock", "ip-last")
    assert error(r) == (429, "rate_limited")
    assert shop.bazaar.attempts == asked


async def test_purchases_are_limited_to_sixty_an_hour_per_address(shop: Shop) -> None:
    users = [await shop.user() for _ in range(4)]  # every test request has the same address
    payloads = {}
    for user in users:
        payloads[user.id] = await shop.intent(user)
        shop.bazaar.chat(f"t-{user.id}", payloads[user.id])
    for user in users[:3]:
        for _ in range(20):
            r = await shop.buy(user, "chat_unlock", f"t-{user.id}", payloads[user.id])
            assert r.status_code == 200
    asked = shop.bazaar.attempts
    last = users[3]
    r = await shop.buy(last, "chat_unlock", f"t-{last.id}", payloads[last.id])
    assert error(r) == (429, "rate_limited")
    assert shop.bazaar.attempts == asked


async def test_a_linked_token_that_is_too_long_does_not_turn_a_paid_purchase_into_422(
    active_shop: Shop, caplog: pytest.LogCaptureFixture
) -> None:
    shop = active_shop
    alice = await shop.user()
    long_token = "LINKED-" + "x" * 2050
    with caplog.at_level(logging.INFO):
        r = await shop.pay_media(alice, "m1", until=later(days=30), linked=long_token)
    assert r.status_code == 200
    assert r.json()["media"]["active"] is True
    assert await shop.sql("SELECT purchase_token, linked_token FROM billing_purchases") == [
        ("m1", None)
    ]
    warnings = [rec for rec in caplog.records if rec.levelno == logging.WARNING]
    assert [rec.getMessage() for rec in warnings] == [
        "billing: Bazaar sent a linked token that is too long, ignored"
    ]
    assert "LINKED-" not in caplog.text


async def test_a_purchase_token_at_the_limit_is_accepted(shop: Shop) -> None:
    alice = await shop.user()
    token = "T" * 2048
    assert (await shop.pay_chat(alice, token)).status_code == 200


def test_no_request_model_shows_a_token_or_payload_in_its_repr() -> None:
    from app.billing.schemas import IntentOut, PurchaseIn

    body = PurchaseIn(sku="chat_unlock", purchase_token="SECRET-token-1", payload="SECRET-payload")
    out = IntentOut(payload="SECRET-payload", expires_at=datetime.now(UTC))
    for shown in (repr(body), str(body), repr(out), str(out)):
        assert "SECRET" not in shown
    assert "chat_unlock" in repr(body)


async def test_a_token_of_another_account_is_409(active_shop: Shop) -> None:
    shop = active_shop
    alice, bob = await shop.user(), await shop.user()
    assert (await shop.pay_media(alice, "sub-token", linked="first-token")).status_code == 200
    # The same token (a renewal one), and a subscription token of the same family (the initial
    # one; no developer payload exists for a subscription: the binding is the protection).
    shop.bazaar.sub("media_30d", "first-token", later(days=30))
    for token in ("sub-token", "first-token"):
        payload = await shop.intent(bob, "media_30d")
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


# ---------------------------------------------------------------- automatic restore
async def test_a_paid_unbound_chat_purchase_is_bound_to_the_account_that_asks(shop: Shop) -> None:
    alice = await shop.user()
    # Bazaar's developer payload is whatever it was when the purchase was made (here: another
    # account's old intent): the restore does not compare it.
    shop.bazaar.chat(SECRET_TOKEN, "payload-of-a-deleted-account")
    r = await shop.buy(alice, "chat_unlock", SECRET_TOKEN)
    assert r.status_code == 200, r.text
    assert r.json()["chat"] == {"active": True, "source": "purchase"}
    assert SECRET_TOKEN not in r.text
    assert shop.bazaar.calls == [("validate_inapp", SECRET_TOKEN)]
    ((sku, kind, token, state),) = await shop.sql(
        "SELECT sku, kind, purchase_token, state FROM billing_purchases"
    )
    assert (sku, kind, token, state) == ("chat_unlock", "chat", SECRET_TOKEN, "active")
    # Sent again, with a null payload: 200, nothing changes.
    r = await alice.post(
        "/v1/billing/purchases",
        {"sku": "chat_unlock", "purchase_token": SECRET_TOKEN, "payload": None},
    )
    assert r.status_code == 200
    assert await count(shop, "billing_purchases") == 1
    # No intent was needed and none was created or consumed.
    assert await count(shop, "billing_intents") == 0


async def test_a_refunded_chat_purchase_is_not_restored(shop: Shop) -> None:
    """The deletion trigger erased the old refund record, so Bazaar's answer is the only
    protection: state 1 (and any other state, and an unknown token) is 422."""
    alice = await shop.user()
    for state, token in ((1, "refunded"), (7, "odd")):
        shop.bazaar.chat(token, "whatever", state=state)
        for payload in (None, "made-up"):
            r = await shop.buy(alice, "chat_unlock", token, payload)
            assert error(r) == (422, "purchase_not_valid")
    assert error(await shop.buy(alice, "chat_unlock", "unknown")) == (422, "purchase_not_valid")
    assert await count(shop, "billing_purchases") == 0
    expect_inactive(await shop.entitlements(alice))


async def test_a_token_bound_to_another_account_is_409_on_the_restore_path(
    active_shop: Shop,
) -> None:
    shop = active_shop
    alice, bob = await shop.user(), await shop.user()
    assert (await shop.pay_chat(alice, "t1")).status_code == 200
    assert (await shop.pay_media(alice, "m1", linked="m0")).status_code == 200
    for payload in (None, "made-up"):
        r = await shop.buy(bob, "chat_unlock", "t1", payload)
        assert error(r) == (409, "purchase_bound_to_another_account")
        assert "t1" not in r.text
    # A subscription token of the family, the renewal or the first one.
    shop.bazaar.sub("media_30d", "m0", later(days=30))
    for token in ("m0", "m1"):  # m1 is known to the fallback only (it is a renewal token)
        r = await shop.buy(bob, "media_30d", token)
        assert error(r) == (409, "purchase_bound_to_another_account"), token
    expect_inactive(await shop.entitlements(bob))
    assert await count(shop, "billing_purchases") == 2


async def test_a_restore_must_name_the_sku_bazaar_knows_the_token_for(shop: Shop) -> None:
    alice = await shop.user()
    shop.bazaar.chat("t1", None)  # a chat_unlock purchase
    shop.bazaar.sub("media_90d", "s1", later(days=60))
    # A one-time token sent under a subscription sku, and the other way round.
    assert error(await shop.buy(alice, "media_30d", "t1")) == (422, "purchase_not_found")
    assert error(await shop.buy(alice, "chat_unlock", "s1")) == (422, "purchase_not_valid")
    # A subscription of another period.
    assert error(await shop.buy(alice, "media_30d", "s1")) == (422, "purchase_not_found")
    assert await count(shop, "billing_purchases") == 0
    assert shop.bazaar.calls == [
        ("get_subscription", "t1"),
        ("validate_inapp", "s1"),
        ("get_subscription", "s1"),
    ]
    # The right sku works.
    assert (await shop.buy(alice, "media_90d", "s1")).status_code == 200
    assert (await shop.buy(alice, "chat_unlock", "t1")).status_code == 200


async def test_a_media_subscription_is_restored_with_its_first_token(shop: Shop) -> None:
    alice = await shop.user()
    until = later(days=20)
    shop.bazaar.sub("media_30d", "first", until, linked=None)
    r = await shop.buy(alice, "media_30d", "first")
    assert r.status_code == 200, r.text
    media = r.json()["media"]
    assert (media["active"], media["source"], media["ends_in_days"]) == (True, "purchase", 20)
    assert abs(datetime.fromisoformat(media["valid_until"]) - until) < timedelta(seconds=1)
    assert shop.bazaar.calls == [("get_subscription", "first")]
    ((token, valid_until),) = await shop.sql(
        "SELECT purchase_token, valid_until FROM billing_purchases"
    )
    assert token == "first"
    assert abs(valid_until - until) < timedelta(seconds=1)


async def test_a_subscription_that_has_ended_is_not_restored(shop: Shop) -> None:
    alice = await shop.user()
    shop.bazaar.sub("media_30d", "over", later(days=-1))
    for payload in (None, "made-up"):
        assert error(await shop.buy(alice, "media_30d", "over", payload)) == (
            422,
            "purchase_not_valid",
        )
    assert await count(shop, "billing_purchases") == 0
    # The normal path, with an intent this account issued, still binds it (it gives nothing).
    payload = await shop.intent(alice, "media_30d")
    assert (await shop.buy(alice, "media_30d", "over", payload)).status_code == 200
    assert (await shop.entitlements(alice))["media"]["active"] is False


async def test_a_restore_with_only_a_renewal_token_is_422_while_the_flag_is_off(
    shop: Shop,
) -> None:
    alice = await shop.user()
    shop.bazaar.active_for("renewal", "media_30d", later(days=30), linked="first")
    for payload in (None, "made-up"):
        assert error(await shop.buy(alice, "media_30d", "renewal", payload)) == (
            422,
            "purchase_not_found",
        )
    assert shop.bazaar.count("get_active_subscriptions") == 0
    assert await count(shop, "billing_purchases") == 0


async def test_the_restore_with_a_renewal_token_behind_the_flag_needs_a_live_subscription(
    make_shop,
) -> None:
    shop = await make_shop(bazaar_use_active_subscriptions=True)
    alice = await shop.user()
    shop.bazaar.active_for("old", "media_30d", later(days=-2), linked="first")
    assert error(await shop.buy(alice, "media_30d", "old")) == (422, "purchase_not_valid")
    shop.bazaar.active_for("other", "media_90d", later(days=30))
    assert error(await shop.buy(alice, "media_30d", "other")) == (422, "purchase_not_found")
    shop.bazaar.active_for("renewal", "media_30d", later(days=30), linked="first")
    r = await shop.buy(alice, "media_30d", "renewal")
    assert r.status_code == 200, r.text
    assert r.json()["media"]["ends_in_days"] == 30
    ((linked,),) = await shop.sql("SELECT linked_token FROM billing_purchases")
    assert linked == "first"


async def test_a_restore_while_bazaar_is_down_stores_nothing_and_works_later(shop: Shop) -> None:
    alice = await shop.user()
    shop.bazaar.chat("t1", None)
    shop.bazaar.down = True
    r = await shop.buy(alice, "chat_unlock", "t1")
    assert error(r) == (503, "billing_unavailable")
    assert r.headers["Retry-After"] == "60"
    assert await count(shop, "billing_purchases") == 0
    shop.bazaar.down = False
    assert (await shop.buy(alice, "chat_unlock", "t1")).status_code == 200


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
async def test_a_renewal_token_binds_with_its_end_and_the_linked_token_of_the_fallback(
    active_shop: Shop,
) -> None:
    shop = active_shop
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
    assert shop.bazaar.calls == [
        ("get_subscription", "renewal-token"),  # rejected: not the initial token
        ("get_active_subscriptions", "renewal-token"),
    ]
    assert "renewal-token" not in r.text
    assert "first-token" not in r.text


async def test_the_initial_token_binds_without_a_linked_token_whatever_bazaar_sends(
    shop: Shop,
) -> None:
    """linkedSubscriptionToken is unverified (the first token or the previous one): when the
    status API answered for the token, that token is the first one and nothing is linked, so the
    refresh asks Bazaar about it."""
    alice = await shop.user()
    shop.bazaar.sub("media_30d", "T0", later(hours=12), linked="SOMETHING-ELSE")
    assert (await shop.buy(alice, "media_30d", "T0")).status_code == 200
    assert await shop.sql("SELECT purchase_token, linked_token FROM billing_purchases") == [
        ("T0", None)
    ]
    await age(shop)
    shop.bazaar.calls.clear()
    assert (await alice.post("/v1/billing/refresh")).status_code == 200
    assert shop.bazaar.calls == [("get_subscription", "T0")]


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


async def test_no_database_transaction_is_open_while_a_restore_calls_bazaar(shop: Shop) -> None:
    alice = await shop.user()
    seen: list[int] = []

    async def probe() -> None:
        seen.append(await open_transactions(shop))

    shop.bazaar.before = probe
    shop.bazaar.chat("t1", None)
    shop.bazaar.chat("t2", None)
    shop.bazaar.sub("media_30d", "m1", later(days=30))
    shop.bazaar.sub("media_30d", "m2", later(days=30))
    # No payload; a payload that is no intent of the account (looked up in its own transaction
    # before Bazaar is asked); a media restore of both kinds.
    assert (await shop.buy(alice, "chat_unlock", "t1")).status_code == 200
    assert (await shop.buy(alice, "chat_unlock", "t2", "made-up")).status_code == 200
    assert (await shop.buy(alice, "media_30d", "m1")).status_code == 200
    assert (await shop.buy(alice, "media_30d", "m2", "made-up")).status_code == 200
    assert seen == [0, 0, 0, 0]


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
async def test_refresh_updates_the_end_of_a_subscription_with_the_first_token(
    active_shop: Shop,
) -> None:
    shop = active_shop
    alice = await shop.user()
    await shop.pay_media(alice, "renewal", until=later(hours=12), linked="first")
    assert (await shop.entitlements(alice))["media"]["ends_in_days"] == 1
    await age(shop)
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
    await age(shop)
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
    await age(shop)
    before = await shop.sql("SELECT purchase_token, valid_until FROM billing_purchases")
    del shop.bazaar.subs[("media_30d", "m1")]
    shop.bazaar.sub("media_30d", "m2", later(days=30))
    r = await alice.post("/v1/billing/refresh")
    assert r.status_code == 200
    after = dict(await shop.sql("SELECT purchase_token, valid_until FROM billing_purchases"))
    assert after["m1"] == dict(before)["m1"]
    assert after["m2"] > dict(before)["m2"] + timedelta(days=29)
    # Only the time of the check moved (it is what keeps the row from starving the others).
    assert dict(await shop.sql("SELECT purchase_token, state FROM billing_purchases"))["m1"] == (
        "active"
    )
    assert await recently_checked(shop, "m1")


async def test_rows_bazaar_refuses_or_that_are_retired_do_not_starve_the_others(
    shop: Shop,
) -> None:
    alice = await shop.user()
    for i in range(7):
        await shop.pay_media(alice, f"m{i}", until=later(hours=12))
    # A retired product: Bazaar is never asked about it.
    await shop.sql(
        "INSERT INTO billing_purchases (user_id, sku, kind, purchase_token, valid_until) "
        "VALUES (:u, 'media_retired', 'media', 'old-sku-token', now() + interval '2 hours')",
        u=uuid.UUID(alice.id),
    )
    await age(shop)
    # Bazaar knows only m5 and m6; it refuses the five older rows.
    for i in range(5):
        del shop.bazaar.subs[("media_30d", f"m{i}")]
    shop.bazaar.sub("media_30d", "m5", later(days=30))
    shop.bazaar.sub("media_30d", "m6", later(days=30))
    shop.bazaar.calls.clear()
    assert (await alice.post("/v1/billing/refresh")).status_code == 200
    assert {token for _, token in shop.bazaar.calls} == {f"m{i}" for i in range(5)}
    # The refused rows moved to the back of the line: the next call reaches the rest. The retired
    # product is not asked about at all.
    shop.bazaar.calls.clear()
    assert (await alice.post("/v1/billing/refresh")).status_code == 200
    assert {token for _, token in shop.bazaar.calls} == {"m5", "m6"}
    rows = dict(await shop.sql("SELECT purchase_token, state FROM billing_purchases"))
    assert set(rows.values()) == {"active"}  # nothing was refunded, expired or extended by a touch
    assert await recently_checked(shop, "old-sku-token")
    ((until,),) = await shop.sql(
        "SELECT valid_until FROM billing_purchases WHERE purchase_token = 'old-sku-token'"
    )
    assert until - datetime.now(UTC) < timedelta(hours=3)  # valid_until is as it was
    # Nothing is due now: every row was checked a moment ago.
    shop.bazaar.calls.clear()
    assert (await alice.post("/v1/billing/refresh")).status_code == 200
    assert shop.bazaar.calls == []


async def test_a_token_the_client_cannot_send_is_touched_not_fatal(
    shop: Shop, monkeypatch: pytest.MonkeyPatch
) -> None:
    alice = await shop.user()
    await shop.pay_media(alice, "m-long-token", until=later(hours=12))
    await age(shop)
    monkeypatch.setattr("app.billing.bazaar.MAX_TOKEN_LENGTH", 5)
    shop.bazaar.calls.clear()
    r = await alice.post("/v1/billing/refresh")
    assert r.status_code == 200
    assert shop.bazaar.calls == []
    assert await recently_checked(shop, "m-long-token")


async def test_a_database_error_in_the_write_step_is_translated_like_the_others(
    shop: Shop,
) -> None:
    """The account is deleted while Bazaar is being asked: the write answers 401, not 500."""
    alice = await shop.user()
    await shop.pay_media(alice, "m1", until=later(hours=12))
    await age(shop)
    shop.bazaar.sub("media_30d", "m1", later(days=30))

    async def delete_account() -> None:
        await shop.sql("UPDATE users SET deleted_at = now() WHERE id = :u", u=uuid.UUID(alice.id))

    shop.bazaar.before = delete_account
    r = await alice.post("/v1/billing/refresh")
    assert error(r) == (401, "unauthenticated")


def test_only_the_billing_caller_check_is_a_401() -> None:
    """billing_assert_caller raises 42501 with a message that starts with ``billing:``. Any other
    42501 (a missing privilege, row-level security) is a bug and stays a 500."""
    from sqlalchemy.exc import DBAPIError

    from app.billing.service import _translate

    class Orig(Exception):
        def __init__(self, message: str, sqlstate: str) -> None:
            super().__init__(message)
            self.sqlstate = sqlstate

    def translated(message: str, sqlstate: str = "42501"):
        error = _translate(DBAPIError("SELECT 1", None, Orig(message, sqlstate)))
        return None if error is None else (error.status, error.code)

    assert translated("billing: not the signed-in account") == (401, "unauthenticated")
    assert translated("billing: the account is deleted") == (401, "unauthenticated")
    assert translated("permission denied for function billing_sweep_due") is None
    assert translated("new row violates row-level security policy for table x") is None
    assert translated("") is None
    assert translated("billing_token_conflict", "OD409") == (
        409,
        "purchase_bound_to_another_account",
    )
    assert translated("billing: invalid purchase", "22023") == (422, "purchase_not_valid")


async def test_a_refresh_answer_that_arrives_after_a_newer_bind_does_not_shorten_the_row(
    shop: Shop,
) -> None:
    """While Bazaar is being asked the same subscription is renewed (a bind). The answer of the
    refresh was read before: it must not overwrite the renewed end."""
    alice = await shop.user()
    await shop.pay_media(alice, "m1", until=later(hours=12))
    await age(shop)
    shop.bazaar.sub("media_30d", "m1", later(hours=6))  # what the stale answer says

    async def renew_meanwhile() -> None:
        shop.bazaar.before = None
        await shop.sql(
            "UPDATE billing_purchases SET valid_until = now() + interval '30 days', "
            "checked_at = now()"
        )

    shop.bazaar.before = renew_meanwhile
    r = await alice.post("/v1/billing/refresh")
    assert r.status_code == 200
    assert r.json()["media"]["ends_in_days"] == 30
    ((end,),) = await shop.sql("SELECT valid_until FROM billing_purchases")
    assert end - datetime.now(UTC) > timedelta(days=29)
    # The next round (nothing changed in between) writes what Bazaar says.
    await age(shop, "8 days")  # a subscription far from its end is asked about weekly
    assert (await alice.post("/v1/billing/refresh")).json()["media"]["ends_in_days"] == 1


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
    await age(shop)
    shop.bazaar.calls.clear()
    r = await alice.post("/v1/billing/refresh")
    assert r.status_code == 200
    assert len(shop.bazaar.calls) == MAX_REFRESH_ROWS == 5
    # The five oldest are extended (and not due for a while); the next call takes the other two.
    for i in range(7):
        shop.bazaar.sub("media_30d", f"m{i}", later(days=30))
    shop.bazaar.calls.clear()
    await alice.post("/v1/billing/refresh")
    assert {token for _, token in shop.bazaar.calls} == {"m5", "m6"}
    shop.bazaar.calls.clear()
    await alice.post("/v1/billing/refresh")
    assert shop.bazaar.calls == []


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
    shop = await make_shop(enforced=True)
    alice = await shop.user()
    assert (await alice.get("/v1/billing/products")).json()["enforced"] is True
    assert (await shop.entitlements(alice))["enforced"] is True
    await shop.pay_chat(alice)
    body = await shop.entitlements(alice)
    assert body["enforced"] is True
    assert body["chat"]["active"] is True


async def test_a_flip_of_the_switch_shows_without_a_restart(shop: Shop, db_env: DbEnv) -> None:
    """The cache keeps the answer for ``enforced_ttl`` seconds and no longer."""
    alice = await shop.user()
    shop.billing.enforced_ttl = 0.3
    assert (await alice.get("/v1/billing/products")).json()["enforced"] is False
    await set_enforcement(db_env.admin_url, True)
    await asyncio.sleep(0.5)
    assert (await alice.get("/v1/billing/products")).json()["enforced"] is True
    await set_enforcement(db_env.admin_url, False)
    await asyncio.sleep(0.5)
    assert (await alice.get("/v1/billing/products")).json()["enforced"] is False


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
    shop = await make_shop(enforced=True)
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
    # Bob cannot use Alice's tokens, with Alice's payload (which is no intent of Bob: a restore
    # that finds the token bound) or with none.
    payload = await shop.intent(alice, "chat_unlock")
    shop.bazaar.chat("alice-chat", payload)
    assert error(await shop.buy(bob, "chat_unlock", "alice-chat", payload)) == (
        409,
        "purchase_bound_to_another_account",
    )
    assert error(await shop.buy(bob, "chat_unlock", "alice-chat")) == (
        409,
        "purchase_bound_to_another_account",
    )
    own = await shop.intent(bob, "media_30d")
    assert error(await shop.buy(bob, "media_30d", "alice-media", own)) == (
        409,
        "purchase_bound_to_another_account",
    )
    expect_inactive(await shop.entitlements(bob))
    assert await count(shop, "billing_purchases", f"user_id = '{bob.id}'") == 0


async def test_a_deleted_and_created_again_account_gets_its_purchase_back(shop: Shop) -> None:
    """ADR-0011, owner decision 2026-12-05: the deletion removes the purchases and the intents,
    and the token is bound to no account any more. Bazaar says it is paid, so the new account
    that asks (with the old payload, which is no intent of it, or with none) gets it."""
    alice = await shop.user()
    payload = await shop.intent(alice)
    shop.bazaar.chat("t1", payload)
    assert (await shop.buy(alice, "chat_unlock", "t1", payload)).status_code == 200
    assert (await alice.delete_account()).status_code == 204
    assert await count(shop, "billing_purchases") == 0
    assert await count(shop, "billing_intents") == 0
    again = await shop.users.new(phone=alice.phone)
    r = await shop.buy(again, "chat_unlock", "t1", payload)
    assert r.status_code == 200, r.text
    assert r.json()["chat"] == {"active": True, "source": "purchase"}
    assert (await shop.entitlements(again))["chat"]["active"] is True
    ((owner,),) = await shop.sql("SELECT user_id FROM billing_purchases")
    assert str(owner) == again.id
    # The old payload is not an intent of the new account: nothing was consumed.
    assert await count(shop, "billing_intents") == 0


# ---------------------------------------------------------------- secrets
async def test_no_secret_reaches_a_log_a_response_or_the_database_in_the_clear(
    active_shop: Shop, caplog: pytest.LogCaptureFixture
) -> None:
    shop = active_shop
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
                await shop.buy(alice, "chat_unlock", tokens[0], "made-up"),  # 200: a restore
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


async def test_only_the_products_on_sale_are_listed_and_bought(make_shop) -> None:
    shop = await make_shop(billing_skus=" chat_unlock, media_30d ,")
    alice = await shop.user()
    body = (await alice.get("/v1/billing/products")).json()
    assert [p["sku"] for p in body["products"]] == ["chat_unlock", "media_30d"]
    await shop.intent(alice, "media_30d")
    r = await alice.post("/v1/billing/intents", {"sku": "media_90d"})
    assert error(r) == (422, "unknown_sku")
    assert await count(shop, "billing_intents") == 1


@pytest.mark.parametrize("raw", ["", "  ", " , ,"])
async def test_an_empty_list_sells_everything(make_shop, raw: str) -> None:
    shop = await make_shop(billing_skus=raw)
    alice = await shop.user()
    assert len((await alice.get("/v1/billing/products")).json()["products"]) == 5


async def test_a_paid_product_that_left_the_shop_keeps_working(make_shop) -> None:
    shop = await make_shop()
    alice = await shop.user()
    # Started while the product was still on sale, bound after it was taken off.
    payload = await shop.intent(alice, "media_90d")
    shop.billing.on_sale = frozenset({"chat_unlock"})
    shop.bazaar.sub("media_90d", "late-token", later(days=90))
    r = await shop.buy(alice, "media_90d", "late-token", payload)
    assert r.status_code == 200, r.text
    # Restore (no payload) and refresh.
    r = await shop.buy(alice, "media_90d", "late-token")
    assert r.status_code == 200, r.text
    await age(shop)
    assert (await alice.post("/v1/billing/refresh")).status_code == 200
    assert (await shop.entitlements(alice))["media"]["active"] is True


async def test_an_unknown_product_in_the_list_stops_the_start(make_api) -> None:
    with pytest.raises(StartupConfigError) as excinfo:
        await make_api(billing_skus="chat_unlock,media_secret_value")
    assert "OPENDONG_BILLING_SKUS" in str(excinfo.value)
    assert "secret_value" not in str(excinfo.value)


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
