"""What keeps one row from getting another's object signed or deleted (security review of
0009): the rules of ``users.avatar_key``, the prefix check before an immediate deletion, and
an upload whose end is unknown."""

import logging
import traceback
import uuid
from contextlib import asynccontextmanager

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.db import user_session
from app.errors import CHECK_VIOLATIONS, unauthenticated
from tests.conftest import PASSWORD, DbEnv, admin_query
from tests.events_helpers import FixedClock, World, make_world
from tests.expenses_helpers import (
    Sm,
    add,
    as_replica,
    attach,
    drop_receipt,
    object_keys,
    queued,
    remove,
    upload,
)
from tests.groups_helpers import User, Users, error
from tests.test_profile_avatar import png_with_metadata


@pytest.fixture
async def world(make_api) -> World:
    return await make_world(Users(await make_api(clock=FixedClock())))


@pytest.fixture
async def event(world: World) -> dict:
    return await world.event(world.alice, ("alice", "bob"))


def _store(world: World):
    return world.alice.api.store


def _queue(world: World):
    return world.alice.api.app.state.profile.deletes


async def _put_avatar(user: User):
    return await user.api.client.put(
        "/v1/me/avatar",
        files={"file": ("a.png", png_with_metadata((32, 32)), "image/png")},
        headers=user.api.bearer(user.tokens),
    )


async def _avatar_key(db_env: DbEnv, user: User) -> str | None:
    ((key,),) = await admin_query(
        db_env.admin_url, "SELECT avatar_key FROM users WHERE id = :u", u=user.id
    )
    return key


async def _set_own_avatar_key(sm: Sm, user: User, key: str) -> None:
    """What injected SQL can do: the app role, as ``user``, on the own row."""
    async with user_session(uuid.UUID(user.id), sessionmaker=sm) as s:
        await s.execute(
            text("UPDATE users SET avatar_key = :k WHERE id = :u"), {"k": key, "u": user.id}
        )


# ---------------------------------------------------------------- the rules of the column
_NAME = "11111111-1111-4111-8111-111111111111"
MALFORMED = [
    f"receipts/{_NAME}.jpg",
    "avatars/x.jpg",
    "k",
    "",
    f"avatars/{_NAME}.png",
    f"avatars/{_NAME}.jpg\n",
    f"x/avatars/{_NAME}.jpg",
    f"avatars/../receipts/{_NAME}.jpg",
    f"avatars/{_NAME.replace('1', 'A')}.jpg",
]


def _long(value: str) -> list[str]:
    """The value, unless it is so short that any traceback contains it."""
    return [value] if len(value) > 8 else []


def _assert_says_nothing(excinfo, *secrets: str) -> None:
    """What a 500 would put into the log: the exception, its causes and their tracebacks."""
    logged = "".join(traceback.format_exception(excinfo.value))
    for secret in ("Failing row", *secrets):
        assert secret not in logged, secret
    assert excinfo.value.orig.__cause__.detail is None


@pytest.mark.parametrize("value", MALFORMED)
async def test_the_app_role_stores_no_other_form_of_key(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, value: str
) -> None:
    assert (await _put_avatar(world.bob)).status_code == 200
    before = await _avatar_key(db_env, world.bob)
    with pytest.raises(DBAPIError) as excinfo:
        await _set_own_avatar_key(app_sessionmaker, world.bob, value)
    cause = excinfo.value.orig.__cause__
    assert cause.constraint_name == "users_avatar_key_check"
    assert cause.constraint_name not in CHECK_VIOLATIONS  # so a 500
    # Nothing of the row: no phone number, no password hash, no key.
    _assert_says_nothing(excinfo, world.bob.phone, "$argon2", before, *_long(value))
    assert await _avatar_key(db_env, world.bob) == before


async def test_only_row_level_security_keeps_the_row_out_of_the_error(
    db_env: DbEnv, world: World
) -> None:
    """Postgres leaves "Failing row contains" and "Key (...) already exists" out when row-level
    security applies to the role. The control: the superuser, who bypasses it, gets the row.
    So the errors above stay silent only while users keeps its row-level security."""
    with pytest.raises(DBAPIError) as excinfo:
        await admin_query(
            db_env.admin_url,
            "UPDATE users SET avatar_key = 'avatars/x.jpg' WHERE id = :u",
            u=world.bob.id,
        )
    detail = excinfo.value.orig.__cause__.detail
    assert detail.startswith("Failing row contains") and world.bob.phone in detail
    assert await admin_query(
        db_env.admin_url,
        "SELECT relrowsecurity, relforcerowsecurity FROM pg_class WHERE oid = 'users'::regclass",
    ) == [(True, True)]


async def test_the_key_of_a_receipt_cannot_become_an_avatar(
    db_env: DbEnv, world: World, event: dict, app_sessionmaker: Sm
) -> None:
    await attach(world.alice, world, event, await add(world.alice, world, event))
    (receipt,) = await object_keys(db_env)
    with pytest.raises(DBAPIError) as excinfo:
        await _set_own_avatar_key(app_sessionmaker, world.bob, receipt)
    _assert_says_nothing(excinfo, receipt, world.bob.phone)
    assert await _avatar_key(db_env, world.bob) is None
    # So nothing Bob does with an avatar reaches the receipt.
    assert (await _put_avatar(world.bob)).status_code == 200
    assert (await world.bob.delete("/v1/me/avatar")).status_code == 204
    assert list(_store(world).objects) == [receipt]


async def test_the_avatar_of_another_user_cannot_be_taken(
    db_env: DbEnv, world: World, app_sessionmaker: Sm
) -> None:
    assert (await _put_avatar(world.alice)).status_code == 200
    theirs = await _avatar_key(db_env, world.alice)
    with pytest.raises(DBAPIError, match="users_avatar_key") as excinfo:
        await _set_own_avatar_key(app_sessionmaker, world.bob, theirs)
    _assert_says_nothing(excinfo, theirs, world.bob.phone)
    assert await _avatar_key(db_env, world.bob) is None
    assert (await _put_avatar(world.bob)).status_code == 200
    own = await _avatar_key(db_env, world.bob)
    with pytest.raises(DBAPIError, match="users_avatar_key"):
        await _set_own_avatar_key(app_sessionmaker, world.bob, theirs)
    assert await _avatar_key(db_env, world.bob) == own
    r = await world.bob.api.client.post(
        "/v1/me/delete", json={"password": PASSWORD}, headers=world.bob.api.bearer(world.bob.tokens)
    )
    assert r.status_code == 204, r.text
    assert list(_store(world).objects) == [theirs]
    assert await _avatar_key(db_env, world.alice) == theirs and await queued(db_env) == []


async def test_the_check_and_the_unique_index_hold_for_every_writer(
    db_env: DbEnv, world: World
) -> None:
    """Also for the superuser with triggers off."""
    set_key = "UPDATE users SET avatar_key = :k WHERE id = :u"
    with pytest.raises(DBAPIError, match="users_avatar_key_check"):
        await as_replica(db_env, (set_key, {"k": "avatars/x.jpg", "u": world.bob.id}))
    key = f"avatars/{uuid.uuid4()}.jpg"
    with pytest.raises(DBAPIError, match="users_avatar_key"):
        await as_replica(
            db_env,
            (set_key, {"k": key, "u": world.bob.id}),
            (set_key, {"k": key, "u": world.alice.id}),
        )
    assert await admin_query(
        db_env.admin_url, "SELECT indexdef FROM pg_indexes WHERE indexname = 'users_avatar_key'"
    ) == [
        (
            "CREATE UNIQUE INDEX users_avatar_key ON public.users USING btree (avatar_key) "
            "WHERE (avatar_key IS NOT NULL)",
        )
    ]


# ---------------------------------------------------------------- before an immediate delete
async def _delete_account(user: User):
    return await user.api.client.post(
        "/v1/me/delete", json={"password": PASSWORD}, headers=user.api.bearer(user.tokens)
    )


async def _remove_avatar(user: User):
    return await user.delete("/v1/me/avatar")


@pytest.mark.parametrize(
    "operation",
    [_put_avatar, _remove_avatar, _delete_account],
    ids=["replace", "remove", "account"],
)
@pytest.mark.parametrize("foreign", ["receipts/{}.jpg", "x/avatars/{}.jpg"])
async def test_the_profile_deletes_nothing_but_an_avatar(
    db_env: DbEnv,
    world: World,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    operation,
    foreign: str,
) -> None:
    """The constraints keep such a value out of the column; the query is replaced to show what
    the service does if one came back all the same."""
    value = foreign.format(uuid.uuid4())
    await _store(world).put(value, b"somebody else's", "image/jpeg")
    monkeypatch.setattr(
        "app.me.profile._LOCK_LIVE_USER",
        text(
            f"SELECT CAST('{value}' AS text) AS avatar_key FROM users "  # noqa: S608
            "WHERE id = :id AND deleted_at IS NULL FOR NO KEY UPDATE"
        ),
    )
    caplog.set_level(logging.DEBUG)
    assert (await operation(world.bob)).status_code in (200, 204)
    assert value in _store(world).objects
    assert await queued(db_env) == []
    assert "unexpected form" in caplog.text
    assert value not in "\n".join(r.getMessage() for r in caplog.records if r.name != "httpx")


@pytest.mark.parametrize(
    ("statement", "how"), [("_DROP_RECEIPT", "receipt"), ("_DROP_ALL_RECEIPTS", "expense")]
)
async def test_a_receipt_deletion_deletes_nothing_but_a_receipt(
    db_env: DbEnv,
    world: World,
    event: dict,
    monkeypatch: pytest.MonkeyPatch,
    statement: str,
    how: str,
) -> None:
    expense = await attach(world.alice, world, event, await add(world.alice, world, event))
    (real,) = await object_keys(db_env)
    assert (await _put_avatar(world.bob)).status_code == 200
    avatar = await _avatar_key(db_env, world.bob)
    one = "AND id = :r " if statement == "_DROP_RECEIPT" else ""
    monkeypatch.setattr(
        f"app.expenses.service.{statement}",
        text(
            "DELETE FROM expense_receipts "  # noqa: S608
            f"WHERE group_id = :g AND event_id = :e AND expense_id = :x {one}"
            f"RETURNING CAST('{avatar}' AS text)"
        ),
    )
    if how == "receipt":
        r = await drop_receipt(world.alice, world, event, expense, expense["receipts"][0]["id"])
        assert r.status_code == 200, r.text
    else:
        assert (await remove(world.alice, world, event, expense)).status_code == 204
    assert avatar in _store(world).objects
    # The database queued the real key; the sweeper takes care of it.
    assert await queued(db_env) == [real]
    assert await _queue(world).sweep_once() == 1
    assert list(_store(world).objects) == [avatar]


# ---------------------------------------------------------------- the end of an upload unknown
def _queueing_fails(world: World) -> None:
    async def cannot_queue(key: str) -> None:
        raise ConnectionError(f"database down, secret detail about {key}")

    _queue(world).add = cannot_queue


def _assert_only_the_class_is_logged(caplog: pytest.LogCaptureFixture) -> None:
    messages = [r.getMessage() for r in caplog.records if r.name == "opendong.storage"]
    assert "could not queue an unused object (ConnectionError)" in messages
    assert not any("secret detail" in m or ".jpg" in m for m in messages)


@pytest.mark.parametrize("committed", [True, False], ids=["committed", "not_committed"])
async def test_a_receipt_stays_when_the_commit_and_the_queueing_fail(
    db_env: DbEnv,
    world: World,
    event: dict,
    caplog: pytest.LogCaptureFixture,
    committed: bool,
) -> None:
    """The connection drops during COMMIT: queueing fails for the same reason. The row may
    be there, so the object is kept; at worst it is an orphan."""
    expense = await add(world.alice, world, event)
    service = world.alice.api.app.state.expenses
    real = service._event

    @asynccontextmanager
    async def commit_fails(member, event_id, *, write):
        async with real(member, event_id, write=write) as context:
            yield context
            if write and not committed:
                raise ConnectionError("database connection lost")  # rolls back
        if write:
            raise ConnectionError("database connection lost")

    service._event = commit_fails
    _queueing_fails(world)
    with pytest.raises(ConnectionError, match="connection lost"):
        await upload(world.alice, world, event, expense)
    assert len(_store(world).objects) == 1
    assert await object_keys(db_env) == (list(_store(world).objects) if committed else [])
    _assert_only_the_class_is_logged(caplog)


@pytest.mark.parametrize("committed", [True, False], ids=["committed", "not_committed"])
async def test_an_avatar_stays_when_the_commit_and_the_queueing_fail(
    db_env: DbEnv, world: World, caplog: pytest.LogCaptureFixture, committed: bool
) -> None:
    profile = world.bob.api.app.state.profile
    swap = profile._swap_avatar

    async def commit_fails(user_id, key):
        if committed:
            await swap(user_id, key)
        raise ConnectionError("database connection lost")

    profile._swap_avatar = commit_fails
    _queueing_fails(world)
    with pytest.raises(ConnectionError, match="connection lost"):
        await _put_avatar(world.bob)
    (key,) = _store(world).objects
    assert await _avatar_key(db_env, world.bob) == (key if committed else None)
    _assert_only_the_class_is_logged(caplog)


async def test_a_refused_receipt_is_deleted_when_it_cannot_be_queued(
    db_env: DbEnv, world: World, event: dict, caplog: pytest.LogCaptureFixture
) -> None:
    """The second check refused inside its transaction: no row can point to the object."""
    expense = await add(world.alice, world, event)
    decoder = world.alice.api.app.state.expenses.decoder
    run = decoder.run

    async def close_the_event_first(process, data):
        r = await world.alice.post(world.url(event, "/finalize"))
        assert r.status_code == 200, r.text
        return await run(process, data)

    decoder.run = close_the_event_first
    _queueing_fails(world)
    assert error(await upload(world.alice, world, event, expense)) == (409, "not_editable")
    assert _store(world).objects == {} and await object_keys(db_env) == []
    _assert_only_the_class_is_logged(caplog)


async def test_a_refused_avatar_is_deleted_when_it_cannot_be_queued(
    world: World, caplog: pytest.LogCaptureFixture
) -> None:
    async def account_gone(user_id, key):
        raise unauthenticated()  # as from inside the transaction

    world.bob.api.app.state.profile._swap_avatar = account_gone
    _queueing_fails(world)
    assert error(await _put_avatar(world.bob)) == (401, "unauthenticated")
    assert _store(world).objects == {}
    _assert_only_the_class_is_logged(caplog)
