"""Visibility and IDOR on every expense route (ADR-0006, test items 1 to 8)."""

from pathlib import Path

import pytest
import yaml

from tests.conftest import DbEnv
from tests.events_helpers import FixedClock, World, day, make_world
from tests.expenses_helpers import (
    add,
    attach,
    base,
    changed,
    drop_receipt,
    itemised,
    jpeg,
    lump,
    put,
    remove,
    stored,
    upload,
    url,
)
from tests.groups_helpers import UNKNOWN, User, Users, error

CONTRACT = Path(__file__).resolve().parents[2] / "contract" / "openapi.yaml"
NOT_FOUND = (404, "not_found")

_BODY = {
    "title": "Taken",
    "category": "other",
    "kind": "lump",
    "amount": 5,
    "payers": [{"person_id": "{person}", "amount": 5}],
}
# operationId -> (method, path below /expenses, a body that passes the schema).
ROUTES: dict[str, tuple[str, str, dict | None]] = {
    "expensesList": ("GET", "", None),
    "expenseCreate": ("POST", "", _BODY | {"id": "{new}"}),
    "expenseGet": ("GET", "/{expense}", None),
    "expenseUpdate": ("PUT", "/{expense}", _BODY | {"version": 1}),
    "expenseDelete": ("DELETE", "/{expense}?version=1", None),
    "expenseHistory": ("GET", "/{expense}/history", None),
    # UPLOAD: a POST whose body is a multipart photo.
    "expenseReceiptCreate": ("UPLOAD", "/{expense}/receipts", None),
    "expenseReceiptDelete": ("DELETE", "/{expense}/receipts/{receipt}", None),
}
# The routes that name one expense.
ONE = (
    "expenseGet",
    "expenseUpdate",
    "expenseDelete",
    "expenseHistory",
    "expenseReceiptCreate",
    "expenseReceiptDelete",
)
NEW_ID = "11111111-1111-4111-8111-111111111111"


@pytest.fixture
async def world(make_api) -> World:
    return await make_world(Users(await make_api(clock=FixedClock())))


async def call(
    user: User,
    operation: str,
    group: str,
    event: str,
    expense: str,
    person: str,
    receipt: str = UNKNOWN,
) -> object:
    method, suffix, body = ROUTES[operation]
    if body is not None:
        body = body | {"payers": [{"person_id": person, "amount": 5}]}
        if body.get("id") == "{new}":
            body["id"] = NEW_ID
    path = f"/v1/groups/{group}/events/{event}/expenses" + suffix.format(
        expense=expense, receipt=receipt
    )
    if method == "UPLOAD":
        return await user.api.client.post(
            path,
            files={"file": ("a.jpg", jpeg(), "image/jpeg")},
            headers=user.api.bearer(user.tokens),
        )
    return await user.call(method, path, body)


async def _with_receipt(user: User, world: World, event: dict, body: dict) -> tuple[dict, str]:
    """An expense with one receipt, so the receipt routes have something real to name."""
    expense = await attach(user, world, event, await add(user, world, event, body))
    return expense, expense["receipts"][0]["id"]


def test_the_route_table_covers_every_expense_operation() -> None:
    spec = yaml.safe_load(CONTRACT.read_text(encoding="utf-8"))
    operations = {
        op["operationId"]: op.get("x-opendong-status")
        for item in spec["paths"].values()
        for op in item.values()
        if isinstance(op, dict) and "expenses" in op.get("tags", [])
    }
    assert operations == dict.fromkeys(ROUTES)  # every one, and none still planned


async def _same_as_unknown(
    user: User,
    operation: str,
    group: str,
    event: str,
    expense: str,
    person: str,
    receipt: str = UNKNOWN,
) -> None:
    """404, byte for byte what an id that does not exist gives."""
    r = await call(user, operation, group, event, expense, person, receipt)
    assert error(r) == NOT_FOUND, r.text
    unknown = await call(user, operation, group, UNKNOWN, UNKNOWN, person)
    assert (unknown.status_code, unknown.content) == (r.status_code, r.content)


@pytest.mark.parametrize("operation", ROUTES)
@pytest.mark.parametrize("intruder", ["bob", "dan"])
async def test_1_a_non_attending_member_and_admin_get_404(
    db_env: DbEnv, world: World, intruder: str, operation: str
) -> None:
    event = await world.event(world.alice, ("alice", "carol"))
    expense, receipt = await _with_receipt(world.alice, world, event, lump(world))
    before = await stored(db_env)
    await _same_as_unknown(
        getattr(world, intruder),
        operation,
        world.group["id"],
        event["id"],
        expense["id"],
        world.pid["alice"],
        receipt,
    )
    assert await stored(db_env) == before


@pytest.mark.parametrize("operation", ROUTES)
async def test_2_a_user_of_another_group_gets_404(
    db_env: DbEnv, world: World, operation: str
) -> None:
    event = await world.event(world.alice, ("alice",))
    expense, receipt = await _with_receipt(world.alice, world, event, lump(world))
    before = await stored(db_env)
    for group in (world.group["id"], world.other["id"]):
        await _same_as_unknown(
            world.eve, operation, group, event["id"], expense["id"], world.pid["eve"], receipt
        )
    assert await stored(db_env) == before


@pytest.mark.parametrize("operation", ONE)
async def test_3_ids_of_another_event_or_group_are_404(
    db_env: DbEnv, world: World, operation: str
) -> None:
    event = await world.event(world.alice, ("alice",))
    await add(world.alice, world, event)
    second = await world.event(world.alice, ("alice",))
    of_second, receipt = await _with_receipt(world.alice, world, second, lump(world))
    r = await world.eve.post(
        f"/v1/groups/{world.other['id']}/events",
        {"name": "B", "start_date": day(), "attendees": world.attendees("eve")},
    )
    assert r.status_code == 201, r.text
    other_event = r.json()
    r = await world.eve.post(f"/v1/groups/{world.other['id']}/events/{other_event['id']}/publish")
    assert r.status_code == 200, r.text
    r = await world.eve.post(
        f"/v1/groups/{world.other['id']}/events/{other_event['id']}/expenses",
        lump(world, {"eve": 3}),
    )
    assert r.status_code == 201, r.text
    of_eve = r.json()
    before = await stored(db_env)
    for event_id, expense_id in (
        (event["id"], of_second["id"]),  # an expense of another event
        (event["id"], of_eve["id"]),  # of another group
        (event["id"], UNKNOWN),
        (other_event["id"], of_eve["id"]),  # another group's event under this group
    ):
        r = await call(
            world.alice,
            operation,
            world.group["id"],
            event_id,
            expense_id,
            world.pid["alice"],
            receipt,
        )
        assert error(r) == NOT_FOUND, (event_id, expense_id)
    assert await stored(db_env) == before


async def test_3_a_line_of_another_expense_is_invalid(db_env: DbEnv, world: World) -> None:
    event = await world.event(world.alice, ("alice",))
    expense = await add(world.alice, world, event, itemised(world))
    second = await world.event(world.alice, ("alice",))
    foreign = await add(world.alice, world, second, itemised(world))
    before = await stored(db_env)
    for line_id in (foreign["lines"][0]["id"], UNKNOWN):
        lines = [expense["lines"][0] | {"id": line_id}, expense["lines"][1]]
        r = await put(world.alice, world, event, expense, changed(expense, lines=lines))
        assert error(r) == (400, "invalid_line")
    assert await stored(db_env) == before


@pytest.mark.parametrize("operation", ROUTES)
async def test_4_a_draft_is_the_organizers_only(
    db_env: DbEnv, world: World, operation: str
) -> None:
    event = await world.event(world.alice, ("alice", "carol", "dan", "child"), status="draft")
    ids = (world.group["id"], event["id"], UNKNOWN, world.pid["alice"])
    for user in (world.carol, world.dan, world.bob):
        assert error(await call(user, operation, *ids)) == NOT_FOUND
    r = await call(world.alice, operation, *ids)
    if operation == "expensesList":
        assert r.status_code == 200 and r.json()["can_add"] is False
    elif operation == "expenseCreate":
        assert error(r) == (409, "not_editable")
    else:
        # A draft holds no expense, so there is none to name.
        assert error(r) == NOT_FOUND
    assert await stored(db_env) == [[], [], [], [], []]


async def _bob_bears_carol(world: World, attendees: tuple[str, ...] = ()) -> dict:
    """Alice's event in which Bob does not attend and bears Carol's share."""
    body = {
        "name": "n",
        "start_date": day(),
        "attendees": [{"person_id": world.pid["carol"], "bearer_person_id": world.pid["bob"]}]
        + world.attendees("alice", *attendees),
    }
    r = await world.alice.post(world.base, body)
    assert r.status_code == 201, r.text
    r = await world.alice.post(world.url(r.json(), "/publish"))
    assert r.status_code == 200, r.text
    return r.json()


async def test_5_the_effective_bearer_reads_and_adds(db_env: DbEnv, world: World) -> None:
    event = await _bob_bears_carol(world)
    expense = await add(world.alice, world, event)
    for suffix in ("", f"/{expense['id']}", f"/{expense['id']}/history"):
        assert (await world.bob.get(base(world, event, suffix))).status_code == 200
    # Not attending: Bob cannot be a payer, so cannot become an editor that way either.
    r = await world.bob.post(base(world, event), lump(world, {"bob": 1}))
    assert error(r) == (400, "invalid_payer")
    own = await add(world.bob, world, event, lump(world, {"carol": 1}))
    assert own["can_edit"] is True
    before = await stored(db_env)
    r = await put(world.bob, world, event, expense, changed(expense))
    assert error(r) == (403, "not_expense_editor")
    r = await put(
        world.bob,
        world,
        event,
        expense,
        changed(expense, payers=lump(world, {"bob": 1000})["payers"]),
    )
    assert error(r) == (403, "not_expense_editor")
    assert error(await remove(world.bob, world, event, expense)) == (403, "not_expense_editor")
    r = await upload(world.bob, world, event, expense)
    assert error(r) == (403, "not_expense_editor")
    r = await drop_receipt(world.bob, world, event, expense, UNKNOWN)
    assert error(r) == (403, "not_expense_editor")
    assert await stored(db_env) == before
    # The creator of an expense edits it, receipts included.
    own = await attach(world.bob, world, event, own)
    assert (await remove(world.bob, world, event, own)).status_code == 204


@pytest.mark.parametrize(
    "operation",
    ["expenseUpdate", "expenseDelete", "expenseReceiptCreate", "expenseReceiptDelete"],
)
async def test_6_a_viewer_who_is_no_editor_gets_403(
    db_env: DbEnv, world: World, operation: str
) -> None:
    # Carol attends: not the creator, organizer, admin or payer.
    event = await world.event(world.alice, ("alice", "bob", "carol"))
    expense, receipt = await _with_receipt(world.bob, world, event, lump(world, {"bob": 5}))
    before = await stored(db_env)
    ids = (world.group["id"], event["id"], expense["id"], world.pid["carol"], receipt)
    assert error(await call(world.carol, operation, *ids)) == (403, "not_expense_editor")
    assert await stored(db_env) == before


@pytest.mark.parametrize("operation", ROUTES)
async def test_6_a_creator_who_lost_visibility_gets_404(
    db_env: DbEnv, world: World, operation: str
) -> None:
    event = await world.event(world.alice, ("alice", "bob"))
    expense, receipt = await _with_receipt(world.bob, world, event, lump(world, {"alice": 5}))
    r = await world.alice.call(
        "PUT", world.url(event, "/attendees"), {"attendees": world.attendees("alice")}
    )
    assert r.status_code == 200, r.text
    before = await stored(db_env)
    await _same_as_unknown(
        world.bob,
        operation,
        world.group["id"],
        event["id"],
        expense["id"],
        world.pid["alice"],
        receipt,
    )
    assert await stored(db_env) == before


@pytest.mark.parametrize("operation", ROUTES)
@pytest.mark.parametrize("how", ["organizer_transfer", "attendance", "leave"])
async def test_7_the_former_viewer_gets_404(
    db_env: DbEnv, world: World, how: str, operation: str
) -> None:
    if how == "organizer_transfer":
        # Bob organizes without attending.
        event = await world.event(world.bob, ("alice", "carol"))
        viewer = world.bob
    else:
        event = await world.event(world.alice, ("alice", "carol"))
        viewer = world.carol
    expense, receipt = await _with_receipt(viewer, world, event, lump(world, {"alice": 5}))
    assert (await viewer.get(url(world, event, expense))).status_code == 200
    if how == "organizer_transfer":
        r = await world.bob.call(
            "PUT", world.url(event, "/organizer"), {"organizer_person_id": world.pid["alice"]}
        )
        assert r.status_code == 204, r.text
    elif how == "attendance":
        r = await world.alice.call(
            "PUT", world.url(event, "/attendees"), {"attendees": world.attendees("alice")}
        )
        assert r.status_code == 200, r.text
    else:
        assert (await world.carol.leave(world.group)).status_code == 204
    before = await stored(db_env)
    r = await call(
        viewer,
        operation,
        world.group["id"],
        event["id"],
        expense["id"],
        world.pid["alice"],
        receipt,
    )
    assert error(r) == NOT_FOUND
    assert "url" not in r.text
    assert await stored(db_env) == before


async def test_8_an_id_used_where_the_caller_cannot_look(db_env: DbEnv, world: World) -> None:
    """The same id in an invisible event and in another group collides with nothing."""
    hidden = await world.event(world.alice, ("alice",))
    secret = await add(world.alice, world, hidden)
    r = await world.eve.post(
        f"/v1/groups/{world.other['id']}/events",
        {"name": "B", "start_date": day(), "attendees": world.attendees("eve")},
    )
    other_event = r.json()
    path = f"/v1/groups/{world.other['id']}/events/{other_event['id']}"
    assert (await world.eve.post(f"{path}/publish")).status_code == 200
    r = await world.eve.post(f"{path}/expenses", lump(world, {"eve": 9}, id=secret["id"]))
    assert r.status_code == 201, r.text

    shared = await world.event(world.carol, ("carol",))
    r = await world.carol.post(base(world, shared), lump(world, {"carol": 1}, id=secret["id"]))
    assert r.status_code == 201, r.text
    used = r.json()
    r = await world.carol.post(base(world, shared), lump(world, {"carol": 1}))
    unused = r.json()
    # The answers differ in the ids and the times only.
    varying = {"id", "created_at", "updated_at"}
    assert {k: v for k, v in used.items() if k not in varying} == {
        k: v for k, v in unused.items() if k not in varying
    }
    # For the invisible event itself the answer is the 404 of an unknown one.
    r = await world.carol.post(base(world, hidden), lump(world, {"alice": 1000}, id=secret["id"]))
    assert error(r) == NOT_FOUND
    assert (await world.alice.get(url(world, hidden, secret))).json()["amount"] == 1000
