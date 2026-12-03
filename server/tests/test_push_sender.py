"""The background sender against a fake push server (ADR-0008, "Delivery"). Nothing here opens
a network connection."""

import asyncio
import logging
import ssl

import httpx
import pytest

from app.push.endpoint import PushOrigins
from app.push.sender import PushSender
from tests.conftest import DbEnv, admin_query
from tests.events_helpers import FixedClock, World, make_world
from tests.groups_helpers import Users
from tests.ledger_helpers import Standard, standard
from tests.push_helpers import (
    ORIGIN,
    FakePush,
    Subscriber,
    notices,
    subscribe,
    subscriptions,
)


@pytest.fixture
def server() -> FakePush:
    return FakePush()


@pytest.fixture
async def world(make_api, server: FakePush) -> World:
    api = await make_api(clock=FixedClock(), push_allowed_origins=ORIGIN, push_transport=server)
    return await make_world(Users(api))


def _sender(world: World) -> PushSender:
    return world.alice.api.app.state.push_sender


async def _queued(world: World) -> tuple[Standard, Subscriber]:
    """One notice, for Bob's phone."""
    phone = await subscribe(world.bob)
    std = await standard(world)
    assert (await world.alice.post(world.url(std.event, "/finalize"))).status_code == 200
    return std, phone


async def _row(db_env: DbEnv) -> tuple[bool, int, bool]:
    """(sent, attempts, waits for later) of the one outbox row."""
    ((sent, attempts, later),) = await admin_query(
        db_env.admin_url,
        "SELECT sent_at IS NOT NULL, attempts, next_attempt_at > now() FROM push_outbox",
    )
    return sent, attempts, later


async def _due(db_env: DbEnv) -> None:
    await admin_query(db_env.admin_url, "UPDATE push_outbox SET next_attempt_at = now()")


async def test_a_message_is_posted_encrypted_to_the_exact_endpoint(
    db_env: DbEnv, world: World, server: FakePush
) -> None:
    std, phone = await _queued(world)
    assert await _sender(world).send_once() == 1
    (request,) = server.requests
    assert request.method == "POST" and str(request.url) == phone.endpoint
    assert request.headers["ttl"] == "86400"
    assert request.headers["content-encoding"] == "aes128gcm"
    assert "authorization" not in request.headers and "cookie" not in request.headers
    assert phone.payload(request) == {
        "v": 1,
        "kind": "event_finalized",
        "group_id": world.group["id"],
        "id": std.event["id"],
    }
    assert await _row(db_env) == (True, 1, True)
    (body,) = server.bodies
    assert body.closed and not body.read
    assert await _sender(world).send_once() == 0


async def test_the_claim_is_committed_before_the_request(
    db_env: DbEnv, world: World, server: FakePush
) -> None:
    await _queued(world)
    seen = []

    async def look(_: httpx.Request) -> None:
        seen.append(await _row(db_env))

    server.before = look
    await _sender(world).send_once()
    assert seen == [(False, 1, True)]


@pytest.mark.parametrize("answer", [200, 201, 202, 204, 301, 302, 307, 400, 401, 403, 413])
async def test_delivered_or_given_up(
    db_env: DbEnv, world: World, server: FakePush, answer: int
) -> None:
    await _queued(world)
    server.answer = answer
    await _sender(world).send_once()
    assert await _row(db_env) == (True, 1, True)
    assert len(server.requests) == 1  # a redirect is not followed
    assert len(await subscriptions(db_env)) == 1


@pytest.mark.parametrize("answer", [404, 410])
async def test_a_gone_endpoint_removes_the_subscription(
    db_env: DbEnv, world: World, server: FakePush, answer: int
) -> None:
    await _queued(world)
    server.answer = answer
    await _sender(world).send_once()
    assert await subscriptions(db_env) == []
    assert await notices(db_env, world) == []


@pytest.mark.parametrize("answer", [404, 410])
async def test_a_new_endpoint_survives_the_answer_for_the_old_one(
    db_env: DbEnv, world: World, server: FakePush, answer: int
) -> None:
    _, old = await _queued(world)
    new = Subscriber()

    async def resubscribe(_: httpx.Request) -> None:
        await subscribe(world.bob, new)

    server.before, server.answer = resubscribe, answer
    await _sender(world).send_once()
    assert [str(request.url) for request in server.requests] == [old.endpoint]
    assert await subscriptions(db_env) == [(world.bob.id, new.endpoint)]


@pytest.mark.parametrize(
    "answer",
    [
        408,
        429,
        500,
        502,
        503,
        httpx.ConnectError("refused"),
        httpx.ReadTimeout("slow"),
        ssl.SSLCertVerificationError("bad certificate"),
        OSError("unreachable"),
        RuntimeError("anything"),
    ],
    ids=lambda a: str(a) if isinstance(a, int) else type(a).__name__,
)
async def test_tried_again_at_most_five_times(
    db_env: DbEnv, world: World, server: FakePush, answer: int | Exception
) -> None:
    await _queued(world)
    server.answer = answer
    for attempt in range(1, 5):
        assert await _sender(world).send_once() == 1
        assert await _row(db_env) == (False, attempt, True)
        assert await _sender(world).send_once() == 0  # not due yet
        await _due(db_env)
    assert await _sender(world).send_once() == 1
    assert await _row(db_env) == (True, 5, True)
    await _due(db_env)
    assert await _sender(world).send_once() == 0
    assert len(server.requests) == 5
    assert len(await subscriptions(db_env)) == 1


async def test_the_delays_grow(db_env: DbEnv, world: World, server: FakePush) -> None:
    await _queued(world)
    server.answer = 503
    delays = []
    for _ in range(4):
        await _sender(world).send_once()
        ((seconds,),) = await admin_query(
            db_env.admin_url,
            "SELECT extract(epoch FROM next_attempt_at - now()) FROM push_outbox",
        )
        delays.append(float(seconds))
        await _due(db_env)
    assert delays == sorted(delays) and delays[0] > 30 and delays[-1] < 24 * 3600


async def test_the_timeout_bounds_the_whole_attempt(
    db_env: DbEnv, world: World, server: FakePush
) -> None:
    await _queued(world)
    sender = _sender(world)
    sender.timeout, server.delay = 0.05, 30
    async with asyncio.timeout(5):
        await sender.send_once()
    assert await _row(db_env) == (False, 1, True)


async def test_a_removed_origin_is_not_called(
    db_env: DbEnv, world: World, server: FakePush
) -> None:
    await _queued(world)
    _sender(world).origins = PushOrigins(("https://other.example.org",))
    await _sender(world).send_once()
    assert server.requests == []
    assert await _row(db_env) == (True, 1, True)


async def test_nothing_of_a_delivery_is_logged(
    world: World, server: FakePush, caplog: pytest.LogCaptureFixture
) -> None:
    std, phone = await _queued(world)
    second = await subscribe(world.carol)
    assert (await world.alice.post(world.url(std.event, "/reopen"))).status_code == 200
    assert (await world.alice.post(world.url(std.event, "/finalize"))).status_code == 200
    server.answer = httpx.ConnectError(f"cannot reach {phone.endpoint}")
    caplog.set_level(logging.DEBUG)
    caplog.clear()
    assert await _sender(world).send_once() == 2
    # Not SQLAlchemy's: at DEBUG it logs result rows, a level no setting of the server turns on.
    messages = [r.getMessage() for r in caplog.records if not r.name.startswith("sqlalchemy")]
    assert "push delivery failed (ConnectError)" in messages
    text = "\n".join(messages)
    secrets_ = [world.group["id"], std.event["id"], world.bob.id]
    for subscriber in (phone, second):
        secrets_ += [subscriber.endpoint, subscriber.p256dh, subscriber.auth]
    for value in secrets_:
        assert value not in text


async def test_the_real_transport_verifies_and_ignores_the_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:1")
    monkeypatch.setenv("ALL_PROXY", "http://127.0.0.1:1")
    sender = PushSender(None, PushOrigins((ORIGIN,)))
    try:
        assert type(sender.transport) is httpx.AsyncHTTPTransport
        pool = sender.transport._pool
        assert type(pool).__name__ == "AsyncConnectionPool"  # not a proxy pool
        assert pool._ssl_context.verify_mode == ssl.CERT_REQUIRED
        assert pool._ssl_context.check_hostname is True
    finally:
        await sender.aclose()


async def test_the_task_survives_a_failing_round_and_stops(
    world: World, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    sender = _sender(world)
    rounds = asyncio.Event()
    calls = []

    async def failing() -> int:
        calls.append(1)
        if len(calls) == 3:
            rounds.set()
        raise OSError("postgresql://secret-value")

    monkeypatch.setattr(sender, "send_once", failing)
    caplog.set_level(logging.WARNING, logger="opendong.push")
    task = asyncio.create_task(sender.run(0.001))
    async with asyncio.timeout(5):
        await rounds.wait()
    task.cancel()
    await asyncio.wait([task])
    assert task.cancelled()
    assert "push round failed (OSError)" in caplog.text
    assert "secret-value" not in caplog.text


async def test_a_hanging_round_is_cut_off(
    world: World, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    sender = _sender(world)
    again = asyncio.Event()
    calls = []

    async def hanging() -> int:
        calls.append(1)
        if len(calls) > 1:
            again.set()
        await asyncio.Event().wait()
        return 0

    monkeypatch.setattr(sender, "send_once", hanging)
    caplog.set_level(logging.WARNING, logger="opendong.push")
    task = asyncio.create_task(sender.run(0.001, round_timeout=0.01))
    async with asyncio.timeout(5):
        await again.wait()
    task.cancel()
    await asyncio.wait([task])
    assert task.cancelled()
    assert "push round failed (TimeoutError)" in caplog.text


async def test_the_task_runs_with_the_app(world: World) -> None:
    task = world.alice.api.app.state.push_task
    assert task.get_name() == "push-sender" and not task.done()
