"""The four guards that keep payers in place (ADR-0006, test item 15) and the races around
them (item 14), through the API and in two raw sessions of the app role. Races are repeated."""

import asyncio

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.db import user_session
from tests.conftest import DbEnv, admin_query
from tests.events_helpers import FixedClock, World, make_world
from tests.expenses_helpers import (
    INSERT_PAYER,
    SOFT_DELETE,
    TOUCH,
    Sm,
    add,
    as_replica,
    base,
    changed,
    constraint,
    keys,
    lump,
    outcome,
    paid,
    put,
    raw_create,
    remove,
    run,
    stored,
    tenant,
    two_sessions,
    until_blocked,
    violations,
)
from tests.groups_helpers import Users, error

ROUNDS = range(5)


@pytest.fixture
async def world(make_api) -> World:
    return await make_world(Users(await make_api(clock=FixedClock())))


@pytest.fixture
async def event(world: World) -> dict:
    return await world.event(world.alice, ("alice", "bob", "carol", "child"))


async def _facts(db_env: DbEnv) -> list:
    """Everything a refused write must leave alone."""
    return [
        await admin_query(db_env.admin_url, f"SELECT t::text FROM {t} t ORDER BY 1")  # noqa: S608
        for t in ("users", "group_people", "events", "event_attendees", "event_guests")
    ] + await stored(db_env)


ATTENDANCE = {
    "delete": "DELETE FROM event_attendees WHERE event_id = :e AND person_id = :p",
    "person": "UPDATE event_attendees SET person_id = :other "
    "WHERE event_id = :e AND person_id = :p",
}
MEMBERSHIP = {
    "leave": "UPDATE group_people SET left_at = now() WHERE group_id = :g AND id = :p",
    "kind": "UPDATE group_people SET kind = 'dependent', user_id = NULL, role = NULL, "
    "display_name = 'x', guardian_person_id = :other WHERE group_id = :g AND id = :p",
    "user": "UPDATE group_people SET user_id = CAST(:stranger AS uuid) "
    "WHERE group_id = :g AND id = :p",
}
CANCEL = "UPDATE events SET status = 'cancelled' WHERE id = :e"


def _params(world: World, event: dict, expense: dict) -> dict:
    return keys(world, event, expense) | {
        "p": world.pid["bob"],
        "other": world.pid["dan"],
        "stranger": world.eve.id,
    }


@pytest.mark.parametrize("actor", ["app", "superuser"])
@pytest.mark.parametrize(
    ("statement", "name"),
    [
        (ATTENDANCE["delete"], "opendong_attendee_is_payer"),
        (ATTENDANCE["person"], "opendong_attendee_is_payer"),
        (MEMBERSHIP["leave"], "opendong_member_is_payer"),
        (MEMBERSHIP["kind"], "opendong_member_is_payer"),
        (MEMBERSHIP["user"], "opendong_member_is_payer"),
        (CANCEL, "opendong_event_has_expenses"),
    ],
    ids=["delete", "person", "leave", "kind", "user", "cancel"],
)
async def test_every_guard(
    db_env: DbEnv,
    world: World,
    event: dict,
    app_sessionmaker: Sm,
    statement: str,
    name: str,
    actor: str,
) -> None:
    expense = await add(world.alice, world, event, lump(world, {"bob": 10}))
    params = _params(world, event, expense)
    before = await _facts(db_env)

    async def write() -> None:
        if actor == "app":
            async with tenant(world, app_sessionmaker, "alice") as s:
                assert await run(s, statement, params) == 1
                raise _Done
        used = {k: v for k, v in params.items() if f":{k}" in statement}
        await admin_query(db_env.admin_url, statement, **used)

    with pytest.raises(DBAPIError) as excinfo:
        await write()
    if actor == "app" and statement in (MEMBERSHIP["kind"], MEMBERSHIP["user"]):
        # Since 0011 the application cannot change who a person is at all.
        assert "permission denied" in str(excinfo.value.orig)
    else:
        assert constraint(excinfo) == name
    assert await _facts(db_env) == before


class _Done(Exception):
    """Rolls a successful probe back."""


@pytest.mark.parametrize(
    "statement",
    [ATTENDANCE["delete"], MEMBERSHIP["leave"], CANCEL],
    ids=["delete", "leave", "cancel"],
)
async def test_the_guards_pass_once_the_expense_is_deleted(
    world: World, event: dict, app_sessionmaker: Sm, statement: str
) -> None:
    expense = await add(world.alice, world, event, lump(world, {"bob": 10}))
    assert (await remove(world.alice, world, event, expense)).status_code == 204
    with pytest.raises(_Done):
        async with tenant(world, app_sessionmaker, "alice") as s:
            assert await run(s, statement, _params(world, event, expense)) == 1
            raise _Done


async def test_what_the_guards_do_not_stop(world: World, event: dict, app_sessionmaker: Sm) -> None:
    expense = await add(world.alice, world, event, lump(world, {"bob": 10}))
    params = _params(world, event, expense)
    async with tenant(world, app_sessionmaker, "alice") as s:
        for statement in (
            "UPDATE event_attendees SET weight_override_permille = 5 "
            "WHERE event_id = :e AND person_id = :p",
            # Named in the SET list, unchanged.
            "UPDATE event_attendees SET person_id = person_id "
            "WHERE event_id = :e AND person_id = :p",
            "UPDATE group_people SET role = 'admin' WHERE group_id = :g AND id = :p",
            "UPDATE group_people SET left_at = left_at, role = role "
            "WHERE group_id = :g AND id = :p",
            "UPDATE events SET status = status, name = 'n' WHERE id = :e",
        ):
            assert await run(s, statement, params) == 1, statement


@pytest.mark.parametrize("gone", [False, True])
async def test_deleting_the_account_directly(
    db_env: DbEnv, world: World, event: dict, app_sessionmaker: Sm, gone: bool
) -> None:
    expense = await add(world.alice, world, event, lump(world, {"bob": 10}))
    if gone:
        assert (await remove(world.alice, world, event, expense)).status_code == 204
    before = await _facts(db_env)

    async def delete() -> None:
        async with user_session(world.bob.id, sessionmaker=app_sessionmaker) as s:
            assert await run(s, "UPDATE users SET deleted_at = now() WHERE id = :u",
                             {"u": world.bob.id}) == 1  # fmt: skip
            raise _Done

    if gone:
        with pytest.raises(_Done):
            await delete()
    else:
        with pytest.raises(DBAPIError) as excinfo:
            await delete()
        assert constraint(excinfo) == "opendong_member_is_payer"
    assert await _facts(db_env) == before


# ---------------------------------------------------------------- the release function
async def test_the_release_function_cannot_drop_a_payer(
    db_env: DbEnv, world: World, event: dict, app_sessionmaker: Sm
) -> None:
    """As if a bug had let a payer leave: the definer function is stopped too."""
    await add(world.alice, world, event, lump(world, {"bob": 10}))
    await as_replica(
        db_env,
        ("UPDATE group_people SET left_at = now() WHERE id = :p", {"p": world.pid["bob"]}),
    )
    before = await _facts(db_env)
    with pytest.raises(DBAPIError) as excinfo:
        async with tenant(world, app_sessionmaker, "alice") as s:
            await s.execute(text("SELECT events_release_left_people()"))
    assert constraint(excinfo) == "opendong_attendee_is_payer"
    assert await _facts(db_env) == before


async def test_the_release_function_cannot_cancel_an_event_with_expenses(
    db_env: DbEnv, world: World, app_sessionmaker: Sm
) -> None:
    """The impossible state of "Why a live-expense event always keeps an organizer": the
    organizer left, nobody with an account attends, and an expense is live."""
    event = await world.event(world.bob, ("bob", "carol"))
    await add(world.bob, world, event, lump(world, {"carol": 10}))
    await as_replica(
        db_env,
        ("DELETE FROM event_attendees WHERE person_id = :p", {"p": world.pid["carol"]}),
    )
    before = await _facts(db_env)
    r = await world.bob.leave(world.group)
    assert error(r) == (409, "event_has_expenses")
    assert await _facts(db_env) == before


async def _event_row(db_env: DbEnv, event: dict) -> tuple[str, str]:
    ((status, organizer),) = await admin_query(
        db_env.admin_url,
        "SELECT status, organizer_person_id::text FROM events WHERE id = :e",
        e=event["id"],
    )
    return status, organizer


@pytest.mark.parametrize("attends", [True, False])
async def test_an_organizer_who_paid_nothing_hands_over(
    db_env: DbEnv, world: World, attends: bool
) -> None:
    who = ("bob", "carol") if attends else ("carol",)
    event = await world.event(world.bob, who)
    await add(world.bob, world, event, lump(world, {"carol": 10}))
    assert (await world.bob.leave(world.group)).status_code == 204
    assert await _event_row(db_env, event) == ("scheduled", world.pid["carol"])
    assert await violations(db_env) == []


async def test_an_organizer_who_is_the_only_account_is_a_payer(db_env: DbEnv, world: World) -> None:
    # Bob's child attends too: it has no account and leaves with him.
    event = await world.event(world.bob, ("bob", "child"))
    expense = await add(world.bob, world, event, lump(world, {"bob": 10}))
    assert error(await world.bob.leave(world.group)) == (409, "member_is_payer")
    assert await _event_row(db_env, event) == ("scheduled", world.pid["bob"])
    # After the delete the event follows ADR-0005: nobody to hand it to, so it is cancelled,
    # and the deleted expense stays.
    assert (await remove(world.bob, world, event, expense)).status_code == 204
    assert (await world.bob.leave(world.group)).status_code == 204
    assert await _event_row(db_env, event) == ("cancelled", world.pid["bob"])
    assert await admin_query(db_env.admin_url, "SELECT count(*) FROM expenses") == [(1,)]


async def test_dependents_leave_with_a_member_who_paid_nothing(
    db_env: DbEnv, world: World, event: dict
) -> None:
    await add(world.alice, world, event, lump(world, {"carol": 10}))
    assert (await world.bob.leave(world.group)).status_code == 204
    assert await violations(db_env) == []
    assert await admin_query(db_env.admin_url, "SELECT count(*) FROM event_attendees") == [(2,)]


# ---------------------------------------------------------------- races through the API
def _answer(r) -> tuple[int, str | None]:
    assert r.status_code < 500, r.text
    return r.status_code, r.json().get("error") if r.status_code >= 400 else None


# The other request, and the two outcomes (create, other) that keep the rules.
RACES = {
    "leave": ({((201, None), (409, "member_is_payer")), ((400, "invalid_payer"), (204, None))}),
    "attendance": (
        {((201, None), (409, "attendee_is_payer")), ((400, "invalid_payer"), (200, None))}
    ),
    "cancel": ({((201, None), (409, "event_has_expenses")), ((409, "not_editable"), (200, None))}),
    "finalize": ({((201, None), (200, None)), ((409, "not_editable"), (200, None))}),
}


@pytest.mark.parametrize("round_", ROUNDS)
@pytest.mark.parametrize("operation", ["create", "update"])
@pytest.mark.parametrize("race", RACES)
async def test_a_new_payer_against(
    db_env: DbEnv, world: World, event: dict, race: str, operation: str, round_: int
) -> None:
    existing = await add(world.alice, world, event) if operation == "update" else None

    async def name_bob():
        if existing is None:
            return await world.alice.post(base(world, event), lump(world, {"bob": 10}))
        body = changed(existing, payers=paid(world, {"bob": 1000}))
        return await put(world.alice, world, event, existing, body)

    async def other():
        if race == "leave":
            return await world.bob.leave(world.group)
        if race == "attendance":
            body = {"attendees": world.attendees("alice", "carol")}
            return await world.alice.call("PUT", world.url(event, "/attendees"), body)
        return await world.alice.post(world.url(event, f"/{race}"))

    calls = [name_bob(), other()]
    if round_ % 2:
        calls.reverse()
    answers = [_answer(r) for r in await asyncio.gather(*calls)]
    if round_ % 2:
        answers.reverse()
    named, done = answers
    allowed = RACES[race]
    if operation == "update":
        named = (201, None) if named == (200, None) else named
        # The event already has a live expense, so it is never cancelled.
        if race == "cancel":
            allowed = {
                ((201, None), (409, "event_has_expenses")),
                ((409, "not_editable"), (409, "event_has_expenses")),
            }
    assert (named, done) in allowed
    assert await violations(db_env) == []


@pytest.mark.parametrize("round_", ROUNDS)
@pytest.mark.parametrize("same", [True, False])
async def test_two_creates_with_one_id(
    db_env: DbEnv, world: World, event: dict, same: bool, round_: int
) -> None:
    body = lump(world)
    second = body if same else body | {"title": "Other"}
    answers = await asyncio.gather(
        world.alice.post(base(world, event), body),
        world.alice.post(base(world, event), second),
    )
    expected = [201, 200] if same else [201, 409]
    assert sorted(_answer(r)[0] for r in answers) == sorted(expected)
    assert await admin_query(db_env.admin_url, "SELECT count(*) FROM expenses") == [(1,)]
    assert await violations(db_env) == []


@pytest.mark.parametrize("round_", ROUNDS)
async def test_two_creates_in_two_events_of_one_group(
    db_env: DbEnv, world: World, event: dict, round_: int
) -> None:
    """Both take the group lock first and then their own event: one waits, neither deadlocks.
    Each names Bob, so both commit checks lock the same person."""
    second = await world.event(world.carol, ("bob", "carol"))
    answers = await asyncio.gather(
        world.alice.post(base(world, event), lump(world, {"bob": 10})),
        world.carol.post(base(world, second), lump(world, {"bob": 20})),
    )
    assert [_answer(r) for r in answers] == [(201, None), (201, None)]
    assert await admin_query(
        db_env.admin_url, "SELECT count(DISTINCT event_id), count(*) FROM expenses"
    ) == [(2, 2)]
    assert await violations(db_env) == []


@pytest.mark.parametrize("round_", ROUNDS)
async def test_two_updates_of_one_version(
    db_env: DbEnv, world: World, event: dict, round_: int
) -> None:
    expense = await add(world.carol, world, event, lump(world, {"bob": 10}))
    answers = await asyncio.gather(
        put(world.carol, world, event, expense, changed(expense, title="a")),
        put(world.bob, world, event, expense, changed(expense, title="b")),
    )
    assert sorted(map(_answer, answers)) == [(200, None), (409, "stale_version")]
    assert await violations(db_env) == []


@pytest.mark.parametrize("round_", ROUNDS)
async def test_a_payer_removes_itself_while_it_deletes(
    db_env: DbEnv, world: World, event: dict, round_: int
) -> None:
    expense = await add(world.carol, world, event, lump(world, {"bob": 10}))
    leaving = changed(expense, payers=paid(world, {"carol": 10}))
    answers = await asyncio.gather(
        put(world.bob, world, event, expense, leaving),
        world.bob.delete(f"{base(world, event)}/{expense['id']}?version=1"),
    )
    assert tuple(r.status_code for r in answers) in {(200, 403), (404, 204)}
    assert await violations(db_env) == []


# ---------------------------------------------------------------- races of two raw sessions
SNAPSHOT = (
    "UPDATE event_attendees a SET weight_permille_snapshot = p.weight_permille, "
    "bearer_person_id_snapshot = p.bearer_person_id FROM group_people p "
    "WHERE p.id = a.person_id AND a.event_id = :e"
)
OTHERS = {
    # name: (who writes, statements, error of the other when the expense is first, error of
    # the expense when the other is first)
    # A leave locks the group before the person row, as every path of the service does: the
    # open-state guard of 0013 takes that lock at commit, so another order can deadlock.
    "leave": (
        "bob",
        ("SELECT id FROM groups WHERE id = :g FOR NO KEY UPDATE", MEMBERSHIP["leave"]),
        "opendong_member_is_payer",
        "opendong_expense_payer",
    ),
    "attendance": (
        "alice",
        (ATTENDANCE["delete"],),
        "opendong_attendee_is_payer",
        "opendong_expense_payer",
    ),
    "cancel": ("alice", (CANCEL,), "opendong_event_has_expenses", "opendong_expense_not_editable"),
    # With an expense to post, a finalize that posts nothing does not commit (0010); one that
    # posts is in tests/test_ledger_races.py.
    "finalize": (
        "alice",
        (SNAPSHOT, "UPDATE events SET status = 'finalized' WHERE id = :e"),
        "opendong_event_unposted",
        "opendong_expense_not_editable",
    ),
}


@pytest.mark.parametrize("round_", range(3))
@pytest.mark.parametrize("race", OTHERS)
async def test_raw_the_expense_first(
    db_env: DbEnv, world: World, event: dict, app_sessionmaker: Sm, race: str, round_: int
) -> None:
    who, statements, refused, _ = OTHERS[race]
    async with two_sessions(world, app_sessionmaker, "carol", who) as (writer, other):
        expense = await raw_create(writer, world, event, creator="carol", payers={"bob": 1000})
        if race == "leave":
            # The commit check takes the lock on the person; make it run before the commit.
            await writer.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
        params = _params(world, event, expense)

        async def write() -> None:
            for statement in statements:
                await run(other, statement, params)
            await other.commit()

        waiting = asyncio.create_task(outcome(write()))
        await until_blocked(db_env, waiting)
        await writer.commit()
        assert await waiting == refused
    assert await admin_query(db_env.admin_url, "SELECT count(*) FROM expenses") == [(1,)]
    assert await violations(db_env) == []


@pytest.mark.parametrize("round_", range(3))
@pytest.mark.parametrize("race", OTHERS)
async def test_raw_the_other_first(
    db_env: DbEnv, world: World, event: dict, app_sessionmaker: Sm, race: str, round_: int
) -> None:
    who, statements, _, refused = OTHERS[race]
    async with two_sessions(world, app_sessionmaker, "carol", who) as (writer, other):
        params = _params(world, event, {"id": world.pid["unknown"]})  # no statement names it
        for statement in statements:
            await run(other, statement, params)

        async def write() -> None:
            await raw_create(writer, world, event, creator="carol", payers={"bob": 1000})
            await writer.commit()

        waiting = asyncio.create_task(outcome(write()))
        await until_blocked(db_env, waiting)
        await other.commit()
        assert await waiting == refused
    assert await admin_query(db_env.admin_url, "SELECT count(*) FROM expenses") == [(0,)]
    assert await violations(db_env) == []


@pytest.mark.parametrize("round_", range(3))
async def test_raw_two_deletes_of_one_version(
    db_env: DbEnv, world: World, event: dict, app_sessionmaker: Sm, round_: int
) -> None:
    expense = await add(world.alice, world, event)
    k = keys(world, event, expense)
    async with two_sessions(world, app_sessionmaker, "alice", "alice") as (first, second):
        await second.execute(text("SELECT 1"))
        assert await run(first, SOFT_DELETE, k) == 1
        waiting = asyncio.create_task(outcome(run(second, SOFT_DELETE, k)))
        await until_blocked(db_env, waiting)
        await first.commit()
        refused = await waiting
    # The second writer cannot delete twice.
    assert refused is not None and "deleted expense is final" in refused
    assert await admin_query(db_env.admin_url, "SELECT version FROM expenses") == [(2,)]
    assert await violations(db_env) == []


# ---------------------------------------------------------------- deleting the account directly
DELETE_USER = "UPDATE users SET deleted_at = now() WHERE id = :u"


async def _carols(world: World, event: dict, how: str) -> dict | None:
    """The expense an update will change."""
    if how == "create":
        return None
    return await add(world.carol, world, event, lump(world, {"carol": 1000}))


async def _name_bob(s, world: World, event: dict, existing: dict | None) -> None:
    """A write of Carol that names Bob as the payer, not yet committed."""
    if existing is None:
        await raw_create(s, world, event, creator="carol", payers={"bob": 1000})
        return
    k = keys(world, event, existing)
    assert await run(s, TOUCH, k) == 1
    await run(s, "DELETE FROM expense_payers WHERE expense_id = :x", k)
    await run(s, INSERT_PAYER, k | {"p": world.pid["bob"], "amount": 1000})


async def _deleted_users(db_env: DbEnv) -> int:
    ((count,),) = await admin_query(
        db_env.admin_url, "SELECT count(*) FROM users WHERE deleted_at IS NOT NULL"
    )
    return count


@pytest.mark.parametrize("round_", ROUNDS)
@pytest.mark.parametrize("how", ["create", "update"])
async def test_raw_a_deletion_waits_for_the_expense_that_names_the_user(
    db_env: DbEnv, world: World, event: dict, app_sessionmaker: Sm, how: str, round_: int
) -> None:
    """The commit check of the expense holds the person; the deletion waits for it, and its
    next statement sees the payer."""
    existing = await _carols(world, event, how)
    async with two_sessions(world, app_sessionmaker, "carol", "bob") as (writer, deleter):
        await _name_bob(writer, world, event, existing)
        await writer.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))  # the check, held open

        async def delete() -> None:
            await run(deleter, DELETE_USER, {"u": world.bob.id})
            await deleter.commit()

        waiting = asyncio.create_task(outcome(delete()))
        await until_blocked(db_env, waiting)
        await writer.commit()
        assert await waiting == "opendong_member_is_payer"
    assert await _deleted_users(db_env) == 0
    assert await violations(db_env) == []


@pytest.mark.parametrize("round_", ROUNDS)
@pytest.mark.parametrize("how", ["create", "update"])
async def test_raw_an_expense_waits_for_the_deletion_of_its_payer(
    db_env: DbEnv, world: World, event: dict, app_sessionmaker: Sm, how: str, round_: int
) -> None:
    """The other order. The deletion changes no person row, so the commit check, once it has
    its lock, still finds an active member: it reads the account in a later statement."""
    existing = await _carols(world, event, how)
    before = await stored(db_env)
    async with two_sessions(world, app_sessionmaker, "carol", "bob") as (writer, deleter):
        assert await run(deleter, DELETE_USER, {"u": world.bob.id}) == 1

        async def write() -> None:
            await _name_bob(writer, world, event, existing)
            await writer.commit()

        waiting = asyncio.create_task(outcome(write()))
        await until_blocked(db_env, waiting)  # the commit check, for the person row
        await deleter.commit()
        refused = await waiting
    assert await _deleted_users(db_env) == 1
    assert refused == "opendong_expense_payer"
    assert await stored(db_env) == before


@pytest.mark.parametrize("how", ["create", "update"])
async def test_a_deleted_account_with_an_active_membership_is_no_payer(
    db_env: DbEnv, world: World, event: dict, app_sessionmaker: Sm, how: str
) -> None:
    """After a deletion in SQL that left no group. Carol writes as the app role, whose RLS
    shows her no user but herself: the refusal comes from what the definer function reads as
    the owner under forced RLS."""
    existing = await _carols(world, event, how)
    async with user_session(world.bob.id, sessionmaker=app_sessionmaker) as s:
        assert await run(s, DELETE_USER, {"u": world.bob.id}) == 1
    assert await admin_query(
        db_env.admin_url,
        "SELECT kind, left_at FROM group_people WHERE id = :p",
        p=world.pid["bob"],
    ) == [("member", None)]
    before = await stored(db_env)
    reached_commit = False
    with pytest.raises(DBAPIError) as excinfo:
        async with tenant(world, app_sessionmaker, "carol") as s:
            seen = await s.execute(
                text("SELECT count(*) FROM users WHERE id = :u"), {"u": world.bob.id}
            )
            assert seen.scalar_one() == 0
            await _name_bob(s, world, event, existing)
            reached_commit = True
    assert reached_commit and constraint(excinfo) == "opendong_expense_payer"
    assert await stored(db_env) == before


async def test_the_service_has_left_every_group_before_it_deletes_the_user(
    db_env: DbEnv, world: World
) -> None:
    """So the row lock of users_keep_payers finds nothing on that path. A probe trigger that
    fires before it (by name) fails if an active membership is left."""
    await world.bob.create_group("Own")
    memberships = "SELECT count(*) FROM group_people WHERE user_id = :u AND left_at IS NULL"
    assert await admin_query(db_env.admin_url, memberships, u=world.bob.id) == [(2,)]
    try:
        await admin_query(
            db_env.admin_url,
            "CREATE FUNCTION public.a_probe() RETURNS trigger LANGUAGE plpgsql "
            "SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$ BEGIN "
            "IF EXISTS (SELECT 1 FROM public.group_people WHERE user_id = OLD.id "
            "AND kind = 'member' AND left_at IS NULL) THEN "
            "RAISE EXCEPTION 'an active membership is left'; END IF; RETURN NEW; END $$",
        )
        await admin_query(
            db_env.admin_url,
            "CREATE TRIGGER a_probe BEFORE UPDATE OF deleted_at ON users "
            "FOR EACH ROW EXECUTE FUNCTION public.a_probe()",
        )
        r = await world.bob.delete_account()
        assert r.status_code == 204, r.text
    finally:
        await admin_query(db_env.admin_url, "DROP TRIGGER IF EXISTS a_probe ON users")
        await admin_query(db_env.admin_url, "DROP FUNCTION IF EXISTS public.a_probe()")


# ---------------------------------------------------------------- the lock order
_LOCK_GROUP = "SELECT id FROM groups WHERE id = :g FOR NO KEY UPDATE"
_LOCK_GROUP_NOW = "SELECT id FROM groups WHERE id = :g FOR NO KEY UPDATE NOWAIT"
_LOCK_EVENT_NOW = "SELECT id FROM events WHERE id = :e FOR UPDATE NOWAIT"


async def _group_is_free(db_env: DbEnv, world: World) -> bool:
    try:
        await admin_query(db_env.admin_url, _LOCK_GROUP_NOW, g=world.group["id"])
    except DBAPIError as exc:
        assert "could not obtain lock" in str(exc.orig)
        return False
    return True


# who writes, and what makes them able to.
WRITERS = {
    "create": ("bob", "carol", "alice", "dan"),  # any viewer
    "update": ("carol", "bob", "alice", "dan"),  # creator, payer, organizer, admin
    "delete": ("carol", "bob", "alice", "dan"),
}


@pytest.mark.parametrize(
    ("operation", "name"), [(op, name) for op, names in WRITERS.items() for name in names]
)
async def test_every_writer_takes_the_group_lock_in_the_guard(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, operation: str, name: str
) -> None:
    """As the app role, with nothing locked before: after the write of the expense row alone
    the group row is held. Alice organizes; Dan is an admin who attends."""
    event = await world.event(world.alice, ("alice", "bob", "carol", "dan"))
    expense = await add(world.carol, world, event, lump(world, {"bob": 10}))
    assert await _group_is_free(db_env, world)
    with pytest.raises(_Done):
        async with tenant(world, app_sessionmaker, name) as s:
            if operation == "create":
                # The parent only: the guard has run, no child and no commit check has.
                await raw_create(s, world, event, creator=name, payers={})
            else:
                statement = TOUCH if operation == "update" else SOFT_DELETE
                assert await run(s, statement, keys(world, event, expense)) == 1
            assert not await _group_is_free(db_env, world)
            raise _Done
    assert await _group_is_free(db_env, world)


@pytest.mark.parametrize("round_", range(3))
async def test_raw_an_insert_that_skips_the_lock_waits_at_the_group(
    db_env: DbEnv, world: World, event: dict, app_sessionmaker: Sm, round_: int
) -> None:
    """It holds no event while it waits, so a writer in the order of the service goes on."""
    async with two_sessions(world, app_sessionmaker, "alice", "carol") as (service, direct):
        k = {"g": world.group["id"], "e": event["id"]}
        assert await run(service, _LOCK_GROUP, k) == 1

        async def write() -> None:
            await raw_create(direct, world, event, creator="carol")
            await direct.commit()

        waiting = asyncio.create_task(outcome(write()))
        await until_blocked(db_env, waiting)
        assert await run(service, _LOCK_EVENT_NOW, k) == 1  # NOWAIT: nobody holds it
        await raw_create(service, world, event)
        await service.commit()
        assert await waiting is None
    assert await admin_query(db_env.admin_url, "SELECT count(*) FROM expenses") == [(2,)]
    assert await violations(db_env) == []


async def test_raw_an_update_that_skips_the_lock_can_still_deadlock(
    db_env: DbEnv, world: World, event: dict, app_sessionmaker: Sm
) -> None:
    """What the guard cannot order: an UPDATE locks its row before any row trigger runs. A
    direct writer then holds the row and waits for the group; a writer of the same expense in
    the order of the service holds the group and waits for the row. Postgres aborts one."""
    expense = await add(world.alice, world, event)
    async with two_sessions(world, app_sessionmaker, "alice", "alice") as (service, direct):
        k = keys(world, event, expense)
        assert await run(service, _LOCK_GROUP, k) == 1
        assert await run(service, _LOCK_EVENT_NOW, k) == 1

        async def write(session) -> str | None:
            refused = await outcome(run(session, TOUCH, k))
            if refused is None:
                await session.commit()
            else:
                await session.rollback()
            return refused

        first = asyncio.create_task(write(direct))
        await until_blocked(db_env, first)
        answers = [await write(service), await first]
    aborted = [a for a in answers if a is not None]
    assert len(aborted) == 1 and "deadlock detected" in aborted[0], answers
    assert await violations(db_env) == []
