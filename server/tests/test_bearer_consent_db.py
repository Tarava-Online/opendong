"""The rules of ADR-0017 in the database (migration 0027). Every statement under test runs as the
application role; the superuser only prepares states and reads what was stored."""

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.db import make_engine
from tests.conftest import DbEnv, admin_query
from tests.events_helpers import FixedClock, World, make_world
from tests.expenses_helpers import Sm, as_replica, constraint, tenant
from tests.groups_helpers import Users

_REQUEST = text("SELECT outcome, request_id FROM bearer_request_create(:k, :p, :t)")
_ACCEPT = text("SELECT bearer_request_accept(:i)")
_DECLINE = text("SELECT bearer_request_decline(:i)")
_CANCEL = text("SELECT bearer_request_cancel(:i)")
_WITHDRAW = text("SELECT bearer_withdraw(:p)")
_SET_BEARER = text("UPDATE group_people SET bearer_person_id = :b WHERE id = :p")
_SET_GUARDIAN = text("UPDATE group_people SET guardian_person_id = :b WHERE id = :p")
_SET_OVERRIDE = text(
    "UPDATE event_attendees SET bearer_override_person_id = :b "
    "WHERE event_id = :e AND person_id = :p"
)

BEARER = "opendong_bearer_consent"
GUARDIAN = "opendong_guardian_consent"
OVERRIDE = "opendong_override_bearer"


@pytest.fixture
async def world(make_api) -> World:
    return await make_world(Users(await make_api(clock=FixedClock())))


@pytest.fixture
def db(world: World, db_env: DbEnv, app_sessionmaker: Sm) -> "Db":
    return Db(world, db_env, app_sessionmaker)


class Db:
    def __init__(self, world: World, env: DbEnv, sm: Sm) -> None:
        self.world, self.env, self.sm = world, env, sm
        self.pid = world.pid

    async def run(self, who: str, statement, **params: object):
        """One statement in its own committed transaction of ``who``; the rows, if any."""
        async with tenant(self.world, self.sm, who) as s:
            result = await s.execute(statement, params)
            return result.all() if result.returns_rows else []

    async def refused(self, who: str, statement, name: str, **params: object) -> None:
        with pytest.raises(DBAPIError) as caught:
            await self.run(who, statement, **params)
        assert constraint(caught) == name, str(caught.value)

    async def ask(self, who: str, kind: str, person: str, to: str):
        ((outcome, request),) = await self.run(
            who, _REQUEST, k=kind, p=self.pid[person], t=self.pid[to]
        )
        return outcome, request

    async def answer(self, who: str, statement, request: uuid.UUID) -> str:
        ((outcome,),) = await self.run(who, statement, i=request)
        return outcome

    async def pay(self, person: str, payer: str) -> uuid.UUID:
        """``payer`` pays for ``person``, by request and accept."""
        outcome, request = await self.ask(person, "bearer", person, payer)
        assert outcome == "created"
        assert await self.answer(payer, _ACCEPT, request) == "accepted"
        return request

    async def withdraw(self, who: str, person: str) -> str:
        ((outcome,),) = await self.run(who, _WITHDRAW, p=self.pid[person])
        return outcome

    async def bearers(self, *names: str) -> list[str]:
        rows = await admin_query(
            self.env.admin_url, "SELECT id, bearer_person_id FROM group_people"
        )
        stored = {str(i): str(b) for i, b in rows}
        back = {v: k for k, v in self.pid.items()}
        return [back[stored[self.pid[n]]] for n in names]

    async def guardian(self, name: str) -> str:
        ((value,),) = await admin_query(
            self.env.admin_url,
            "SELECT guardian_person_id FROM group_people WHERE id = :p",
            p=self.pid[name],
        )
        back = {v: k for k, v in self.pid.items()}
        return back[str(value)]

    async def rows(self) -> list[tuple]:
        """(kind, person, to, status) of every stored request, by name."""
        back = {v: k for k, v in self.pid.items()}
        rows = await admin_query(
            self.env.admin_url,
            "SELECT kind, person_id, to_person_id, status FROM bearer_consents "
            "ORDER BY created_at, status",
        )
        return [(k, back[str(p)], back[str(t)], s) for k, p, t, s in rows]

    async def plant(
        self,
        person: str,
        to: str,
        status: str,
        kind: str = "bearer",
        expires: str = "14 days",
        decided: str = "0 seconds",
    ) -> uuid.UUID:
        """A stored row in a given state, written by the superuser."""
        ((request,),) = await admin_query(
            self.env.admin_url,
            "INSERT INTO bearer_consents (group_id, kind, person_id, to_person_id, "
            "requested_by_person_id, status, expires_at, decided_at, ended_at) VALUES (:g, "
            "CAST(:k AS text), :p, :t, CAST(:r AS uuid), CAST(:s AS text), "
            "now() + CAST(:x AS text)::interval, "
            "CASE WHEN CAST(:s AS text) = 'pending' THEN NULL "
            "ELSE now() - CAST(:d AS text)::interval END, "
            "CASE WHEN CAST(:s AS text) = 'ended' THEN now() END) RETURNING id",
            g=self.world.group["id"],
            k=kind,
            p=self.pid[person],
            t=self.pid[to],
            r=self.pid[person] if kind == "bearer" else self.pid["bob"],
            s=status,
            x=expires,
            d=decided,
        )
        return request

    async def override(self, event: dict, person: str) -> str | None:
        ((value,),) = await admin_query(
            self.env.admin_url,
            "SELECT bearer_override_person_id FROM event_attendees "
            "WHERE event_id = :e AND person_id = :p",
            e=event["id"],
            p=self.pid[person],
        )
        back = {v: k for k, v in self.pid.items()}
        return None if value is None else back[str(value)]

    async def old_override(self, event: dict, person: str, bearer: str) -> None:
        """An override as it could be stored before this migration."""
        await as_replica(
            self.env,
            (
                "UPDATE event_attendees SET bearer_override_person_id = :b "
                "WHERE event_id = :e AND person_id = :p",
                {"b": self.pid[bearer], "e": event["id"], "p": self.pid[person]},
            ),
        )


# ---------------------------------------------------------------- the guard on group_people
@pytest.mark.parametrize(
    "row",
    [
        None,
        ("bob", "carol", "pending"),
        ("bob", "carol", "declined"),
        ("bob", "carol", "cancelled"),
        ("bob", "carol", "ended"),
        ("bob", "dan", "accepted"),
        ("dan", "carol", "accepted"),
    ],
    ids=["no row", "pending", "declined", "cancelled", "ended", "other payer", "other member"],
)
@pytest.mark.parametrize("who", ["bob", "alice", "carol"])
async def test_a_member_gets_no_payer_without_consent(db: Db, row, who: str) -> None:
    if row is not None:
        await db.plant(*row)
    await db.refused(who, _SET_BEARER, BEARER, b=db.pid["carol"], p=db.pid["bob"])
    assert await db.bearers("bob") == ["bob"]


async def test_an_expired_request_is_no_consent(db: Db) -> None:
    await db.plant("bob", "carol", "pending", expires="-1 second")
    await db.refused("bob", _SET_BEARER, BEARER, b=db.pid["carol"], p=db.pid["bob"])


async def test_a_dependent_is_paid_by_its_guardian_or_the_guardians_payer(db: Db) -> None:
    for bearer in ("alice", "carol"):
        await db.refused("bob", _SET_BEARER, BEARER, b=db.pid[bearer], p=db.pid["child"])
    await db.pay("bob", "carol")
    assert await db.bearers("child") == ["carol"]
    await db.run("bob", _SET_BEARER, b=db.pid["bob"], p=db.pid["child"])
    await db.run("bob", _SET_BEARER, b=db.pid["carol"], p=db.pid["child"])
    await db.refused("bob", _SET_BEARER, BEARER, b=db.pid["alice"], p=db.pid["child"])


@pytest.mark.parametrize(
    "row",
    [
        None,
        {"to": "carol", "status": "pending"},
        {"to": "carol", "status": "declined"},
        {"to": "carol", "status": "ended"},
        {"to": "carol", "status": "accepted", "decided": "1 minute"},
        {"to": "dan", "status": "accepted"},
    ],
    ids=["no row", "pending", "declined", "spent", "accepted earlier", "other guardian"],
)
async def test_a_guardian_changes_only_by_an_accept_of_this_transaction(db: Db, row) -> None:
    if row is not None:
        await db.plant("child", kind="guardian", **row)
    for who in ("bob", "alice", "carol"):
        await db.refused(who, _SET_GUARDIAN, GUARDIAN, b=db.pid["carol"], p=db.pid["child"])
    assert await db.guardian("child") == "bob"


async def test_the_application_inserts_a_dependent_only_under_the_caller(db: Db) -> None:
    insert = text(
        "INSERT INTO group_people (group_id, kind, display_name, weight_permille, "
        "bearer_person_id, guardian_person_id) VALUES (:g, 'dependent', 'x', 500, :b, :p)"
    )
    g = db.world.group["id"]
    carol, bob = db.pid["carol"], db.pid["bob"]
    await db.refused("alice", insert, GUARDIAN, g=g, b=carol, p=carol)
    await db.refused("bob", insert, BEARER, g=g, b=carol, p=bob)
    await db.run("bob", insert, g=g, b=bob, p=bob)


async def test_another_login_role_acting_as_the_application_is_held_to_it(db: Db) -> None:
    """The API may connect as another role and ``SET ROLE opendong_app``: ``session_user`` is then
    that role (here the superuser of the tests)."""
    insert = text(
        "INSERT INTO group_people (group_id, kind, display_name, weight_permille, "
        "bearer_person_id, guardian_person_id) VALUES (:g, 'dependent', 'x', 500, :p, :p)"
    )
    bind = text("SELECT set_config('app.user_id', :u, true), set_config('app.group_id', :g, true)")
    group = db.world.group["id"]
    engine = make_engine(db.env.admin_url, pooled=False)

    async def insert_as_alice(guardian: str) -> None:
        async with engine.begin() as conn:
            await conn.execute(text("SET LOCAL ROLE opendong_app"))
            roles = (await conn.execute(text("SELECT session_user, current_user"))).one()
            assert roles[0] != "opendong_app" and roles[1] == "opendong_app"
            await conn.execute(bind, {"u": db.world.alice.id, "g": group})
            await conn.execute(insert, {"g": group, "p": db.pid[guardian]})

    try:
        with pytest.raises(DBAPIError) as caught:
            await insert_as_alice("carol")
        assert constraint(caught) == GUARDIAN, str(caught.value)
        await insert_as_alice("alice")
    finally:
        await engine.dispose()


async def test_the_application_inserts_no_member_with_a_payer(db: Db) -> None:
    ((user,),) = await admin_query(
        db.env.admin_url,
        "INSERT INTO users (phone_e164, password_hash, display_name) "
        "VALUES ('+989129999999', 'h', 'x') RETURNING id",
    )
    insert = text(
        "INSERT INTO group_people (group_id, kind, user_id, role, weight_permille, "
        "bearer_person_id) VALUES (:g, 'member', :u, 'member', 1000, :b)"
    )
    await db.refused("alice", insert, BEARER, g=db.world.group["id"], u=user, b=db.pid["carol"])


async def test_a_value_from_before_is_not_judged_while_it_does_not_change(db: Db) -> None:
    await as_replica(
        db.env,
        (
            "UPDATE group_people SET bearer_person_id = :b WHERE id = :p",
            {"b": db.pid["carol"], "p": db.pid["bob"]},
        ),
    )
    await db.run(
        "alice",
        text("UPDATE group_people SET weight_permille = 750, bearer_person_id = :b WHERE id = :p"),
        b=db.pid["carol"],
        p=db.pid["bob"],
    )


# ---------------------------------------------------------------- the table
@pytest.mark.parametrize(
    "statement",
    [
        "INSERT INTO bearer_consents (group_id, kind, person_id, to_person_id, "
        "requested_by_person_id, status, expires_at) "
        "SELECT group_id, kind, person_id, to_person_id, requested_by_person_id, 'accepted', "
        "now() FROM bearer_consents",
        "UPDATE bearer_consents SET status = 'accepted', decided_at = now()",
        "DELETE FROM bearer_consents",
        "TRUNCATE bearer_consents",
    ],
    ids=["insert", "update", "delete", "truncate"],
)
async def test_the_application_writes_no_row_itself(db: Db, statement: str) -> None:
    await db.plant("bob", "carol", "pending")
    for who in ("bob", "carol", "alice"):
        with pytest.raises(DBAPIError, match="permission denied"):
            await db.run(who, text(statement))
    assert await db.rows() == [("bearer", "bob", "carol", "pending")]


async def test_only_the_asker_and_the_person_asked_read_a_row(db: Db) -> None:
    await db.plant("bob", "carol", "pending")
    count = text("SELECT count(*) FROM bearer_consents")
    for who, expected in (("bob", 1), ("carol", 1), ("alice", 0), ("dan", 0), ("eve", 0)):
        assert await db.run(who, count) == [(expected,)], who


@pytest.mark.parametrize("group", ["", "other", "none"])
async def test_an_empty_or_foreign_setting_matches_nothing(db: Db, group: str) -> None:
    request = await db.plant("bob", "carol", "pending")
    async with db.sm() as s, s.begin():
        if group != "none":
            value = db.world.other["id"] if group == "other" else ""
            await s.execute(text("SELECT set_config('app.group_id', :g, true)"), {"g": value})
        await s.execute(
            text("SELECT set_config('app.user_id', :u, true)"), {"u": db.world.carol.id}
        )
        assert (await s.execute(text("SELECT count(*) FROM bearer_consents"))).scalar_one() == 0
        for statement in (_ACCEPT, _DECLINE, _CANCEL):
            assert (await s.execute(statement, {"i": request})).scalar_one() == "not_found"
        assert (await s.execute(_WITHDRAW, {"p": db.pid["bob"]})).scalar_one() == "not_found"
        made = await s.execute(_REQUEST, {"k": "bearer", "p": db.pid["bob"], "t": db.pid["dan"]})
        assert made.one() == ("not_found", None)
    assert await db.rows() == [("bearer", "bob", "carol", "pending")]


async def test_no_user_matches_nothing(db: Db) -> None:
    request = await db.plant("bob", "carol", "pending")
    async with db.sm() as s, s.begin():
        await s.execute(
            text("SELECT set_config('app.group_id', :g, true)"), {"g": db.world.group["id"]}
        )
        assert (await s.execute(_ACCEPT, {"i": request})).scalar_one() == "not_found"


# ---------------------------------------------------------------- the functions
@pytest.mark.parametrize("who", ["bob", "alice", "dan", "eve"])
async def test_only_the_person_asked_accepts_or_declines(db: Db, who: str) -> None:
    outcome, request = await db.ask("bob", "bearer", "bob", "carol")
    assert outcome == "created"
    assert await db.answer(who, _ACCEPT, request) == "not_found"
    assert await db.answer(who, _DECLINE, request) == "not_found"
    assert await db.rows() == [("bearer", "bob", "carol", "pending")]
    assert await db.bearers("bob", "child") == ["bob", "bob"]


@pytest.mark.parametrize("who", ["carol", "alice", "eve"])
async def test_only_the_asker_cancels(db: Db, who: str) -> None:
    _, request = await db.ask("bob", "bearer", "bob", "carol")
    assert await db.answer(who, _CANCEL, request) == "not_found"
    assert await db.answer("bob", _CANCEL, request) == "cancelled"
    assert await db.answer("bob", _CANCEL, request) == "closed"
    assert await db.answer("carol", _ACCEPT, request) == "closed"


async def test_a_former_member_answers_nothing(db: Db) -> None:
    _, request = await db.ask("bob", "bearer", "bob", "carol")
    await as_replica(
        db.env, ("UPDATE group_people SET left_at = now() WHERE id = :p", {"p": db.pid["carol"]})
    )
    assert await db.answer("carol", _ACCEPT, request) == "not_found"
    assert await db.answer("carol", _DECLINE, request) == "not_found"


async def test_an_expired_request_is_closed(db: Db) -> None:
    request = await db.plant("bob", "carol", "pending", expires="-1 second")
    assert await db.answer("carol", _ACCEPT, request) == "closed"
    assert await db.answer("carol", _DECLINE, request) == "closed"
    assert await db.answer("bob", _CANCEL, request) == "closed"


async def test_the_accept_moves_the_member_and_the_dependents(db: Db) -> None:
    await db.pay("bob", "carol")
    assert await db.bearers("bob", "child", "carol") == ["carol", "carol", "carol"]
    assert await db.rows() == [("bearer", "bob", "carol", "accepted")]


async def test_another_accept_ends_the_previous_household(db: Db) -> None:
    await db.pay("bob", "carol")
    await db.pay("bob", "dan")
    assert await db.bearers("bob", "child") == ["dan", "dan"]
    assert sorted(await db.rows()) == [
        ("bearer", "bob", "carol", "ended"),
        ("bearer", "bob", "dan", "accepted"),
    ]


async def test_the_same_request_again_is_the_same_row(db: Db) -> None:
    _, first = await db.ask("bob", "bearer", "bob", "carol")
    assert await db.ask("bob", "bearer", "bob", "carol") == ("exists", first)
    outcome, second = await db.ask("bob", "bearer", "bob", "dan")
    assert outcome == "created" and second != first
    assert await db.answer("carol", _ACCEPT, first) == "closed"


async def test_what_already_holds_is_no_request(db: Db) -> None:
    await db.pay("bob", "carol")
    assert await db.ask("bob", "bearer", "bob", "carol") == ("holds", None)
    assert await db.ask("alice", "guardian", "child", "bob") == ("holds", None)


async def test_a_decline_blocks_the_same_pair_for_seven_days(db: Db) -> None:
    _, request = await db.ask("bob", "bearer", "bob", "carol")
    assert await db.answer("carol", _DECLINE, request) == "declined"
    assert await db.ask("bob", "bearer", "bob", "carol") == ("declined", None)
    assert (await db.ask("bob", "bearer", "bob", "dan"))[0] == "created"
    await admin_query(
        db.env.admin_url,
        "UPDATE bearer_consents SET decided_at = now() - interval '7 days 1 second' "
        "WHERE status = 'declined'",
    )
    assert (await db.ask("bob", "bearer", "bob", "carol"))[0] == "created"


@pytest.mark.parametrize(
    ("who", "kind", "person", "to", "outcome"),
    [
        ("alice", "bearer", "bob", "alice", "bearer_not_allowed"),
        ("alice", "bearer", "bob", "carol", "bearer_not_allowed"),
        ("bob", "bearer", "bob", "bob", "bearer_not_allowed"),
        ("bob", "bearer", "child", "carol", "bearer_not_allowed"),
        ("bob", "bearer", "bob", "child", "invalid"),
        ("bob", "bearer", "bob", "eve", "invalid"),
        ("bob", "bearer", "eve", "carol", "not_found"),
        ("bob", "guardian", "carol", "dan", "invalid"),
        ("carol", "guardian", "child", "carol", "not_admin"),
        ("alice", "guardian", "child", "alice", "guardian_not_allowed"),
        ("bob", "other", "bob", "carol", "invalid"),
    ],
)
async def test_requests_that_are_refused(
    db: Db, who: str, kind: str, person: str, to: str, outcome: str
) -> None:
    assert await db.ask(who, kind, person, to) == (outcome, None)
    assert await db.rows() == []


async def test_r9_at_the_request(db: Db) -> None:
    await db.pay("carol", "alice")
    assert await db.ask("alice", "guardian", "child", "carol") == ("guardian_not_allowed", None)
    # The guardian's own hand-over is not restricted.
    assert (await db.ask("bob", "guardian", "child", "carol"))[0] == "created"


async def test_r9_again_at_the_accept(db: Db) -> None:
    outcome, request = await db.ask("alice", "guardian", "child", "carol")
    assert outcome == "created"
    await db.pay("carol", "dan")
    # Carol got a payer: what waited for them is closed.
    assert await db.answer("carol", _ACCEPT, request) == "closed"
    assert await db.guardian("child") == "bob"


async def test_r9_at_the_accept_without_the_closing(db: Db) -> None:
    _, request = await db.ask("alice", "guardian", "child", "carol")
    await as_replica(
        db.env,
        (
            "UPDATE group_people SET bearer_person_id = :b WHERE id = :p",
            {"b": db.pid["alice"], "p": db.pid["carol"]},
        ),
    )
    assert await db.answer("carol", _ACCEPT, request) == "closed"
    assert await db.guardian("child") == "bob"


async def test_r8_at_the_accept_needs_an_asker_who_still_may(db: Db) -> None:
    _, request = await db.ask("alice", "guardian", "child", "carol")
    await admin_query(
        db.env.admin_url, "UPDATE group_people SET role = 'member' WHERE id = :p", p=db.pid["alice"]
    )
    assert await db.answer("carol", _ACCEPT, request) == "closed"
    assert await db.guardian("child") == "bob"


async def test_the_accept_of_a_hand_over(db: Db) -> None:
    await as_replica(
        db.env,
        (
            "UPDATE group_people SET bearer_person_id = :b WHERE id = :p",
            {"b": db.pid["dan"], "p": db.pid["carol"]},
        ),
    )
    _, request = await db.ask("bob", "guardian", "child", "carol")
    assert await db.answer("carol", _ACCEPT, request) == "accepted"
    assert await db.guardian("child") == "carol"
    assert await db.bearers("child") == ["dan"]
    assert await db.rows() == [("guardian", "child", "carol", "ended")]
    # Spent: it opens no second hand-over, and nothing depends on it later.
    await db.refused("bob", _SET_GUARDIAN, GUARDIAN, b=db.pid["bob"], p=db.pid["child"])


async def test_a_chain_at_the_accept_keeps_the_request(db: Db) -> None:
    _, request = await db.ask("bob", "bearer", "bob", "carol")
    await db.pay("dan", "bob")
    assert await db.answer("carol", _ACCEPT, request) == "chain"
    assert ("bearer", "bob", "carol", "pending") in await db.rows()


async def test_no_request_that_would_make_a_chain(db: Db) -> None:
    await db.pay("carol", "dan")
    assert await db.ask("bob", "bearer", "bob", "carol") == ("chain", None)
    assert await db.ask("dan", "bearer", "dan", "bob") == ("chain", None)


# ---------------------------------------------------------------- what a change implies
@pytest.mark.parametrize(
    ("who", "outcome"),
    [("bob", "withdrawn"), ("carol", "withdrawn"), ("alice", "withdrawn"), ("eve", "not_found")],
    ids=["the member", "the payer", "an admin", "another group"],
)
async def test_who_withdraws(db: Db, who: str, outcome: str) -> None:
    await db.pay("bob", "carol")
    assert await db.withdraw(who, "bob") == outcome
    expected = "bob" if outcome == "withdrawn" else "carol"
    assert await db.bearers("bob", "child") == [expected, expected]


async def test_another_member_does_not_withdraw(db: Db) -> None:
    await db.pay("bob", "dan")
    assert await db.withdraw("carol", "bob") == "not_allowed"
    assert await db.bearers("bob", "child") == ["dan", "dan"]


@pytest.mark.parametrize("ender", ["bob", "carol", "alice"], ids=["member", "payer", "admin"])
async def test_ending_records_who_and_closes_what_waits(db: Db, ender: str) -> None:
    await db.pay("bob", "carol")
    _, waiting = await db.ask("bob", "bearer", "bob", "dan")
    assert await db.withdraw(ender, "bob") == "withdrawn"
    ((by,),) = await admin_query(
        db.env.admin_url, "SELECT ended_by_person_id FROM bearer_consents WHERE status = 'ended'"
    )
    assert str(by) == db.pid[ender]
    assert await db.answer("dan", _ACCEPT, waiting) == "closed"


async def test_a_payer_who_gets_a_payer_loses_the_requests_to_them(db: Db) -> None:
    _, request = await db.ask("bob", "bearer", "bob", "carol")
    await db.pay("carol", "dan")
    assert await db.answer("carol", _ACCEPT, request) == "closed"


@pytest.mark.parametrize("gone", ["bob", "carol"], ids=["the member", "the payer"])
async def test_leaving_ends_consent_and_closes_requests(db: Db, gone: str) -> None:
    await db.pay("bob", "carol")
    await db.plant("dan", "bob", "pending")
    await db.plant("alice", "carol", "pending")
    user = getattr(db.world, gone)
    assert (await user.leave(db.world.group)).status_code == 204
    rows = await db.rows()
    assert ("bearer", "bob", "carol", "ended") in rows
    closed = ("bearer", "dan", "bob") if gone == "bob" else ("bearer", "alice", "carol")
    assert (*closed, "cancelled") in rows


@pytest.mark.parametrize("ender", ["bob", "carol", "alice"], ids=["member", "payer", "admin"])
async def test_ending_clears_the_overrides_also_in_events_the_caller_cannot_see(
    db: Db, ender: str
) -> None:
    await db.pay("bob", "carol")
    world = db.world
    # A draft of Dan: visible to nobody who ends the household.
    draft = await world.event(world.dan, ("dan", "bob", "child"), status="draft")
    scheduled = await world.event(world.dan, ("dan", "bob", "child"))
    done = await world.event(world.dan, ("dan", "bob"))
    for event in (draft, scheduled):
        await db.old_override(event, "bob", "carol")
        await db.old_override(event, "child", "carol")
    await db.old_override(scheduled, "dan", "carol")
    await as_replica(
        db.env,
        (
            "UPDATE event_attendees SET bearer_override_person_id = :b WHERE event_id = :e "
            "AND person_id = :p",
            {"b": db.pid["carol"], "e": done["id"], "p": db.pid["bob"]},
        ),
        (
            "UPDATE events SET status = 'finalized', finalized_at = now() WHERE id = :e",
            {"e": done["id"]},
        ),
    )
    assert await db.withdraw(ender, "bob") == "withdrawn"
    for event in (draft, scheduled):
        assert await db.override(event, "bob") is None
        assert await db.override(event, "child") is None
    assert await db.override(scheduled, "dan") == "carol"  # not of the household
    assert await db.override(done, "bob") == "carol"  # finalized events do not change


async def test_an_accept_clears_overrides_that_name_the_previous_payer(db: Db) -> None:
    await db.pay("bob", "carol")
    event = await db.world.event(db.world.dan, ("dan", "bob", "child"))
    await db.old_override(event, "bob", "carol")
    await db.old_override(event, "child", "alice")
    await db.pay("bob", "dan")
    assert await db.override(event, "bob") is None
    assert await db.override(event, "child") == "alice"


async def test_a_hand_over_clears_the_overrides_that_name_the_old_guardian(db: Db) -> None:
    event = await db.world.event(db.world.dan, ("dan", "child"))
    await db.old_override(event, "child", "bob")
    _, request = await db.ask("bob", "guardian", "child", "carol")
    assert await db.answer("carol", _ACCEPT, request) == "accepted"
    assert await db.override(event, "child") is None


# ---------------------------------------------------------------- the guard on event_attendees
@pytest.mark.parametrize(
    ("person", "bearer", "allowed"),
    [
        ("bob", None, True),
        ("bob", "bob", True),
        ("bob", "alice", True),  # the caller volunteers
        ("bob", "carol", False),
        ("bob", "dan", False),
        ("child", "bob", True),  # the guardian
        ("child", "carol", False),
    ],
)
async def test_the_values_an_override_may_take(
    db: Db, person: str, bearer: str | None, allowed: bool
) -> None:
    event = await db.world.event(db.world.alice, ("alice", "bob", "child"))
    params = {"b": bearer and db.pid[bearer], "e": event["id"], "p": db.pid[person]}
    if allowed:
        await db.run("alice", _SET_OVERRIDE, **params)
    else:
        await db.refused("alice", _SET_OVERRIDE, OVERRIDE, **params)


async def test_the_live_bearer_is_an_allowed_override(db: Db) -> None:
    await db.pay("bob", "carol")
    event = await db.world.event(db.world.alice, ("alice", "bob"))
    await db.run("alice", _SET_OVERRIDE, b=db.pid["carol"], e=event["id"], p=db.pid["bob"])


async def test_an_insert_with_a_third_payer_is_refused(db: Db) -> None:
    event = await db.world.event(db.world.alice, ("alice",))
    insert = text(
        "INSERT INTO event_attendees (event_id, group_id, person_id, bearer_override_person_id) "
        "VALUES (:e, :g, :p, :b)"
    )
    await db.refused(
        "alice",
        insert,
        OVERRIDE,
        e=event["id"],
        g=db.world.group["id"],
        p=db.pid["bob"],
        b=db.pid["carol"],
    )


async def test_the_upsert_saves_an_unchanged_old_override_and_no_new_one(db: Db) -> None:
    event = await db.world.event(db.world.alice, ("alice", "bob"))
    await db.old_override(event, "bob", "carol")
    upsert = text(
        "INSERT INTO event_attendees (event_id, group_id, person_id, bearer_override_person_id) "
        "VALUES (:e, :g, :p, :b) ON CONFLICT (event_id, person_id) DO UPDATE SET "
        "bearer_override_person_id = EXCLUDED.bearer_override_person_id"
    )
    keys = {"e": event["id"], "g": db.world.group["id"], "p": db.pid["bob"]}
    await db.run("alice", upsert, **keys, b=db.pid["carol"])
    assert await db.override(event, "bob") == "carol"
    await db.refused("alice", upsert, OVERRIDE, **keys, b=db.pid["dan"])


async def test_finalize_and_reopen_keep_an_old_override(db: Db) -> None:
    world = db.world
    event = await world.event(world.alice, ("alice", "bob"))
    await db.old_override(event, "bob", "carol")
    for step, status in (("finalize", 200), ("reopen", 200), ("finalize", 200)):
        r = await world.alice.post(world.url(event, f"/{step}"))
        assert r.status_code == status, (step, r.text)
    assert await db.override(event, "bob") == "carol"


async def test_the_release_of_a_leaver_clears_an_old_override(db: Db) -> None:
    world = db.world
    event = await world.event(world.alice, ("alice", "bob"))
    await db.old_override(event, "bob", "carol")
    assert (await world.carol.leave(world.group)).status_code == 204
    assert await db.override(event, "bob") is None


# ---------------------------------------------------------------- privileges
FUNCTIONS = [
    ("bearer_request_create(text, uuid, uuid)", True, []),
    ("bearer_request_accept(uuid)", True, []),
    ("bearer_request_decline(uuid)", True, []),
    ("bearer_request_cancel(uuid)", True, []),
    ("bearer_withdraw(uuid)", True, []),
    ("my_bearer_request_export()", True, []),
    ("push_enqueue_bearer_request(uuid)", True, ["lock_timeout=2s"]),
    ("push_enqueue_bearer_ended(uuid)", True, ["lock_timeout=2s"]),
    ("push_enqueue_bearer_added(uuid)", True, ["lock_timeout=2s"]),
    ("bearer_consent_people_guard()", False, []),
    ("bearer_consent_override_guard()", False, []),
    ("push_claim(integer, interval)", True, []),
]


@pytest.mark.parametrize(("signature", "app_may_run", "extra"), FUNCTIONS)
async def test_the_functions_of_0027(
    db_env: DbEnv, signature: str, app_may_run: bool, extra: list[str]
) -> None:
    assert await admin_query(
        db_env.admin_url,
        "SELECT pg_get_userbyid(p.proowner), p.prosecdef, p.proconfig, "
        "has_function_privilege('opendong_app', p.oid, 'EXECUTE'), "
        "EXISTS (SELECT 1 FROM aclexplode(COALESCE(p.proacl, acldefault('f', p.proowner))) a "
        "WHERE a.grantee = 0) FROM pg_proc p WHERE p.oid = to_regprocedure(:s)",
        s=signature,
    ) == [
        (
            "opendong_owner",
            True,
            ["search_path=pg_catalog, public, pg_temp", *extra],
            app_may_run,
            False,
        )
    ]


async def test_no_function_takes_the_acting_person(db_env: DbEnv) -> None:
    rows = await admin_query(
        db_env.admin_url,
        "SELECT p.proname, COALESCE(p.proargnames[1:p.pronargs], '{}') FROM pg_proc p "
        "JOIN pg_namespace n ON n.oid = p.pronamespace WHERE n.nspname = 'public' "
        "AND (p.proname LIKE 'bearer\\_%' OR p.proname LIKE 'push\\_enqueue\\_bearer%') "
        "ORDER BY p.proname",
    )
    assert {name: list(args) for name, args in rows} == {
        "bearer_consent_override_guard": [],
        "bearer_consent_people_guard": [],
        "bearer_request_accept": ["p_request_id"],
        "bearer_request_cancel": ["p_request_id"],
        "bearer_request_create": ["p_kind", "p_person_id", "p_to_person_id"],
        "bearer_request_decline": ["p_request_id"],
        "bearer_withdraw": ["p_person_id"],
        "push_enqueue_bearer_added": ["p_dependent_id"],
        "push_enqueue_bearer_ended": ["p_person_id"],
        "push_enqueue_bearer_request": ["p_request_id"],
    }


async def test_the_table_is_forced_and_read_only_for_the_application(db_env: DbEnv) -> None:
    assert await admin_query(
        db_env.admin_url,
        "SELECT relrowsecurity, relforcerowsecurity, pg_get_userbyid(relowner), "
        "has_table_privilege('opendong_app', oid, 'SELECT'), "
        "has_table_privilege('opendong_app', oid, 'INSERT, UPDATE, DELETE, TRUNCATE'), "
        "has_any_column_privilege('opendong_app', oid, 'INSERT, UPDATE') "
        "FROM pg_class WHERE oid = 'bearer_consents'::regclass",
    ) == [(True, True, "opendong_owner", True, False, False)]
