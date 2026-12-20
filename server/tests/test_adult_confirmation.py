"""The per-user 18+ confirmation (migration 0029): the /me endpoints, the flag, the rule for the
rooms of the level ``adult``, and the database side as the application role (not the superuser).
No 18+ text is in here: the fake game only has the level."""

import asyncio
import uuid
from types import SimpleNamespace

import pytest
from alembic import command
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db import tenant_session, user_session
from app.errors import ApiError
from app.games.service import GameService
from tests.conftest import AuthApi, DbEnv, admin_query, alembic_config, set_enforcement, wipe
from tests.games_helpers import (
    World,
    act,
    adult_engine,
    confirm_adult,
    get_room,
    join,
    make_world,
    open_room,
    start,
    withdraw_adult,
)
from tests.groups_helpers import error
from tests.test_migrations import _schema

Sm = async_sessionmaker[AsyncSession]
ME = "/v1/me/adult-confirmation"
AT = "SELECT adult_confirmed_at FROM users WHERE id = :u"


@pytest.fixture(autouse=True)
async def clean(db_env: DbEnv):
    yield
    await set_enforcement(db_env.admin_url, False)
    await wipe(db_env.admin_url, "TRUNCATE game_rooms CASCADE")


@pytest.fixture
async def w(api: AuthApi) -> World:
    world = await make_world(api)
    adult_engine(world)
    return world


async def me(w: World, user) -> dict:  # noqa: ANN001
    r = await user.get("/v1/me")
    assert r.status_code == 200, r.text
    return r.json()


async def stamp(w: World, user) -> object:  # noqa: ANN001
    return (await w.api.sql(AT, u=uuid.UUID(user.id)))[0][0]


# ---------------------------------------------------------------- the endpoints and the flag
async def test_me_shows_the_flag_and_it_follows_confirm_and_withdraw(w: World) -> None:
    assert (await me(w, w.bob))["adult_confirmed"] is False
    r = await w.bob.post(ME, {"confirm": True})
    assert r.status_code == 200 and r.json()["adult_confirmed"] is True
    assert (await me(w, w.bob))["adult_confirmed"] is True
    assert (await me(w, w.carol))["adult_confirmed"] is False  # nobody else is touched
    r = await w.bob.delete(ME)
    assert r.status_code == 200 and r.json()["adult_confirmed"] is False
    assert (await me(w, w.bob))["adult_confirmed"] is False
    # A withdrawal without a confirmation is fine too.
    assert (await w.bob.delete(ME)).status_code == 200


async def test_confirming_again_keeps_the_first_time(w: World) -> None:
    await confirm_adult(w.bob)
    first = await stamp(w, w.bob)
    assert first is not None
    await asyncio.sleep(0.05)
    await confirm_adult(w.bob)
    assert await stamp(w, w.bob) == first
    await withdraw_adult(w.bob)
    assert await stamp(w, w.bob) is None
    await confirm_adult(w.bob)
    assert await stamp(w, w.bob) not in (None, first)  # a new confirmation, a new time


@pytest.mark.parametrize(
    "body", [{"confirm": False}, {}, {"confirm": "yes"}, {"confirm": True, "x": 1}]
)
async def test_only_confirm_true_is_accepted(w: World, body: dict) -> None:
    assert (await w.bob.post(ME, body)).status_code in (400, 422)
    assert (await me(w, w.bob))["adult_confirmed"] is False


async def test_the_endpoints_need_a_signed_in_user(w: World) -> None:
    assert error(await w.api.client.post(ME, json={"confirm": True})) == (401, "unauthenticated")
    assert error(await w.api.client.delete(ME)) == (401, "unauthenticated")


async def test_login_and_signup_carry_the_flag(w: World, api: AuthApi) -> None:
    await confirm_adult(w.bob)
    r = await api.login(phone=w.bob.phone)
    assert r.status_code == 200 and r.json()["user"]["adult_confirmed"] is True


# ---------------------------------------------------------------- rooms of the level adult
async def test_opening_an_adult_room_needs_the_callers_confirmation(w: World) -> None:
    body = {"game": "fake", "level": "adult", "options": {}}
    r = await w.alice.post(f"{w.base()}/rooms", body)
    assert error(r) == (403, "adult_confirmation_required")
    await confirm_adult(w.bob)  # another member's confirmation does not count for alice
    assert error(await w.alice.post(f"{w.base()}/rooms", body)) == (
        403,
        "adult_confirmation_required",
    )
    assert (await w.api.sql("SELECT count(*) FROM game_rooms"))[0][0] == 0
    await confirm_adult(w.alice)
    assert (await open_room(w, w.alice, level="adult"))["level"] == "adult"


async def test_a_family_room_needs_no_confirmation(w: World) -> None:
    assert (await open_room(w, w.alice))["level"] == "family"


async def test_joining_an_adult_room_needs_the_joiners_confirmation(w: World) -> None:
    await confirm_adult(w.alice)
    room = await open_room(w, w.alice, level="adult")
    r = await join(w, w.bob, room, expect=403)
    assert error(r) == (403, "adult_confirmation_required")
    await confirm_adult(w.bob)
    assert len((await join(w, w.bob, room)).json()["players"]) == 2


async def test_a_dependent_never_joins_an_adult_room(w: World) -> None:
    await confirm_adult(w.alice)
    room = await open_room(w, w.alice, level="adult")
    r = await join(w, w.alice, room, w.kid, expect=403)
    assert error(r) == (403, "level_not_allowed")
    players = (await w.alice.get(f"{w.base()}/rooms/{room['id']}")).json()["players"]
    assert len(players) == 1


async def test_a_guest_never_joins_an_adult_room(w: World) -> None:
    await confirm_adult(w.alice)
    room = await open_room(w, w.alice, level="adult")
    r = await w.alice.post(f"{w.base()}/rooms/{room['id']}/guests", {"name": "Guest"})
    assert error(r) == (403, "level_not_allowed")


async def test_start_checks_every_player_and_a_withdrawal_blocks_it(w: World) -> None:
    for user in (w.alice, w.bob):
        await confirm_adult(user)
    room = await open_room(w, w.alice, level="adult")
    await join(w, w.bob, room)
    await withdraw_adult(w.bob)  # after bob joined
    r = await start(w, w.alice, room, expect=403)
    assert error(r) == (403, "adult_confirmation_required")
    got = (await w.alice.get(f"{w.base()}/rooms/{room['id']}")).json()
    assert got["status"] == "lobby" and len(got["players"]) == 2  # nothing was deleted
    await confirm_adult(w.bob)
    assert (await start(w, w.alice, room)).json()["status"] == "playing"


async def test_the_host_who_withdraws_cannot_start_either(w: World) -> None:
    for user in (w.alice, w.bob):
        await confirm_adult(user)
    room = await open_room(w, w.alice, level="adult")
    await join(w, w.bob, room)
    await withdraw_adult(w.alice)
    assert error(await start(w, w.alice, room, expect=403)) == (403, "adult_confirmation_required")
    assert (await w.alice.get(f"{w.base()}/rooms")).json()["rooms"][0]["id"] == room["id"]


async def test_a_running_adult_room_survives_a_withdrawal(w: World) -> None:
    for user in (w.alice, w.bob):
        await confirm_adult(user)
    room = await open_room(w, w.alice, level="adult")
    await join(w, w.bob, room)
    await start(w, w.alice, room)
    await withdraw_adult(w.bob)
    got = await w.bob.get(f"{w.base()}/rooms/{room['id']}")
    assert got.status_code == 200 and got.json()["status"] == "playing"


async def test_a_running_adult_room_shows_its_game_only_to_a_confirmed_caller(w: World) -> None:
    for user in (w.alice, w.bob):
        await confirm_adult(user)
    room = await open_room(w, w.alice, level="adult")
    await join(w, w.bob, room)
    assert (await start(w, w.alice, room)).json()["view"] is not None
    # Carol is in the group and only watches: the room is there, its cards are not.
    seen = (await get_room(w, w.carol, room)).json()
    assert seen["status"] == "playing" and seen["view"] is None
    await confirm_adult(w.carol)
    assert (await get_room(w, w.carol, room)).json()["view"] is not None
    # A player who withdraws sees nothing either, in a read and in the answer of an action.
    await withdraw_adult(w.bob)
    assert (await get_room(w, w.bob, room)).json()["view"] is None
    acted = await act(w, w.bob, room, w.b)
    assert acted.status_code == 200 and acted.json()["view"] is None
    assert (await get_room(w, w.alice, room)).json()["view"] is not None


async def test_a_running_family_room_is_shown_without_a_confirmation(w: World) -> None:
    room = await open_room(w, w.alice)
    await join(w, w.bob, room)
    await start(w, w.alice, room)
    assert (await get_room(w, w.carol, room)).json()["view"] is not None


async def test_start_refuses_a_player_the_roster_does_not_know() -> None:
    """``_settle`` takes such a player out first; the check of ``start`` holds without it."""
    me, gone = uuid.uuid4(), uuid.uuid4()
    person = SimpleNamespace(id=me, is_member=True, user_id=uuid.uuid4())
    room = SimpleNamespace(
        level="adult",
        status="lobby",
        host_id=me,
        players=[{"id": str(me), "left": False}, {"id": str(gone), "left": False}],
    )
    roster = SimpleNamespace(me=person, people={me: person})
    service = GameService(None, {}, lambda game, level: (), None)  # type: ignore[arg-type]
    with pytest.raises(ApiError) as refused:
        await service._op_start(SimpleNamespace(room=room, roster=roster))  # type: ignore[arg-type]
    assert (refused.value.status, refused.value.code) == (403, "adult_confirmation_required")
    assert room.status == "lobby"


# ---------------------------------------------------------------- the database, as the app role
async def test_the_app_role_reads_and_updates_only_its_own_flag(
    w: World, app_sessionmaker: Sm
) -> None:
    bob, carol = uuid.UUID(w.bob.id), uuid.UUID(w.carol.id)
    async with user_session(bob, sessionmaker=app_sessionmaker) as s:
        assert (await s.execute(text("SELECT adult_confirmed_at FROM users"))).all() == [(None,)]
        done = await s.execute(
            text("UPDATE users SET adult_confirmed_at = now() WHERE id = :id RETURNING id"),
            {"id": bob},
        )
        assert done.first() is not None
        # The row of someone else is not there: nothing is read and nothing is changed.
        other = await s.execute(
            text("UPDATE users SET adult_confirmed_at = now() WHERE id = :id RETURNING id"),
            {"id": carol},
        )
        assert other.first() is None
    assert await stamp(w, w.bob) is not None and await stamp(w, w.carol) is None


async def test_the_function_answers_only_for_members_of_the_group(
    w: World, app_sessionmaker: Sm
) -> None:
    for user in (w.alice, w.bob, w.dave):
        await confirm_adult(user)
    ids = [w.alice.id, w.bob.id, w.carol.id, w.dave.id]
    q = text("SELECT * FROM games_adult_confirmed(CAST(:ids AS uuid[]))")

    async def asked(user, group) -> set[str]:  # noqa: ANN001
        async with tenant_session(
            uuid.UUID(user.id), uuid.UUID(group["id"]), sessionmaker=app_sessionmaker
        ) as s:
            return {str(r) for r in (await s.execute(q, {"ids": ids})).scalars().all()}

    # Carol has not confirmed; dave confirmed but is not in group A.
    assert await asked(w.carol, w.group) == {w.alice.id, w.bob.id}
    assert await asked(w.dave, w.other) == {w.dave.id}
    # Not a member of the group of the session: nothing at all.
    async with user_session(uuid.UUID(w.dave.id), sessionmaker=app_sessionmaker) as s:
        assert (await s.execute(q, {"ids": ids})).all() == []


async def test_a_member_who_left_or_deleted_the_account_does_not_count(
    w: World, app_sessionmaker: Sm
) -> None:
    await confirm_adult(w.bob)
    await w.api.sql(
        "UPDATE group_people SET left_at = now() WHERE user_id = :u", u=uuid.UUID(w.bob.id)
    )
    q = text("SELECT * FROM games_adult_confirmed(CAST(:ids AS uuid[]))")
    async with tenant_session(
        uuid.UUID(w.alice.id), uuid.UUID(w.group["id"]), sessionmaker=app_sessionmaker
    ) as s:
        assert (await s.execute(q, {"ids": [w.bob.id]})).all() == []


# ---------------------------------------------------------------- the migration
@pytest.mark.usefixtures("no_receipts")
def test_migration_down_and_up(db_env: DbEnv) -> None:
    cfg, url = alembic_config(db_env.owner_url), db_env.admin_url
    schema = _schema(url)

    def column() -> list[tuple]:
        return asyncio.run(
            _query(
                url,
                "SELECT (SELECT count(*) FROM information_schema.columns "
                "WHERE table_name = 'users' AND column_name = 'adult_confirmed_at'), "
                "(SELECT count(*) FROM pg_proc WHERE proname = 'games_adult_confirmed')",
            )
        )

    assert column() == [(1, 1)]
    for _ in range(2):
        command.downgrade(cfg, "0028_games")
        assert column() == [(0, 0)]
        assert _schema(url) != schema
        command.upgrade(cfg, "head")
        assert column() == [(1, 1)]
        assert _schema(url) == schema


async def _query(url: str, sql: str) -> list[tuple]:
    return await admin_query(url, sql)


def test_the_chain_is_linear_and_in_order() -> None:
    from alembic.script import ScriptDirectory

    script = ScriptDirectory.from_config(alembic_config("postgresql://x"))
    assert len(script.get_heads()) == 1
    chain = [r.revision for r in script.walk_revisions()]
    assert chain[:5] == [
        "0030_gift_no_email",
        "0029_adult_confirmation",
        "0028_games",
        "0027_bearer_consent",
        "0026_activity_push",
    ]
    assert chain[5] == "0024_gift_codes"
