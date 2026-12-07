"""The push operations through the API (ADR-0008): codes, IDOR, every way a session ends and
what never leaves the server."""

import asyncio
import json
import logging
import uuid
from pathlib import Path

import pytest
import yaml

from app.auth.setup import StartupConfigError
from tests.conftest import PASSWORD, DbEnv, admin_query
from tests.events_helpers import FixedClock, World, make_world
from tests.groups_helpers import User, Users, error
from tests.ledger_helpers import standard
from tests.push_helpers import (
    ORIGIN,
    PUSH_ROUTES,
    STATUS,
    SUBSCRIPTION,
    FakePush,
    Subscriber,
    notices,
    session_of,
    subscribe,
    subscribe_all,
    subscriptions,
)

CONTRACT = Path(__file__).resolve().parents[2] / "contract" / "openapi.yaml"


@pytest.fixture
async def world(make_api) -> World:
    api = await make_api(clock=FixedClock(), push_allowed_origins=ORIGIN, push_transport=FakePush())
    return await make_world(Users(api))


async def status(user: User) -> dict:
    r = await user.get(STATUS)
    assert r.status_code == 200, r.text
    return r.json()


async def test_subscribe_status_and_unsubscribe(db_env: DbEnv, world: World) -> None:
    off = {"enabled": True, "subscribed": False, "servers": [ORIGIN]}
    assert await status(world.bob) == off
    phone = await subscribe(world.bob)
    assert await status(world.bob) == off | {"subscribed": True}
    assert await subscriptions(db_env) == [(world.bob.id, phone.endpoint)]
    # A new endpoint of the distributor replaces the old one.
    newer = await subscribe(world.bob)
    assert await subscriptions(db_env) == [(world.bob.id, newer.endpoint)]
    for _ in range(2):
        r = await world.bob.delete(SUBSCRIPTION)
        assert (r.status_code, r.content) == (204, b"")
    assert await status(world.bob) == off
    assert await subscriptions(db_env) == []


async def test_the_session_of_another_user_is_not_touched(db_env: DbEnv, world: World) -> None:
    bob = await subscribe(world.bob)
    assert (await status(world.eve))["subscribed"] is False
    assert (await world.eve.delete(SUBSCRIPTION)).status_code == 204
    carol = await subscribe(world.carol)
    assert sorted(await subscriptions(db_env)) == sorted(
        [(world.bob.id, bob.endpoint), (world.carol.id, carol.endpoint)]
    )


async def test_the_same_endpoint_moves_to_the_last_session(db_env: DbEnv, world: World) -> None:
    phone = await subscribe(world.bob)
    await subscribe(world.carol, phone)
    assert await subscriptions(db_env) == [(world.carol.id, phone.endpoint)]
    assert (await status(world.bob))["subscribed"] is False


async def test_two_sessions_with_one_endpoint_at_once(db_env: DbEnv, world: World) -> None:
    for _ in range(3):
        phone = Subscriber()
        await asyncio.gather(subscribe(world.bob, phone), subscribe(world.carol, phone))
        ((count,),) = await admin_query(
            db_env.admin_url,
            "SELECT count(*) FROM push_subscriptions WHERE endpoint = :e",
            e=phone.endpoint,
        )
        assert count == 1


async def test_resubscribing_drops_the_queued_notices_only(db_env: DbEnv, world: World) -> None:
    await subscribe(world.bob)
    session = await session_of(db_env, world.bob)
    await admin_query(
        db_env.admin_url,
        "INSERT INTO push_outbox (session_id, kind, group_id, object_id, sent_at) VALUES "
        "(:s, 'event_finalized', :g, gen_random_uuid(), NULL), "
        "(:s, 'transfer_pending', :g, gen_random_uuid(), now())",
        s=session,
        g=world.group["id"],
    )
    await subscribe(world.bob)
    assert await notices_kinds(db_env) == ["transfer_pending"]


async def notices_kinds(db_env: DbEnv) -> list[str]:
    return [k for (k,) in await admin_query(db_env.admin_url, "SELECT kind FROM push_outbox")]


@pytest.mark.parametrize(
    "endpoint",
    [
        "https://evil.example/t",
        "https://user@push.example.org/t",
        "https://push.example.org.evil.example/t",
        "https://push.example.org:8443/t",
        "https://push.example.org/t#f",
        "https://push.example.org/a/b",
        "https://push.example.org/t\n",
        "https://push.example.org/tö",
        "https://push.example.org./t",
        "https://PUSH.example.org/t",
        "http://push.example.org/t",
        "https://push.example.org/" + "a" * 600,
    ],
)
async def test_a_refused_endpoint(db_env: DbEnv, world: World, endpoint: str) -> None:
    r = await world.bob.call("PUT", SUBSCRIPTION, Subscriber().body(endpoint=endpoint))
    assert error(r) == (422, "invalid_push_endpoint")
    assert await subscriptions(db_env) == []


async def test_a_bad_body_is_422_and_not_echoed(db_env: DbEnv, world: World) -> None:
    phone = Subscriber()
    marker = "MARKERvalue0123456789"
    keys = phone.body()["keys"]
    for body in (
        phone.body(keys=keys | {"p256dh": marker}),
        phone.body(keys=keys | {"auth": marker}),
        phone.body(keys={"p256dh": phone.p256dh}),
        phone.body(keys=keys | {"extra": marker}),
        phone.body(extra=marker),
        phone.body(endpoint=7),
        phone.body(endpoint=marker * 200),
        {"endpoint": phone.endpoint},
    ):
        r = await world.bob.call("PUT", SUBSCRIPTION, body)
        assert r.status_code == 422, r.text
        assert isinstance(r.json()["detail"], list)
        for secret in (marker, phone.endpoint, phone.p256dh, phone.auth):
            assert secret not in r.text
    assert await subscriptions(db_env) == []


async def test_twenty_subscribes_an_hour(world: World) -> None:
    phone = Subscriber()
    for _ in range(20):
        await subscribe(world.bob, phone)
    r = await world.bob.call("PUT", SUBSCRIPTION, phone.body())
    assert error(r) == (429, "rate_limited")
    assert int(r.headers["retry-after"]) > 0
    # Per user, and unsubscribing is not limited.
    await subscribe(world.carol)
    assert (await world.bob.delete(SUBSCRIPTION)).status_code == 204


async def test_push_off(db_env: DbEnv, make_api) -> None:
    api = await make_api(clock=FixedClock())
    world = await make_world(Users(api))
    assert api.app.state.push_task is None and api.app.state.push_sender is None
    assert await status(world.bob) == {"enabled": False, "subscribed": False, "servers": []}
    r = await world.bob.call("PUT", SUBSCRIPTION, Subscriber().body())
    assert error(r) == (409, "push_disabled")
    assert (await world.bob.delete(SUBSCRIPTION)).status_code == 204
    # A row left from before: nothing is queued while push is off.
    await admin_query(
        db_env.admin_url,
        "INSERT INTO push_subscriptions (session_id, user_id, endpoint, p256dh, auth) "
        "VALUES (:s, :u, 'https://push.example.org/old', 'k', 'a')",
        s=await session_of(db_env, world.bob),
        u=world.bob.id,
    )
    std = await standard(world)
    assert (await world.alice.post(world.url(std.event, "/finalize"))).status_code == 200
    assert await notices(db_env, world) == []


async def test_a_bad_origin_stops_the_start(make_api) -> None:
    with pytest.raises(StartupConfigError):
        await make_api(push_allowed_origins="http://push.example.org")


async def test_endpoint_and_keys_are_not_returned_exported_or_logged(
    world: World, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    phone = await subscribe(world.bob)
    answers = [(await world.bob.get(STATUS)).text, (await world.bob.get("/v1/me/export")).text]
    refused = Subscriber(origin="https://evil.example")
    answers.append((await world.bob.call("PUT", SUBSCRIPTION, refused.body())).text)
    text = "\n".join(answers + [r.getMessage() for r in caplog.records])
    for value in (phone, refused):
        for secret in (value.endpoint.split("/")[-1][:-5], value.p256dh, value.auth):
            assert secret not in text
    assert "push" not in json.loads(answers[1])


# ---------------------------------------------------------------- IDOR
def test_the_idor_table_covers_every_served_push_operation() -> None:
    spec = yaml.safe_load(CONTRACT.read_text(encoding="utf-8"))
    served = {
        op["operationId"]
        for item in spec["paths"].values()
        for op in item.values()
        if isinstance(op, dict) and op.get("operationId", "").startswith("mePush")
    }
    assert served == set(PUSH_ROUTES)


@pytest.mark.parametrize("operation", PUSH_ROUTES)
async def test_push_needs_a_live_session(db_env: DbEnv, world: World, operation: str) -> None:
    phone = await subscribe(world.carol)
    method, path = PUSH_ROUTES[operation]
    body = Subscriber().body() if method == "PUT" else None
    client = world.bob.api.client
    kwargs = {} if body is None else {"json": body}
    assert error(await client.request(method, path, **kwargs)) == (401, "unauthenticated")
    assert (await world.bob.post("/v1/auth/logout")).status_code == 204
    assert error(await world.bob.call(method, path, body)) == (401, "unauthenticated")
    assert await subscriptions(db_env) == [(world.carol.id, phone.endpoint)]


@pytest.mark.parametrize("operation", PUSH_ROUTES)
async def test_idor_a_push_call_acts_on_the_own_session_only(
    db_env: DbEnv, world: World, operation: str
) -> None:
    phone = await subscribe(world.carol)
    method, path = PUSH_ROUTES[operation]
    body = Subscriber().body() if method == "PUT" else None
    # No operation takes a session or user; a smuggled one changes nothing.
    other = f"?session_id={await session_of(db_env, world.carol)}&user_id={world.carol.id}"
    r = await world.eve.call(method, path + other, body)
    assert r.status_code in (200, 204), r.text
    if method == "GET":
        assert r.json()["subscribed"] is False
    assert (world.carol.id, phone.endpoint) in await subscriptions(db_env)


# ---------------------------------------------------------------- every way a session ends
async def _logout(db_env: DbEnv, user: User) -> None:
    assert (await user.post("/v1/auth/logout")).status_code == 204


async def _device_of(db_env: DbEnv, user: User) -> str:
    ((device,),) = await admin_query(
        db_env.admin_url,
        "SELECT device_id FROM sessions WHERE user_id = :u AND revoked_at IS NULL",
        u=user.id,
    )
    return str(device)


async def _login_replaces(db_env: DbEnv, user: User) -> None:
    device = user.api.device(await _device_of(db_env, user))
    assert (await user.api.login(phone=user.phone, device=device)).status_code == 200


async def _other_device(user: User) -> dict:
    r = await user.api.login(phone=user.phone, device=user.api.device(str(uuid.uuid4())))
    assert r.status_code == 200, r.text
    return user.api.bearer(r.json()["tokens"])


async def _revoked_from_another_device(db_env: DbEnv, user: User) -> None:
    session = await session_of(db_env, user)
    headers = await _other_device(user)
    r = await user.api.client.delete(f"/v1/me/sessions/{session}", headers=headers)
    assert r.status_code == 204, r.text


async def _revoke_others(db_env: DbEnv, user: User) -> None:
    headers = await _other_device(user)
    r = await user.api.client.post("/v1/me/sessions/revoke-others", headers=headers)
    assert r.status_code == 204, r.text


async def _password_changed_elsewhere(db_env: DbEnv, user: User) -> None:
    headers = await _other_device(user)
    body = {"current_password": PASSWORD, "new_password": "another long passphrase"}
    r = await user.api.client.post("/v1/me/password", json=body, headers=headers)
    assert r.status_code == 204, r.text


async def _device_mismatch(db_env: DbEnv, user: User) -> None:
    r = await user.api.refresh(user.tokens["refresh_token"], str(uuid.uuid4()))
    assert r.status_code == 401


async def _refresh_reuse(db_env: DbEnv, user: User) -> None:
    device = await _device_of(db_env, user)
    first = user.tokens["refresh_token"]
    second = (await user.api.refresh(first, device)).json()["tokens"]["refresh_token"]
    assert (await user.api.refresh(second, device)).status_code == 200
    assert (await user.api.refresh(first, device)).status_code == 401


async def _password_reset(db_env: DbEnv, user: User) -> None:
    assert (await user.api.verify_email(user.tokens, "reset@example.org")).status_code == 200
    assert (await user.api.recover_request(user.phone)).is_success
    code = user.api.mailer.last_code("reset@example.org")
    r = await user.api.recover(code, "another long passphrase", phone=user.phone)
    assert r.status_code == 200, r.text


async def _account_deleted(db_env: DbEnv, user: User) -> None:
    r = await user.delete_account(confirm_balance=True)
    assert r.status_code == 204, r.text


@pytest.mark.parametrize(
    "end",
    [
        _logout,
        _login_replaces,
        _revoked_from_another_device,
        _revoke_others,
        _password_changed_elsewhere,
        _password_reset,
        _device_mismatch,
        _refresh_reuse,
        _account_deleted,
    ],
)
async def test_a_revoked_session_loses_its_subscription(db_env: DbEnv, world: World, end) -> None:
    await subscribe(world.bob)
    kept = await subscribe(world.carol)
    await end(db_env, world.bob)
    assert await subscriptions(db_env) == [(world.carol.id, kept.endpoint)]


async def test_deleting_an_account_with_queued_notices(db_env: DbEnv, world: World) -> None:
    await subscribe_all(world)
    std = await standard(world)
    assert (await world.alice.post(world.url(std.event, "/finalize"))).status_code == 200
    assert "bob" in {name for name, _, _ in await notices(db_env, world)}
    await _account_deleted(db_env, world.bob)
    assert "bob" not in {name for name, _, _ in await notices(db_env, world)}
    assert world.bob.id not in {user for user, _ in await subscriptions(db_env)}


async def test_the_operators_own_server_is_named(make_api) -> None:
    other = "https://other.example.org"
    api = await make_api(
        clock=FixedClock(),
        push_allowed_origins=f"{ORIGIN},{other}",
        push_app_origin=other,
        push_transport=FakePush(),
    )
    world = await make_world(Users(api))
    assert await status(world.bob) == {
        "enabled": True,
        "subscribed": False,
        "servers": [ORIGIN, other],
        "app_server": other,
    }


@pytest.mark.parametrize(
    ("allowed", "own"),
    [
        (None, ORIGIN),
        (ORIGIN, "https://secret-value.example.org"),
        (ORIGIN, f"{ORIGIN}/"),
        (ORIGIN, "http://push.example.org"),
    ],
)
async def test_an_own_server_that_is_not_allowed_stops_the_start(
    make_api, allowed: str | None, own: str
) -> None:
    with pytest.raises(StartupConfigError) as excinfo:
        await make_api(clock=FixedClock(), push_allowed_origins=allowed, push_app_origin=own)
    assert "OPENDONG_PUSH_APP_ORIGIN" in str(excinfo.value)
    assert "secret-value" not in str(excinfo.value)


async def test_removing_a_session_row_takes_the_subscription_along(db_env: DbEnv) -> None:
    """Nothing deletes sessions today; a later purge must not fail on these tables."""
    rows = await admin_query(
        db_env.admin_url,
        "SELECT conrelid::regclass::text, confrelid::regclass::text, confdeltype::text "
        "FROM pg_constraint WHERE contype = 'f' "
        "AND conrelid IN ('push_subscriptions'::regclass, 'push_outbox'::regclass) ORDER BY 1",
    )
    assert rows == [
        ("push_outbox", "push_subscriptions", "c"),
        ("push_subscriptions", "sessions", "c"),
    ]
