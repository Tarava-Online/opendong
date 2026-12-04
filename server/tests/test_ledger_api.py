"""The ledger through the API (ADR-0007): finalize posts, the dong view, reopen, guest dues,
the own ledger, an IDOR case for every served ledger operation, and the races of the service."""

import asyncio
from pathlib import Path

import pytest
import yaml

from app.errors import CHECK_VIOLATIONS
from app.ledger import dong
from tests.conftest import DbEnv, admin_query
from tests.debts_helpers import DEBT_ROUTES
from tests.events_helpers import FixedClock, World, day, make_world
from tests.expenses_helpers import add, changed, lump, paid, put
from tests.fund_helpers import FUND_ROUTES
from tests.groups_helpers import UNKNOWN, User, Users, error
from tests.ledger_helpers import (
    BALANCES,
    Standard,
    balances,
    broken,
    due_ids,
    entries,
    journal,
    standard,
    state,
)
from tests.test_fund_db import _leave
from tests.test_transfer_receipts import RECEIPT_ROUTES

CONTRACT = Path(__file__).resolve().parents[2] / "contract" / "openapi.yaml"
NOT_FOUND = (404, "not_found")
ROUNDS = range(5)


@pytest.fixture
async def world(make_api) -> World:
    return await make_world(Users(await make_api(clock=FixedClock())))


@pytest.fixture
async def std(world: World) -> Standard:
    return await standard(world)


def mine(world: World, suffix: str = "", group: dict | None = None) -> str:
    return f"/v1/groups/{(group or world.group)['id']}/ledger/me{suffix}"


def received(world: World, event: dict, due: str) -> str:
    return world.url(event, f"/guest-dues/{due}/received")


async def ok(r) -> object:
    assert r.status_code == 200, r.text
    return r.json()


async def finalize(world: World, std: Standard) -> dict:
    return await ok(await world.alice.post(world.url(std.event, "/finalize")))


async def view(user: User, world: World, event: dict) -> dict:
    return await ok(await user.get(world.url(event, "/dong")))


def bearers(world: World, body: dict) -> dict[str, tuple]:
    names = {pid: name for name, pid in world.pid.items()}
    return {
        names[b["person_id"]]: (b["paid"], b["charged"], b["guest_held"], b["net"])
        for b in body["bearers"]
    }


# paid, charged, guest_held, net
STANDARD_BEARERS = {
    "alice": (4000, 1000, 500, 3000),
    "bob": (0, 1500, 0, -1500),
    "carol": (0, 1000, 0, -1000),
}


def check_shares(body: dict) -> None:
    """Every share belongs to someone: per bearer the shares are what is charged, and what
    nobody is charged for is what the guests owe."""
    assert sum(p["share"] for p in body["participants"]) == body["total"]
    charged: dict[str, int] = {}
    for participant in body["participants"]:
        if participant["bearer_person_id"] is not None:
            bearer = participant["bearer_person_id"]
            charged[bearer] = charged.get(bearer, 0) + participant["share"]
    assert {b["person_id"]: b["charged"] for b in body["bearers"] if b["charged"]} == {
        person: share for person, share in charged.items() if share
    }
    own = sum(p["share"] for p in body["participants"] if p["guest_mode"] == "self")
    assert own == sum(d["amount"] for d in body["guest_dues"])
    assert sum(b["charged"] for b in body["bearers"]) + own == body["total"]
    assert sum(b["paid"] for b in body["bearers"]) == body["total"]
    assert all(b["net"] == b["paid"] - b["charged"] for b in body["bearers"])


# ---------------------------------------------------------------- finalize and the dong
async def test_a_preview_and_the_finalized_view(db_env: DbEnv, world: World, std: Standard) -> None:
    preview = await view(world.carol, world, std.event)
    assert (preview["preview"], preview["total"]) == (True, 4000)
    assert bearers(world, preview) == STANDARD_BEARERS
    assert [
        (p["kind"], p["id"], p["weight_permille"], p["bearer_person_id"], p["guest_mode"])
        for p in preview["participants"]
        if p["kind"] == "guest" or p["id"] == world.pid["child"]
    ] == [
        ("attendee", world.pid["child"], 500, world.pid["bob"], None),
        ("guest", std.guest["id"], 500, None, "self"),
    ]
    assert preview["guest_dues"] == [
        {
            "id": None,
            "guest_id": std.guest["id"],
            "creditor_person_id": world.pid["alice"],
            "amount": 500,
            "received_at": None,
            "can_mark": False,
        }
    ]
    check_shares(preview)
    assert await journal(db_env) == [[], [], []]  # a preview writes nothing

    done = await finalize(world, std)
    assert done["status"] == "finalized" and done["capabilities"]["can_reopen"] is True
    assert await balances(db_env, world) == BALANCES
    assert await broken(db_env) == []
    (due,) = await due_ids(db_env, std.event["id"])
    for user in (world.alice, world.bob, world.carol):
        body = await view(user, world, std.event)
        assert body["preview"] is False and body["total"] == 4000
        assert body["participants"] == preview["participants"]
        assert body["bearers"] == preview["bearers"]
        assert body["guest_dues"] == [
            preview["guest_dues"][0] | {"id": due, "can_mark": user is world.alice}
        ]
        check_shares(body)


async def test_the_preview_follows_the_live_values(world: World, std: Standard) -> None:
    r = await world.alice.person(world.group, world.pid["carol"], weight_permille=500)
    assert r.status_code == 200, r.text
    after = bearers(world, await view(world.alice, world, std.event))
    assert after["carol"][1] < 1000 < after["alice"][1]
    await finalize(world, std)
    frozen = await view(world.alice, world, std.event)
    r = await world.alice.person(world.group, world.pid["carol"], weight_permille=1000)
    assert r.status_code == 200, r.text
    assert await view(world.alice, world, std.event) == frozen


async def test_the_shares_of_every_kind_of_participant(
    db_env: DbEnv, world: World, std: Standard
) -> None:
    await world.guest(world.alice, std.event, mode="sponsor", sponsor_person_id=world.pid["carol"])
    await world.guest(world.alice, std.event, mode="shared", weight_permille=333)
    await world.guest(world.alice, std.event, weight_permille=777)
    await add(world.bob, world, std.event, lump(world, {"bob": 1001, "carol": 998}))
    preview = await view(world.alice, world, std.event)
    check_shares(preview)
    await finalize(world, std)
    body = await view(world.alice, world, std.event)
    check_shares(body)
    assert (body["participants"], body["bearers"]) == (preview["participants"], preview["bearers"])
    assert [(d["guest_id"], d["creditor_person_id"], d["amount"]) for d in body["guest_dues"]] == [
        (d["guest_id"], d["creditor_person_id"], d["amount"])
        for d in sorted(preview["guest_dues"], key=lambda d: (d["guest_id"], -d["amount"]))
    ]
    # The view against the posted lines.
    rows = await admin_query(
        db_env.admin_url,
        "SELECT person_id::text, component, abs(amount) FROM ledger_lines WHERE account = 'member'",
    )
    assert sorted(rows) == sorted(
        (b["person_id"], component, b[component])
        for b in body["bearers"]
        for component in ("paid", "charged", "guest_held")
        if b[component]
    )
    assert await broken(db_env) == []


async def test_the_finalized_view_is_the_ledger_even_after_an_engine_change(
    world: World, std: Standard, monkeypatch: pytest.MonkeyPatch
) -> None:
    await finalize(world, std)
    before = await view(world.alice, world, std.event)
    real = dong.compute

    def another_engine(data):
        """Charges and dues that differ from the posted ones."""
        result = real(data)
        persons = tuple(
            type(p)(p.person_id, p.paid + 1, p.charged + 7, p.guest_held + 3, p.net - 6)
            for p in result.persons
        )
        return type(result)(
            result.total, result.attendance_shares, result.guest_shares, persons, ()
        )

    monkeypatch.setattr(dong, "compute", another_engine)
    after = await view(world.alice, world, std.event)
    assert (after["total"], after["bearers"], after["guest_dues"]) == (
        before["total"],
        before["bearers"],
        before["guest_dues"],
    )


@pytest.mark.parametrize("status", ["scheduled", "finalized"])
async def test_the_dong_of_an_event_without_expenses(
    db_env: DbEnv, world: World, status: str
) -> None:
    event = await world.event(world.alice, ("alice", "child"), status=status)
    body = await view(world.alice, world, event)
    assert (body["preview"], body["total"], body["guest_dues"]) == (status == "scheduled", 0, [])
    assert bearers(world, body) == {"alice": (0, 0, 0, 0), "bob": (0, 0, 0, 0)}
    assert await journal(db_env) == [[], [], []]


async def test_a_bearer_whose_share_is_zero_is_listed(world: World) -> None:
    event = await world.event(world.alice, ("alice", "bob", "carol"))
    await add(world.alice, world, event, lump(world, {"alice": 1}))
    preview = await view(world.alice, world, event)
    await ok(await world.alice.post(world.url(event, "/finalize")))
    body = await view(world.alice, world, event)
    assert body["bearers"] == preview["bearers"] and len(body["bearers"]) == 3
    check_shares(body)


@pytest.mark.parametrize("status", ["draft", "cancelled"])
async def test_a_draft_or_cancelled_event_has_no_dong(world: World, status: str) -> None:
    event = await world.event(world.alice, status=status)
    r = await world.alice.get(world.url(event, "/dong"))
    assert error(r) == (409, "invalid_transition")


async def test_no_dong_without_an_attendee(world: World) -> None:
    event = await world.event(world.alice, ())
    r = await world.alice.get(world.url(event, "/dong"))
    assert error(r) == (409, "no_attendees")


async def test_a_future_event_has_a_preview(world: World) -> None:
    event = await world.event(world.alice, start_date=day(30))
    assert (await view(world.alice, world, event))["preview"] is True


# ---------------------------------------------------------------- reopen
async def test_reopen_edit_and_finalize_again(db_env: DbEnv, world: World, std: Standard) -> None:
    done = await finalize(world, std)
    r = await world.alice.post(world.url(std.event, "/reopen"))
    reopened = await ok(r)
    assert (reopened["status"], reopened["finalized_at"]) == ("scheduled", None)
    assert reopened["capabilities"]["can_reopen"] is False
    assert reopened["capabilities"]["can_edit"] is True
    assert not any(a["frozen"] for a in reopened["attendees"])
    assert done["attendees"][0]["frozen"] is True
    assert await balances(db_env, world) == {}
    assert (await view(world.alice, world, std.event))["preview"] is True
    body = changed(std.expense, amount=8000, payers=paid(world, {"alice": 8000}))
    await ok(await put(world.alice, world, std.event, std.expense, body))
    await finalize(world, std)
    assert await balances(db_env, world) == {name: 2 * value for name, value in BALANCES.items()}
    assert (await view(world.alice, world, std.event))["total"] == 8000
    assert await entries(db_env, std.event["id"]) == ["event", "event", "event_reversal"]
    assert await broken(db_env) == []


async def test_who_is_told_that_a_reopen_is_possible(world: World) -> None:
    event = await world.event(world.alice, ("alice", "bob", "dan"), status="finalized")
    for user, expected in ((world.alice, True), (world.dan, True), (world.bob, False)):
        body = await ok(await user.get(world.url(event)))
        assert body["capabilities"]["can_reopen"] is expected


async def test_the_refusals_of_a_reopen(db_env: DbEnv, world: World, std: Standard) -> None:
    url = world.url(std.event, "/reopen")
    assert error(await world.bob.post(url)) == (403, "not_admin")
    assert error(await world.alice.post(url)) == (409, "not_finalized")
    await finalize(world, std)
    assert error(await world.bob.post(url)) == (403, "not_admin")
    (due,) = await due_ids(db_env, std.event["id"])
    await ok(await world.alice.call("PUT", received(world, std.event, due)))
    before = await journal(db_env)
    assert error(await world.alice.post(url)) == (409, "guest_due_received")
    await ok(await world.alice.delete(received(world, std.event, due)))
    await admin_query(db_env.admin_url, "UPDATE groups SET open_events = 500")
    assert error(await world.alice.post(url)) == (409, "limit_reached")
    await admin_query(db_env.admin_url, "UPDATE groups SET open_events = 0")
    assert error(await world.carol.leave(world.group)) == (409, "open_balance")
    await _leave(db_env, world, "carol", "left")
    assert error(await world.alice.post(url)) == (409, "member_left")
    assert (await journal(db_env))[:2] == before[:2]
    assert await state(db_env, std.event["id"]) == ("finalized", True, 4)


async def test_a_deleted_account_blocks_the_reopen(world: World, std: Standard) -> None:
    await finalize(world, std)
    assert error(await world.carol.delete_account()) == (409, "balance_not_zero")
    assert (await world.carol.delete_account(confirm_balance=True)).status_code == 204
    r = await world.alice.post(world.url(std.event, "/reopen"))
    assert error(r) == (409, "member_left")


async def test_a_reopen_that_takes_the_view_away_stands(db_env: DbEnv, world: World) -> None:
    """Dan, an admin, sees the event as the bearer of Carol at the finalize. By the reopen
    Carol bears her own share again, so Dan may not see it: the answer is 204 without a body."""
    r = await world.carol.person(world.group, world.pid["carol"], bearer_person_id=world.pid["dan"])
    assert r.status_code == 200, r.text
    event = await world.event(world.alice, ("alice", "carol"))
    await add(world.alice, world, event, lump(world, {"alice": 100}))
    await ok(await world.alice.post(world.url(event, "/finalize")))
    r = await world.carol.person(
        world.group, world.pid["carol"], bearer_person_id=world.pid["carol"]
    )
    assert r.status_code == 200, r.text
    await ok(await world.dan.get(world.url(event)))
    r = await world.dan.post(world.url(event, "/reopen"))
    assert (r.status_code, r.content) == (204, b"")
    assert await state(db_env, event["id"]) == ("scheduled", False, 0)
    assert await entries(db_env, event["id"]) == ["event", "event_reversal"]
    assert error(await world.dan.get(world.url(event))) == NOT_FOUND
    # Dan's own lines stay, without the event.
    lines = await ok(await world.dan.get(mine(world, "/entries")))
    assert sorted(line["amount"] for line in lines) == [-50, 50]
    assert [line["event"] for line in lines] == [None, None]
    assert {line["kind"] for line in lines} == {"event", "event_reversal"}


# ---------------------------------------------------------------- guest dues
async def test_mark_and_unmark_a_due(db_env: DbEnv, world: World, std: Standard) -> None:
    await finalize(world, std)
    (due,) = await due_ids(db_env, std.event["id"])
    url = received(world, std.event, due)
    first = await ok(await world.alice.call("PUT", url))
    assert first == {
        "id": due,
        "guest_id": std.guest["id"],
        "creditor_person_id": world.pid["alice"],
        "amount": 500,
        "received_at": first["received_at"],
        "can_mark": True,
    }
    assert first["received_at"] is not None
    assert await ok(await world.alice.call("PUT", url)) == first
    (seen,) = (await view(world.bob, world, std.event))["guest_dues"]
    assert seen == first | {"can_mark": False}
    for _ in range(2):
        assert await ok(await world.alice.delete(url)) == first | {"received_at": None}
    assert await balances(db_env, world) == BALANCES
    for method in ("PUT", "DELETE"):
        assert error(await world.bob.call(method, url)) == (403, "not_creditor")
        r = await world.alice.call(method, received(world, std.event, UNKNOWN))
        assert error(r) == NOT_FOUND


async def test_the_dues_go_with_a_reopen(db_env: DbEnv, world: World, std: Standard) -> None:
    await finalize(world, std)
    (due,) = await due_ids(db_env, std.event["id"])
    await ok(await world.alice.post(world.url(std.event, "/reopen")))
    r = await world.alice.call("PUT", received(world, std.event, due))
    assert error(r) == NOT_FOUND
    # And the guest can be removed again.
    r = await world.alice.delete(world.url(std.event, f"/guests/{std.guest['id']}"))
    assert r.status_code == 204, r.text


# ---------------------------------------------------------------- the own ledger
async def test_my_balance(world: World, std: Standard) -> None:
    zero = {"balance": 0, "deposit": 0, "waiting_for_me": 0}
    assert await ok(await world.alice.get(mine(world))) == zero
    await finalize(world, std)
    for name in ("alice", "bob", "carol", "dan"):
        body = await ok(await getattr(world, name).get(mine(world)))
        assert body == zero | {"balance": BALANCES.get(name, 0)}
    assert await ok(await world.eve.get(mine(world, group=world.other))) == zero


async def test_my_entries(world: World, std: Standard) -> None:
    assert await ok(await world.alice.get(mine(world, "/entries"))) == []
    await finalize(world, std)
    lines = await ok(await world.alice.get(mine(world, "/entries")))
    # The amount is the change of the caller's balance.
    assert sorted((line["component"], line["amount"]) for line in lines) == [
        ("charged", -1000),
        ("guest_held", -500),
        ("paid", 4000),
    ]
    for line in lines:
        assert line == {
            "id": line["id"],
            "kind": "event",
            "account": "member",
            "component": line["component"],
            "amount": line["amount"],
            "event": {"id": std.event["id"], "name": "Trip"},
            "transfer_id": None,
            "debt_id": None,
            "parties": None,
            "created_at": line["created_at"],
        }
    (own,) = await ok(await world.bob.get(mine(world, "/entries")))
    assert (own["component"], own["amount"]) == ("charged", -1500)
    assert await ok(await world.dan.get(mine(world, "/entries"))) == []


async def test_my_entries_are_paged_newest_first(world: World, std: Standard) -> None:
    await finalize(world, std)
    await ok(await world.alice.post(world.url(std.event, "/reopen")))
    await finalize(world, std)
    everything = await ok(await world.alice.get(mine(world, "/entries?limit=100")))
    assert [line["kind"] for line in everything] == (
        ["event"] * 3 + ["event_reversal"] * 3 + ["event"] * 3
    )
    assert sum(line["amount"] for line in everything) == BALANCES["alice"]
    assert [line["created_at"] for line in everything] == sorted(
        (line["created_at"] for line in everything), reverse=True
    )
    for size in (1, 2, 4, 9):
        seen, cursor = [], None
        while True:
            query = f"?limit={size}" + (f"&cursor={cursor}" if cursor else "")
            r = await world.alice.get(mine(world, "/entries" + query))
            seen += await ok(r)
            cursor = r.headers.get("next-cursor")
            if cursor is None:
                break
        assert seen == everything, size
    # Somebody else's cursor moves the position and shows the caller's own lines only.
    cursor = (await world.alice.get(mine(world, "/entries?limit=1"))).headers["next-cursor"]
    own = {line["id"] for line in await ok(await world.bob.get(mine(world, "/entries")))}
    theirs = await ok(await world.bob.get(mine(world, f"/entries?cursor={cursor}")))
    assert {line["id"] for line in theirs} <= own


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("cursor=", 400),
        ("cursor=nonsense", 400),
        ("cursor=MjAyNi0wMS0wMXxub3QtYS11dWlk", 400),
        # A time without a zone.
        ("cursor=MjAyNi0wMS0wMVQwMDowMDowMHwwMDAwMDAwMC0wMDAwLTQwMDAtODAwMC0wMDAwMDAwMDAwMDA", 400),
        ("cursor=" + "a" * 201, 422),
        ("limit=0", 422),
        ("limit=101", 422),
    ],
)
async def test_bad_paging(world: World, query: str, expected: int) -> None:
    r = await world.alice.get(mine(world, f"/entries?{query}"))
    assert r.status_code == expected, r.text
    if expected == 400:
        assert r.json() == {"error": "invalid_cursor"}


# ---------------------------------------------------------------- IDOR
# operationId -> (method, path below the group).
EVENT_ROUTES = {
    "eventDong": ("GET", "/events/{event}/dong"),
    "eventReopen": ("POST", "/events/{event}/reopen"),
    "guestDueMarkReceived": ("PUT", "/events/{event}/guest-dues/{due}/received"),
    "guestDueUnmarkReceived": ("DELETE", "/events/{event}/guest-dues/{due}/received"),
}
OWN_ROUTES = {
    "ledgerMine": ("GET", "/ledger/me"),
    "ledgerMyEntries": ("GET", "/ledger/me/entries"),
    "myStatementGet": ("GET", "/ledger/me/statement"),
    "settlementMine": ("GET", "/settlement"),
}


def test_the_idor_tables_cover_every_served_ledger_operation() -> None:
    spec = yaml.safe_load(CONTRACT.read_text(encoding="utf-8"))
    served = {
        op["operationId"]
        for item in spec["paths"].values()
        for op in item.values()
        if isinstance(op, dict) and "ledger" in op.get("tags", []) and "x-opendong-status" not in op
    }
    tables = (EVENT_ROUTES, OWN_ROUTES, FUND_ROUTES, DEBT_ROUTES, RECEIPT_ROUTES)
    assert served == set().union(*tables)


async def _call(user: User, operation: str, group: str, event: str = "", due: str = ""):
    method, path = (EVENT_ROUTES | OWN_ROUTES)[operation]
    return await user.call(method, f"/v1/groups/{group}" + path.format(event=event, due=due))


@pytest.fixture
async def hidden(db_env: DbEnv, world: World) -> tuple[dict, str]:
    """A finalized event of Alice and Carol with a due: not for Bob or Dan."""
    event = await world.event(world.alice, ("alice", "carol"))
    await world.guest(world.alice, event)
    await add(world.alice, world, event)
    await ok(await world.alice.post(world.url(event, "/finalize")))
    (due,) = await due_ids(db_env, event["id"])
    return event, due


@pytest.mark.parametrize("operation", EVENT_ROUTES)
@pytest.mark.parametrize("intruder", ["bob", "dan"])
async def test_idor_who_does_not_see_the_event_gets_404(
    db_env: DbEnv, world: World, hidden: tuple[dict, str], intruder: str, operation: str
) -> None:
    event, due = hidden
    before = await journal(db_env)
    user = getattr(world, intruder)
    r = await _call(user, operation, world.group["id"], event["id"], due)
    assert error(r) == NOT_FOUND
    unknown = await _call(user, operation, world.group["id"], UNKNOWN, UNKNOWN)
    assert (unknown.status_code, unknown.content) == (r.status_code, r.content)
    assert await journal(db_env) == before
    assert await state(db_env, event["id"]) == ("finalized", True, 2)


@pytest.mark.parametrize("operation", EVENT_ROUTES)
async def test_idor_another_group_gets_404(
    db_env: DbEnv, world: World, hidden: tuple[dict, str], operation: str
) -> None:
    event, due = hidden
    before = await journal(db_env)
    for user, group in (
        (world.eve, world.group),
        (world.eve, world.other),
        # Alice with her own ids under a group she is not in.
        (world.alice, world.other),
    ):
        r = await _call(user, operation, group["id"], event["id"], due)
        assert error(r) == NOT_FOUND
    assert await journal(db_env) == before


@pytest.mark.parametrize("operation", ["guestDueMarkReceived", "guestDueUnmarkReceived"])
async def test_idor_a_due_of_another_event(
    db_env: DbEnv, world: World, hidden: tuple[dict, str], std: Standard, operation: str
) -> None:
    event, due = hidden
    await finalize(world, std)
    (other,) = await due_ids(db_env, std.event["id"])
    before = await journal(db_env)
    for event_id, due_id in ((event["id"], other), (std.event["id"], due)):
        r = await _call(world.alice, operation, world.group["id"], event_id, due_id)
        assert error(r) == NOT_FOUND
    assert await journal(db_env) == before


@pytest.mark.parametrize("operation", OWN_ROUTES)
async def test_idor_the_own_ledger_of_another_group_gets_404(
    world: World, hidden: tuple[dict, str], operation: str
) -> None:
    for user, group in ((world.eve, world.group["id"]), (world.alice, world.other["id"])):
        r = await _call(user, operation, group)
        assert error(r) == NOT_FOUND
        unknown = await _call(user, operation, UNKNOWN)
        assert (unknown.status_code, unknown.content) == (r.status_code, r.content)


async def test_idor_the_own_ledger_shows_nobody_else(
    world: World, hidden: tuple[dict, str]
) -> None:
    for name in ("bob", "dan"):
        user = getattr(world, name)
        assert (await ok(await _call(user, "ledgerMine", world.group["id"])))["balance"] == 0
        assert await ok(await _call(user, "ledgerMyEntries", world.group["id"])) == []


@pytest.mark.parametrize("operation", EVENT_ROUTES | OWN_ROUTES)
async def test_idor_a_member_who_left_gets_404(
    db_env: DbEnv, world: World, hidden: tuple[dict, str], operation: str
) -> None:
    event, due = hidden
    assert error(await world.carol.leave(world.group)) == (409, "open_balance")
    await _leave(db_env, world, "carol", "left")
    r = await _call(world.carol, operation, world.group["id"], event["id"], due)
    assert error(r) == NOT_FOUND


@pytest.mark.parametrize("operation", EVENT_ROUTES | OWN_ROUTES)
async def test_the_ledger_needs_a_token(
    world: World, hidden: tuple[dict, str], operation: str
) -> None:
    event, due = hidden
    method, path = (EVENT_ROUTES | OWN_ROUTES)[operation]
    url = f"/v1/groups/{world.group['id']}" + path.format(event=event["id"], due=due)
    r = await world.alice.api.client.request(method, url)
    assert error(r) == (401, "unauthenticated")


# ---------------------------------------------------------------- races through the API
def _answer(r) -> tuple[int, str | None]:
    assert r.status_code < 500, r.text
    return r.status_code, r.json().get("error") if r.status_code >= 400 else None


async def _race(round_: int, first, second) -> list[tuple[int, str | None]]:
    calls = [first, second]
    if round_ % 2:
        calls.reverse()
    answers = [_answer(r) for r in await asyncio.gather(*calls)]
    return answers[::-1] if round_ % 2 else answers


@pytest.mark.parametrize("round_", ROUNDS)
async def test_a_reopen_against_a_finalize(
    db_env: DbEnv, world: World, std: Standard, round_: int
) -> None:
    await finalize(world, std)
    reopened, finalized = await _race(
        round_,
        world.alice.post(world.url(std.event, "/reopen")),
        world.alice.post(world.url(std.event, "/finalize")),
    )
    assert reopened == (200, None)
    assert finalized in ((200, None), (409, "invalid_transition"))
    expected = "finalized" if finalized == (200, None) else "scheduled"
    assert (await state(db_env, std.event["id"]))[0] == expected
    assert await broken(db_env) == []


@pytest.mark.parametrize("round_", ROUNDS)
async def test_two_reopens_and_two_finalizes(
    db_env: DbEnv, world: World, std: Standard, round_: int
) -> None:
    for step, loser in (("finalize", "invalid_transition"), ("reopen", "not_finalized")):
        url = world.url(std.event, f"/{step}")
        answers = await _race(round_, world.alice.post(url), world.alice.post(url))
        assert sorted(answers, key=str) == [(200, None), (409, loser)]
        assert await broken(db_env) == []
    assert await entries(db_env, std.event["id"]) == ["event", "event_reversal"]


# who leaves and how: the allowed outcomes (reopen, leave). The finalize leaves a balance, so
# leaving and removal pass only after the reopen; a deletion is confirmed.
LEAVE_RACES = {
    # Carol pays nothing: after a reopen she may still go.
    ("carol", "leave"): {
        ((200, None), (204, None)),
        ((200, None), (409, "open_balance")),
    },
    # Bob, a payer, may not leave a scheduled event.
    ("bob", "leave"): {
        ((200, None), (409, "member_is_payer")),
        ((200, None), (409, "open_balance")),
    },
    ("carol", "remove"): {
        ((200, None), (204, None)),
        ((200, None), (409, "open_balance")),
    },
    ("carol", "delete_account"): {
        ((200, None), (204, None)),
        ((409, "member_left"), (204, None)),
    },
    ("bob", "delete_account"): {
        ((200, None), (409, "member_is_payer")),
        ((409, "member_left"), (204, None)),
    },
}


@pytest.mark.parametrize("round_", ROUNDS)
@pytest.mark.parametrize("race", LEAVE_RACES, ids="-".join)
async def test_a_reopen_against_a_leave(
    db_env: DbEnv, world: World, std: Standard, race: tuple[str, str], round_: int
) -> None:
    name, how = race
    body = changed(std.expense, payers=paid(world, {"alice": 3000, "bob": 1000}))
    await ok(await put(world.alice, world, std.event, std.expense, body))
    await finalize(world, std)
    if how == "remove":
        leave = world.alice.remove(world.group, world.pid[name])
    elif how == "leave":
        leave = getattr(world, name).leave(world.group)
    else:
        leave = getattr(world, name).delete_account(confirm_balance=True)
    outcome = await _race(round_, world.alice.post(world.url(std.event, "/reopen")), leave)
    assert tuple(outcome) in LEAVE_RACES[race]
    assert await broken(db_env) == []


# ---------------------------------------------------------------- errors
def test_the_handler_knows_the_names_of_0010() -> None:
    assert {
        "opendong_ledger_not_found": (404, "not_found"),
        "opendong_ledger_not_manager": (403, "not_admin"),
        "opendong_reopen_not_finalized": (409, "not_finalized"),
        "opendong_reopen_member_left": (409, "member_left"),
        "opendong_reopen_due_received": (409, "guest_due_received"),
        "opendong_reopen_limit": (409, "limit_reached"),
        "opendong_due_not_creditor": (403, "not_creditor"),
    }.items() <= CHECK_VIOLATIONS.items()
    # What only a defect of the server could raise stays a 500.
    assert not [n for n in CHECK_VIOLATIONS if n.startswith("opendong_post_")]
    assert "opendong_event_unposted" not in CHECK_VIOLATIONS
