"""The expense routes (ADR-0006): money, idempotency, changes, history, limits, the effects on
the event routes and the data export."""

import logging
import uuid

import pytest

from tests.conftest import DbEnv, admin_query
from tests.events_helpers import FixedClock, World, make_world
from tests.expenses_helpers import (
    add,
    as_replica,
    base,
    changed,
    itemised,
    line,
    lump,
    paid,
    put,
    remove,
    stored,
    url,
    violations,
)
from tests.groups_helpers import UNKNOWN, User, Users, error

MAX = 1_000_000_000_000


@pytest.fixture
async def world(make_api) -> World:
    return await make_world(Users(await make_api(clock=FixedClock())))


@pytest.fixture
async def event(world: World) -> dict:
    """Alice organizes (and is an admin); Bob and Carol attend, the child too."""
    return await world.event(world.alice, ("alice", "bob", "carol", "child"))


async def _get(user: User, world: World, event: dict, expense: dict) -> dict:
    r = await user.get(url(world, event, expense))
    assert r.status_code == 200, r.text
    return r.json()


async def _list(user: User, world: World, event: dict, query: str = "") -> dict:
    r = await user.get(base(world, event, query))
    assert r.status_code == 200, r.text
    return r.json()


# ---------------------------------------------------------------- create and read
async def test_a_lump_expense(world: World, event: dict) -> None:
    body = lump(world, {"carol": 300, "bob": 700}, title="  Dinner  ")
    r = await world.carol.post(base(world, event), body)
    assert r.status_code == 201, r.text
    expense = r.json()
    payers = sorted(
        [
            {"person_id": world.pid["bob"], "amount": 700, "display_name": "Bob"},
            {"person_id": world.pid["carol"], "amount": 300, "display_name": "Carol"},
        ],
        key=lambda p: p["person_id"],
    )
    stamps = {k: expense.pop(k) for k in ("created_at", "updated_at")}
    assert stamps["created_at"] == stamps["updated_at"]
    assert expense == {
        "id": body["id"],
        "title": "Dinner",
        "category": "food",
        "kind": "lump",
        "amount": 1000,
        "adjustment": 0,
        "created_by_person_id": world.pid["carol"],
        "created_by_display_name": "Carol",
        "payers": payers,
        "line_count": 0,
        "lines": [],
        "receipt_count": 0,
        "receipts": [],
        "version": 1,
        "can_edit": True,
        "deleted_at": None,
    }
    assert await _get(world.carol, world, event, expense) == expense | stamps


async def test_an_itemised_expense_has_the_total_of_the_server(world: World, event: dict) -> None:
    lines = [
        line("Bread", 90, quantity=3, unit_price=30),
        line("می‌وه", 500, quantity=2),
        line("Salt", 10, unit_price=7),
    ]
    expense = await add(world.alice, world, event, itemised(world, lines, adjustment=-100))
    assert (expense["amount"], expense["adjustment"], expense["line_count"]) == (500, -100, 3)
    assert [(e["name"], e["amount"], e["quantity"], e["unit_price"]) for e in expense["lines"]] == [
        ("Bread", 90, 3, 30),
        ("می‌وه", 500, 2, None),
        ("Salt", 10, None, 7),
    ]
    assert len({e["id"] for e in expense["lines"]}) == 3


async def test_the_largest_amounts(world: World, event: dict) -> None:
    await add(world.alice, world, event, lump(world, {"alice": MAX}))
    lines = [line("a", MAX, quantity=100_000, unit_price=MAX // 100_000), line("b", MAX)]
    expense = await add(world.alice, world, event, itemised(world, lines, adjustment=-MAX))
    assert expense["amount"] == MAX
    assert (await _list(world.alice, world, event))["total"] == 2 * MAX


_NOT_INTEGERS = [1.0, 1.5, "1", True, False, None, 0, -1, MAX + 1, 10**30, [1]]


@pytest.mark.parametrize("value", _NOT_INTEGERS)
async def test_money_is_a_strict_integer(
    db_env: DbEnv, world: World, event: dict, value: object
) -> None:
    for body in (
        lump(world) | {"amount": value},
        lump(world) | {"payers": [{"person_id": world.pid["alice"], "amount": value}]},
        itemised(world) | {"lines": [{"name": "x", "amount": value}]},
        itemised(world) | {"lines": [line(unit_price=value)]},
        itemised(world) | {"lines": [line(quantity=value)]},
        itemised(world) | {"adjustment": value},
    ):
        adjustment = body.get("adjustment", 0)
        optional = value is None and body["kind"] == "itemised" and "amount" in body["lines"][0]
        if optional and ("unit_price" in body["lines"][0] or "quantity" in body["lines"][0]):
            continue  # null is allowed for both
        if value in (0, -1) and adjustment is value and "adjustment" in body:
            continue  # a valid adjustment
        r = await world.alice.post(base(world, event), body)
        assert r.status_code == 422, (body, r.text)
    assert await stored(db_env) == [[], [], [], [], []]


async def test_a_float_in_the_raw_body_is_refused(world: World, event: dict) -> None:
    body = lump(world)
    raw = (
        f'{{"id":"{body["id"]}","title":"t","category":"food","kind":"lump","amount":1000.0,'
        f'"payers":[{{"person_id":"{world.pid["alice"]}","amount":1000}}]}}'
    )
    headers = world.alice.api.bearer(world.alice.tokens) | {"content-type": "application/json"}
    r = await world.alice.api.client.post(base(world, event), content=raw, headers=headers)
    assert r.status_code == 422, r.text


@pytest.mark.parametrize(
    "change",
    [
        {"kind": "other"},
        {"kind": None},
        {"category": "rent"},
        {"payers": []},
        {"payers": [{"person_id": UNKNOWN, "amount": 1}] * 21},
        {"lines": [{"name": "x", "amount": 1000}]},  # on a lump
        {"adjustment": 0},  # on a lump
        {"amount": None},
        {"id": "7"},
        {"title": ""},
        {"title": "x" * 257},
        {"version": 1},
        {"extra": 1},
    ],
)
async def test_the_body_schema_of_a_create(world: World, event: dict, change: dict) -> None:
    r = await world.alice.post(base(world, event), lump(world) | change)
    assert r.status_code == 422, r.text


@pytest.mark.parametrize(
    "change",
    [
        {"lines": []},
        {"lines": [line()] * 101},
        {"amount": 400},  # the total is the server's
        {"adjustment": None},
        {"adjustment": MAX + 1},
        {"adjustment": -MAX - 1},
        {"lines": [line(quantity=100_001)]},
        {"lines": [line(id=UNKNOWN)]},  # a new expense has no line ids
        {"lines": [line(id=None)]},
    ],
)
async def test_the_body_schema_of_itemised_lines(world: World, event: dict, change: dict) -> None:
    r = await world.alice.post(base(world, event), itemised(world) | change)
    assert r.status_code == 422, r.text


async def test_a_hundred_lines_are_allowed(db_env: DbEnv, world: World, event: dict) -> None:
    lines = [line(f"n{i}", i + 1) for i in range(100)]
    expense = await add(world.alice, world, event, itemised(world, lines))
    assert [e["name"] for e in expense["lines"]] == [f"n{i}" for i in range(100)]
    assert await violations(db_env) == []


@pytest.mark.parametrize("title", ["   ", "x" * 65, "a‮b", "a\nb", "a\x00b"])
async def test_title_and_line_name_rules(world: World, event: dict, title: str) -> None:
    r = await world.alice.post(base(world, event), lump(world, title=title))
    assert error(r) == (400, "invalid_expense_title")
    r = await world.alice.post(base(world, event), itemised(world, [line(title)]))
    assert error(r) == (400, "invalid_line")


@pytest.mark.parametrize(
    ("body", "code"),
    [
        (lambda w: itemised(w, [line("x", 100, quantity=3, unit_price=30)]), "invalid_line"),
        (
            lambda w: (
                itemised(w, [line("x", 100)], adjustment=-100) | {"payers": paid(w, {"alice": 1})}
            ),
            "invalid_amount",
        ),
        (
            lambda w: (
                itemised(w, [line("x", 100)], adjustment=-101) | {"payers": paid(w, {"alice": 1})}
            ),
            "invalid_amount",
        ),
        (
            lambda w: (
                itemised(w, [line("x", MAX)], adjustment=1) | {"payers": paid(w, {"alice": 1})}
            ),
            "invalid_amount",
        ),
        (
            lambda w: itemised(w, [line("x", MAX)] * 100) | {"payers": paid(w, {"alice": 1})},
            "invalid_amount",
        ),
        (lambda w: lump(w) | {"payers": paid(w, {"alice": 999})}, "payer_sum_mismatch"),
        (lambda w: lump(w) | {"payers": paid(w, {"alice": 1000, "bob": 1})}, "payer_sum_mismatch"),
        (lambda w: lump(w) | {"payers": paid(w, {"alice": 500}) * 2}, "invalid_payer"),
        (lambda w: lump(w, {"dan": 1}), "invalid_payer"),  # a member who does not attend
        (lambda w: lump(w, {"child": 1}), "invalid_payer"),  # a dependent who attends
        (lambda w: lump(w, {"eve": 1}), "invalid_payer"),  # of another group
        (lambda w: lump(w, {"unknown": 1}), "invalid_payer"),
    ],
    ids=str,
)
async def test_the_money_rules(db_env: DbEnv, world: World, event: dict, body, code: str) -> None:
    r = await world.alice.post(base(world, event), body(world))
    assert error(r) == (400, code), r.text
    assert await stored(db_env) == [[], [], [], [], []]


async def test_a_guest_is_no_payer(world: World, event: dict) -> None:
    guest = await world.guest(world.alice, event)
    body = lump(world) | {"payers": [{"person_id": guest["id"], "amount": 1000}]}
    assert error(await world.alice.post(base(world, event), body)) == (400, "invalid_payer")


async def test_the_list_and_its_total(world: World, event: dict) -> None:
    empty = await _list(world.bob, world, event)
    assert empty == {"total": 0, "expense_count": 0, "can_add": True, "expenses": []}
    first = await add(world.alice, world, event, lump(world, {"alice": 100}))
    second = await add(world.carol, world, event, itemised(world, payer="carol"))
    third = await add(world.bob, world, event, lump(world, {"bob": 5}))
    assert (await remove(world.bob, world, event, third)).status_code == 204
    listed = await _list(world.bob, world, event)
    assert (listed["total"], listed["expense_count"]) == (500, 2)
    assert [e["id"] for e in listed["expenses"]] == [second["id"], first["id"]]
    assert [(e["line_count"], e["receipt_count"], e["can_edit"]) for e in listed["expenses"]] == [
        (2, 0, False),
        (0, 0, False),
    ]
    # A summary has no lines, no adjustment and no receipts.
    assert not {"lines", "adjustment", "receipts", "create_hash"} & set(listed["expenses"][0])
    summary = {k: v for k, v in second.items() if k not in ("lines", "adjustment", "receipts")}
    assert listed["expenses"][0] == summary | {"can_edit": False}
    both = await _list(world.bob, world, event, "?include_deleted=true")
    assert (both["total"], both["expense_count"]) == (500, 2)
    assert [e["id"] for e in both["expenses"]] == [third["id"], second["id"], first["id"]]
    assert both["expenses"][0]["deleted_at"] and both["expenses"][0]["can_edit"] is False
    assert both["expenses"][0]["payers"] == third["payers"]


# ---------------------------------------------------------------- idempotent create
async def test_an_exact_replay_answers_200_and_writes_nothing(
    db_env: DbEnv, world: World, event: dict
) -> None:
    body = itemised(
        world,
        [line("Bread", 90, quantity=None), line("Rice", 10, unit_price=None)],
        title="Market",
    ) | {"payers": paid(world, {"alice": 60, "bob": 40})}
    expense = await add(world.carol, world, event, body)
    before = await stored(db_env)
    replays = (
        body,
        body | {"payers": list(reversed(body["payers"]))},
        body | {"title": "  Market ", "adjustment": 0},
        body | {"lines": [line(" Bread", 90), line("Rice ", 10, quantity=None)]},
    )
    for replay in replays:
        r = await world.carol.post(base(world, event), replay)
        assert (r.status_code, r.json()) == (200, expense), r.text
    assert await stored(db_env) == before


@pytest.mark.parametrize(
    "change",
    [
        lambda w, b: b | {"title": "Other"},
        lambda w, b: b | {"category": "other"},
        lambda w, b: b | {"payers": paid(w, {"bob": 400})},
        lambda w, b: b | {"lines": list(reversed(b["lines"]))},
        lambda w, b: b | {"adjustment": 1, "payers": paid(w, {"alice": 401})},
        lambda w, b: lump(w, {"alice": 400}, id=b["id"], title=b["title"], category="groceries"),
        # A body that no create could have had cannot be a replay of one.
        lambda w, b: b | {"title": "   "},
        lambda w, b: b | {"payers": paid(w, {"alice": 399})},
    ],
    ids=["title", "category", "payer", "order", "adjustment", "kind", "bad", "sum"],
)
async def test_a_used_id_with_another_body_conflicts(
    db_env: DbEnv, world: World, event: dict, change
) -> None:
    body = itemised(world)
    await add(world.alice, world, event, body)
    before = await stored(db_env)
    r = await world.alice.post(base(world, event), change(world, body))
    assert error(r) == (409, "expense_id_conflict"), r.text
    assert await stored(db_env) == before


async def test_replay_after_changes(db_env: DbEnv, world: World, event: dict) -> None:
    body = lump(world, {"carol": 1000})
    expense = await add(world.carol, world, event, body)
    # Another creator with the very same body.
    r = await world.alice.post(base(world, event), body)
    assert error(r) == (409, "expense_id_conflict")
    # Edited since: the current state comes back.
    r = await put(world.alice, world, event, expense, changed(expense, title="New"))
    assert r.status_code == 200, r.text
    edited = r.json()
    r = await world.carol.post(base(world, event), body)
    assert (r.status_code, r.json()["title"], r.json()["version"]) == (200, "New", 2)
    # Also when the event is no longer scheduled.
    assert (await world.alice.post(world.url(event, "/finalize"))).status_code == 200
    r = await world.carol.post(base(world, event), body)
    assert (r.status_code, r.json()["can_edit"]) == (200, False)
    r = await world.carol.post(base(world, event), body | {"title": "x"})
    assert error(r) == (409, "expense_id_conflict")
    r = await world.carol.post(base(world, event), lump(world, {"carol": 1}))
    assert error(r) == (409, "not_editable")
    assert [e["id"] for e in (await _list(world.carol, world, event))["expenses"]] == [edited["id"]]


async def test_a_deleted_id_conflicts(world: World, event: dict) -> None:
    body = lump(world)
    expense = await add(world.alice, world, event, body)
    assert (await remove(world.alice, world, event, expense)).status_code == 204
    r = await world.alice.post(base(world, event), body)
    assert error(r) == (409, "expense_id_conflict")


# ---------------------------------------------------------------- update
async def test_lines_keep_their_identity(db_env: DbEnv, world: World, event: dict) -> None:
    lines = [line("a", 1), line("b", 2), line("c", 3)]
    expense = await add(world.alice, world, event, itemised(world, lines))
    a, b, c = expense["lines"]
    new_lines = [c, line("d", 4), a | {"name": "a2", "amount": 10, "quantity": 5}]
    r = await put(
        world.alice,
        world,
        event,
        expense,
        changed(expense, lines=new_lines, payers=paid(world, {"alice": 17})),
    )
    assert r.status_code == 200, r.text
    after = r.json()
    assert (after["version"], after["amount"], after["line_count"]) == (2, 17, 3)
    assert [e["id"] for e in after["lines"]][::2] == [c["id"], a["id"]]
    assert after["lines"][1]["id"] not in (a["id"], b["id"], c["id"])
    assert [e["name"] for e in after["lines"]] == ["c", "d", "a2"]
    assert after["created_at"] == expense["created_at"]
    assert after["updated_at"] > expense["updated_at"]
    # Swap two positions.
    swapped = [after["lines"][2], after["lines"][1], after["lines"][0]]
    r = await put(world.alice, world, event, after, changed(after, lines=swapped))
    assert r.status_code == 200, r.text
    assert r.json()["lines"] == swapped
    assert await violations(db_env) == []


async def test_a_hundred_lines_are_replaced_and_reordered(
    db_env: DbEnv, world: World, event: dict
) -> None:
    expense = await add(
        world.alice, world, event, itemised(world, [line(f"n{i}", 2) for i in range(100)])
    )
    kept = list(reversed(expense["lines"][:50]))
    r = await put(
        world.alice,
        world,
        event,
        expense,
        changed(expense, lines=kept + [line(f"m{i}", 2) for i in range(50)]),
    )
    assert r.status_code == 200, r.text
    assert [e["id"] for e in r.json()["lines"][:50]] == [e["id"] for e in kept]
    assert await violations(db_env) == []


async def test_the_kind_changes_both_ways(db_env: DbEnv, world: World, event: dict) -> None:
    expense = await add(world.alice, world, event, itemised(world, adjustment=5))
    to_lump = lump(world, {"bob": 70}, title="t")
    del to_lump["id"]
    r = await put(world.alice, world, event, expense, to_lump | {"version": 1})
    assert r.status_code == 200, r.text
    after = r.json()
    assert (after["kind"], after["amount"], after["adjustment"], after["lines"]) == (
        "lump",
        70,
        0,
        [],
    )
    # The ids of the removed lines are gone for good.
    back = itemised(world, [expense["lines"][0]], payer="bob")
    del back["id"]
    r = await put(world.alice, world, event, after, back | {"version": 2})
    assert error(r) == (400, "invalid_line")
    back["lines"] = [line("x", 100)]
    r = await put(world.alice, world, event, after, back | {"version": 2})
    assert r.status_code == 200, r.text
    assert await violations(db_env) == []


async def test_unknown_and_repeated_line_ids(db_env: DbEnv, world: World, event: dict) -> None:
    expense = await add(world.alice, world, event, itemised(world))
    other = await add(world.alice, world, event, itemised(world))
    before = await stored(db_env)
    first = expense["lines"][0]
    for lines in (
        [first, first],
        [first | {"id": UNKNOWN}, expense["lines"][1]],
        [other["lines"][0], expense["lines"][1]],
    ):
        r = await put(world.alice, world, event, expense, changed(expense, lines=lines))
        assert error(r) == (400, "invalid_line")
    r = await put(
        world.alice,
        world,
        event,
        expense,
        changed(expense, lines=[first | {"id": None}, expense["lines"][1]]),
    )
    assert r.status_code == 422, r.text
    assert await stored(db_env) == before


async def test_the_order_of_the_checks_of_a_write(world: World, event: dict) -> None:
    """404, then 403, then 409 not_editable, then 409 stale_version, then 400, then limits."""
    expense = await add(world.alice, world, event)
    bad = changed(expense, title="   ", version=9)
    r = await put(world.carol, world, event, {"id": UNKNOWN}, bad)
    assert error(r) == (404, "not_found")
    assert error(await put(world.carol, world, event, expense, bad)) == (403, "not_expense_editor")
    r = await remove(world.carol, world, event, expense, 9)
    assert error(r) == (403, "not_expense_editor")
    assert error(await put(world.alice, world, event, expense, bad)) == (409, "stale_version")
    r = await remove(world.alice, world, event, expense, 9)
    assert error(r) == (409, "stale_version")
    r = await put(world.alice, world, event, expense, bad | {"version": 1})
    assert error(r) == (400, "invalid_expense_title")
    assert (await world.alice.post(world.url(event, "/finalize"))).status_code == 200
    assert error(await put(world.carol, world, event, expense, bad)) == (403, "not_expense_editor")
    assert error(await put(world.alice, world, event, expense, bad)) == (409, "not_editable")
    r = await remove(world.alice, world, event, expense, 9)
    assert error(r) == (409, "not_editable")
    # Create: the status before the body.
    r = await world.alice.post(base(world, event), lump(world, title="   "))
    assert error(r) == (409, "not_editable")


@pytest.mark.parametrize("status", ["finalized", "cancelled"])
async def test_a_closed_event_is_read_only(db_env: DbEnv, world: World, status: str) -> None:
    event = await world.event(world.alice, ("alice",))
    expense = await add(world.alice, world, event)
    if status == "cancelled":
        assert (await remove(world.alice, world, event, expense)).status_code == 204
        assert (await world.alice.post(world.url(event, "/cancel"))).status_code == 200
    else:
        assert (await world.alice.post(world.url(event, "/finalize"))).status_code == 200
    before = await stored(db_env)
    r = await world.alice.post(base(world, event), lump(world))
    assert error(r) == (409, "not_editable")
    listed = await _list(world.alice, world, event, "?include_deleted=true")
    assert listed["can_add"] is False and listed["expenses"][0]["can_edit"] is False
    if status == "finalized":
        assert (await _get(world.alice, world, event, expense))["can_edit"] is False
        r = await put(world.alice, world, event, expense, changed(expense))
        assert error(r) == (409, "not_editable")
        assert error(await remove(world.alice, world, event, expense)) == (409, "not_editable")
    else:
        # A repeated delete answers, whatever the status and the version.
        assert (await remove(world.alice, world, event, expense, 77)).status_code == 204
    assert (await world.alice.get(url(world, event, expense, "/history"))).status_code == 200
    assert await stored(db_env) == before


# ---------------------------------------------------------------- delete
async def test_delete_is_soft_final_and_repeatable(
    db_env: DbEnv, world: World, event: dict
) -> None:
    expense = await add(world.carol, world, event)
    r = await world.carol.delete(url(world, event, expense))
    assert r.status_code == 422, r.text
    for value in ("0", "x", "1.5", str(2**31)):
        r = await world.carol.delete(url(world, event, expense, f"?version={value}"))
        assert r.status_code == 422, r.text
    r = await remove(world.carol, world, event, expense)
    assert (r.status_code, r.content) == (204, b"")
    before = await stored(db_env)
    for user, version in ((world.carol, 1), (world.carol, 2), (world.alice, 99)):
        assert (await remove(user, world, event, expense, version)).status_code == 204
    # Not for somebody who is no editor.
    assert error(await remove(world.bob, world, event, expense)) == (403, "not_expense_editor")
    assert error(await world.carol.get(url(world, event, expense))) == (404, "not_found")
    r = await put(world.carol, world, event, expense, changed(expense, version=2))
    assert error(r) == (404, "not_found")
    r = await world.bob.get(url(world, event, expense, "/history"))
    assert [e["action"] for e in r.json()] == ["deleted", "created"]
    assert await stored(db_env) == before


# ---------------------------------------------------------------- the named payer (amendment)
async def test_a_named_payer_edits_and_deletes(db_env: DbEnv, world: World, event: dict) -> None:
    # Bob is neither the creator, the organizer nor an admin.
    expense = await add(world.carol, world, event, lump(world, {"bob": 900, "carol": 100}))
    seen = await _get(world.bob, world, event, expense)
    assert seen["can_edit"] is True
    assert (await _list(world.bob, world, event))["expenses"][0]["can_edit"] is True
    r = await put(world.bob, world, event, expense, changed(expense, title="Mine"))
    assert r.status_code == 200, r.text
    assert (await remove(world.bob, world, event, r.json())).status_code == 204
    # The payer rows stay, so a retry of the delete still answers.
    assert (await remove(world.bob, world, event, r.json())).status_code == 204
    assert await violations(db_env) == []


async def test_a_payer_removes_itself_and_the_next_write_is_403(
    db_env: DbEnv, world: World, event: dict
) -> None:
    expense = await add(world.carol, world, event, lump(world, {"bob": 1000}))
    r = await put(
        world.bob,
        world,
        event,
        expense,
        changed(expense, payers=paid(world, {"carol": 1000})),
    )
    assert r.status_code == 200, r.text
    after = r.json()
    assert after["can_edit"] is False
    assert [p["person_id"] for p in after["payers"]] == [world.pid["carol"]]
    before = await stored(db_env)
    r = await put(world.bob, world, event, after, changed(after, title="Again"))
    assert error(r) == (403, "not_expense_editor")
    assert error(await remove(world.bob, world, event, after)) == (403, "not_expense_editor")
    assert await stored(db_env) == before
    # Naming himself again is not in Bob's power.
    r = await put(world.bob, world, event, after, changed(after, payers=paid(world, {"bob": 1000})))
    assert error(r) == (403, "not_expense_editor")
    # And now Bob may leave: nothing of a live expense names him.
    assert (await world.bob.leave(world.group)).status_code == 204


async def test_a_payer_removed_by_another_is_no_editor(world: World, event: dict) -> None:
    expense = await add(world.carol, world, event, lump(world, {"bob": 1000}))
    r = await put(
        world.carol,
        world,
        event,
        expense,
        changed(expense, payers=paid(world, {"carol": 1000})),
    )
    assert r.status_code == 200, r.text
    r2 = await put(world.bob, world, event, r.json(), changed(r.json()))
    assert error(r2) == (403, "not_expense_editor")
    assert (await _get(world.bob, world, event, expense))["can_edit"] is False


async def test_a_payer_of_one_expense_edits_no_other(world: World, event: dict) -> None:
    await add(world.carol, world, event, lump(world, {"bob": 1}))
    other = await add(world.carol, world, event, lump(world, {"carol": 1}))
    r = await put(world.bob, world, event, other, changed(other))
    assert error(r) == (403, "not_expense_editor")


@pytest.mark.parametrize("who", ["creator", "organizer", "admin"])
async def test_the_other_editors(world: World, who: str) -> None:
    # Bob organizes; Dan is an admin; Carol creates; Alice pays.
    event = await world.event(world.bob, ("alice", "bob", "carol", "dan"))
    expense = await add(world.carol, world, event, lump(world, {"alice": 10}))
    user = {"creator": world.carol, "organizer": world.bob, "admin": world.dan}[who]
    assert (await _get(user, world, event, expense))["can_edit"] is True
    r = await put(user, world, event, expense, changed(expense, title=who))
    assert r.status_code == 200, r.text
    assert (await remove(user, world, event, r.json())).status_code == 204


# ---------------------------------------------------------------- history
async def test_the_history_is_paged_newest_first(world: World, event: dict) -> None:
    expense = await add(world.carol, world, event)
    for n in range(2, 6):
        r = await put(world.carol, world, event, expense, changed(expense, title=f"v{n}"))
        assert r.status_code == 200, r.text
        expense = r.json()
    path = url(world, event, expense, "/history")
    versions, cursor, pages = [], None, 0
    while True:
        r = await world.bob.get(path + "?limit=2" + (f"&cursor={cursor}" if cursor else ""))
        assert r.status_code == 200, r.text
        versions += [e["version"] for e in r.json()]
        pages += 1
        cursor = r.headers.get("next-cursor")
        if cursor is None:
            break
    assert (versions, pages) == ([5, 4, 3, 2, 1], 3)
    r = await world.bob.get(path)
    newest = r.json()[0]
    assert newest["action"] == "updated" and newest["snapshot"]["title"] == "v5"
    assert (newest["actor_person_id"], newest["actor_display_name"]) == (
        world.pid["carol"],
        "Carol",
    )
    assert "next-cursor" not in r.headers
    for bad in ("0", "abc", "MA", "LTE", "9" * 40, "%00"):
        r = await world.bob.get(path + f"?cursor={bad}")
        assert error(r) == (400, "invalid_cursor"), bad
    for query in ("?limit=0", "?limit=51", "?cursor=", "?cursor=" + "a" * 257):
        assert (await world.bob.get(path + query)).status_code == 422, query
    # An unusable cursor says nothing about an expense that is not there.
    r = await world.bob.get(base(world, event, f"/{UNKNOWN}/history?cursor=abc"))
    assert error(r) == (404, "not_found")


async def test_a_member_who_left_has_no_name(world: World, event: dict) -> None:
    expense = await add(world.carol, world, event, lump(world, {"carol": 5}))
    assert (await remove(world.carol, world, event, expense)).status_code == 204
    assert (await world.carol.leave(world.group)).status_code == 204
    listed = await _list(world.alice, world, event, "?include_deleted=true")
    (entry,) = listed["expenses"]
    assert entry["created_by_display_name"] is None
    assert entry["payers"][0]["display_name"] is None
    r = await world.alice.get(url(world, event, expense, "/history"))
    assert [e["actor_display_name"] for e in r.json()] == [None, None]


# ---------------------------------------------------------------- limits
async def _fill(db_env: DbEnv, world: World, event: dict, total: int, deleted: int) -> None:
    await as_replica(
        db_env,
        (
            "INSERT INTO expenses (id, group_id, event_id, title, category, kind, amount, "
            "created_by_person_id, create_hash, version, change_action, change_txid, "
            "deleted_at) SELECT gen_random_uuid(), CAST(:g AS uuid), CAST(:e AS uuid), 'f', "
            "'other', 'lump', 1, CAST(:me AS uuid), sha256('f'), 1, 'created', '3'::xid8, "
            "CASE WHEN n <= :deleted THEN now() END FROM generate_series(1, :total) n",
            {
                "g": world.group["id"],
                "e": event["id"],
                "me": world.pid["alice"],
                "total": total,
                "deleted": deleted,
            },
        ),
    )


async def test_three_hundred_live_expenses(db_env: DbEnv, world: World, event: dict) -> None:
    await _fill(db_env, world, event, 299, 0)
    body = lump(world)
    expense = await add(world.alice, world, event, body)
    r = await world.alice.post(base(world, event), lump(world))
    assert error(r) == (409, "limit_reached")
    # The semantic rules are judged first; a replay is no new expense.
    r = await world.alice.post(base(world, event), lump(world, {"dan": 1}))
    assert error(r) == (400, "invalid_payer")
    assert (await world.alice.post(base(world, event), body)).status_code == 200
    assert (await remove(world.alice, world, event, expense)).status_code == 204
    await add(world.alice, world, event)


async def test_a_thousand_rows(db_env: DbEnv, world: World, event: dict) -> None:
    await _fill(db_env, world, event, 999, 900)
    expense = await add(world.alice, world, event)
    assert (await remove(world.alice, world, event, expense)).status_code == 204
    r = await world.alice.post(base(world, event), lump(world))
    assert error(r) == (409, "limit_reached")
    listed = await _list(world.alice, world, event, "?include_deleted=true")
    assert (listed["expense_count"], len(listed["expenses"])) == (99, 1000)


async def test_two_hundred_versions(db_env: DbEnv, world: World, event: dict) -> None:
    expense = await add(world.alice, world, event)
    await as_replica(db_env, ("UPDATE expenses SET version = 199", {}))
    r = await put(world.alice, world, event, expense, changed(expense, version=199))
    assert r.status_code == 200, r.text
    last = r.json()
    assert last["version"] == 200
    r = await put(world.alice, world, event, last, changed(last))
    assert error(r) == (409, "limit_reached")
    r = await put(world.alice, world, event, last, changed(last, title="   "))
    assert error(r) == (400, "invalid_expense_title")
    assert (await remove(world.alice, world, event, last)).status_code == 204
    assert await admin_query(db_env.admin_url, "SELECT version FROM expenses") == [(201,)]


# ---------------------------------------------------------------- rate limits
async def test_creates_and_updates_are_rate_limited(world: World, event: dict) -> None:
    redis = world.alice.api.redis
    body = lump(world)
    expense = await add(world.alice, world, event, body)
    key = f"od:rl:expense-create:usr:{world.alice.id}"
    assert await redis.get(key) == "1"
    await redis.set(key, 99, keepttl=True)
    assert (await world.alice.post(base(world, event), body)).status_code == 200  # a replay counts
    for attempt in (body, lump(world)):
        r = await world.alice.post(base(world, event), attempt)
        assert error(r) == (429, "rate_limited") and int(r.headers["retry-after"]) > 0
    key = f"od:rl:expense-update:usr:{world.alice.id}"
    await redis.set(key, 199, ex=3600)
    r = await put(world.alice, world, event, expense, changed(expense))
    assert r.status_code == 200, r.text
    r = await put(world.alice, world, event, r.json(), changed(r.json()))
    assert error(r) == (429, "rate_limited")
    # A delete is never refused by a rate limit.
    assert (await remove(world.alice, world, event, expense, 2)).status_code == 204
    # Another user has an own budget.
    await add(world.bob, world, event, lump(world, {"bob": 1}))


async def test_the_rate_limit_fails_closed(db_env: DbEnv, world: World, event: dict) -> None:
    expense = await add(world.alice, world, event)
    before = await stored(db_env)
    world.alice.api.server.connected = False
    try:
        r = await world.alice.post(base(world, event), lump(world))
        assert error(r) == (503, "unavailable")
        r = await put(world.alice, world, event, expense, changed(expense))
        assert error(r) == (503, "unavailable")
        assert await stored(db_env) == before
    finally:
        world.alice.api.server.connected = True


# ---------------------------------------------------------------- logs
async def test_no_amount_title_or_line_name_is_logged(
    world: World, event: dict, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG, logger="opendong")
    caplog.set_level(logging.INFO)
    body = itemised(world, [line("SECRETLINE", 7_654_321)], title="SECRETTITLE")
    expense = await add(world.alice, world, event, body)
    r = await put(world.alice, world, event, expense, changed(expense, title="SECRETTITLE2"))
    assert r.status_code == 200, r.text
    bad = changed(r.json(), payers=paid(world, {"alice": 1_234_567}))
    assert (await put(world.alice, world, event, r.json(), bad)).status_code == 400
    assert (await remove(world.alice, world, event, r.json())).status_code == 204
    logged = "\n".join(
        record.getMessage() for record in caplog.records if record.name.startswith("opendong")
    )
    assert "expense created" in logged and "expense deleted" in logged
    for secret in ("SECRET", "7654321", "1234567"):
        assert secret not in logged


# ---------------------------------------------------------------- effects on other routes
async def test_a_payer_keeps_the_attendance(db_env: DbEnv, world: World, event: dict) -> None:
    expense = await add(world.alice, world, event, lump(world, {"bob": 10}))
    before = await admin_query(
        db_env.admin_url, "SELECT t::text FROM event_attendees t ORDER BY id"
    )
    without_bob = {"attendees": world.attendees("alice", "carol")}
    r = await world.alice.call("PUT", world.url(event, "/attendees"), without_bob)
    assert error(r) == (409, "attendee_is_payer")
    assert (
        await admin_query(db_env.admin_url, "SELECT t::text FROM event_attendees t ORDER BY id")
        == before
    )
    # Dropping somebody else, and changing the payer's overrides, is fine.
    r = await world.alice.call(
        "PUT", world.url(event, "/attendees"), {"attendees": world.attendees("alice", "bob")}
    )
    assert r.status_code == 200, r.text
    r = await world.alice.patch(
        world.url(event, f"/attendees/{world.pid['bob']}"), {"weight_permille": 500}
    )
    assert r.status_code == 200, r.text
    assert (await remove(world.alice, world, event, expense)).status_code == 204
    r = await world.alice.call(
        "PUT", world.url(event, "/attendees"), {"attendees": world.attendees("alice")}
    )
    assert r.status_code == 200, r.text


async def test_an_event_with_expenses_is_not_cancelled(world: World, event: dict) -> None:
    async def can_cancel() -> bool:
        r = await world.alice.get(world.url(event))
        return r.json()["capabilities"]["can_cancel"]

    assert await can_cancel() is True
    first = await add(world.alice, world, event)
    second = await add(world.alice, world, event)
    assert await can_cancel() is False
    r = await world.alice.post(world.url(event, "/cancel"))
    assert error(r) == (409, "event_has_expenses")
    # The other capabilities do not change; somebody who does not manage has none anyway.
    capabilities = (await world.alice.get(world.url(event))).json()["capabilities"]
    assert capabilities["can_edit"] and capabilities["can_finalize"]
    assert error(await world.carol.post(world.url(event, "/cancel"))) == (403, "not_admin")
    assert (await remove(world.alice, world, event, first)).status_code == 204
    assert await can_cancel() is False
    assert (await remove(world.alice, world, event, second)).status_code == 204
    assert await can_cancel() is True
    r = await world.alice.post(world.url(event, "/cancel"))
    assert r.status_code == 200, r.text


@pytest.mark.parametrize("how", ["leave", "removal", "removal_unseen", "account"])
async def test_a_payer_cannot_go(db_env: DbEnv, world: World, how: str) -> None:
    # Dan is an admin; in "removal_unseen" he cannot see the event.
    who = ("alice", "bob") if how == "removal_unseen" else ("alice", "bob", "dan")
    event = await world.event(world.alice, who)
    expense = await add(world.alice, world, event, lump(world, {"bob": 10}))
    # More that the same request would change first: all of it rolls back.
    await world.bob.dependent(world.group, "Second", 250)
    other = await world.bob.create_group("Own")

    async def go():
        if how == "leave":
            return await world.bob.leave(world.group)
        if how == "account":
            return await world.bob.delete_account()
        return await world.dan.remove(world.group, world.pid["bob"])

    tables = ("users", "sessions", "groups", "group_people", "group_invites", "event_attendees")

    async def everything() -> list:
        return [
            await admin_query(db_env.admin_url, f"SELECT t::text FROM {t} t ORDER BY 1")  # noqa: S608
            for t in tables
        ]

    if how == "removal_unseen":
        assert (await world.dan.get(world.url(event))).status_code == 404
    before = await everything()
    r = await go()
    assert error(r) == (409, "member_is_payer"), r.text
    assert await everything() == before
    assert (await world.bob.get(f"/v1/groups/{other['id']}")).status_code == 200
    assert (await remove(world.alice, world, event, expense)).status_code == 204
    r = await go()
    assert r.status_code == 204, r.text


async def test_a_payer_of_a_finalized_event_may_go(world: World, event: dict) -> None:
    await add(world.alice, world, event, lump(world, {"bob": 10}))
    assert (await world.alice.post(world.url(event, "/finalize"))).status_code == 200
    # The payer rule no longer holds Bob; only the open balance asks for the confirmation.
    assert error(await world.bob.delete_account()) == (409, "balance_not_zero")
    assert (await world.bob.delete_account(confirm_balance=True)).status_code == 204


# ---------------------------------------------------------------- export
async def test_the_export_holds_the_callers_own_data(world: World, event: dict) -> None:
    mine = await add(
        world.bob,
        world,
        event,
        itemised(
            world, [line("Tea", 60, quantity=2, unit_price=30), line("Cake", 40)], payer="carol"
        )
        | {"payers": paid(world, {"bob": 25, "carol": 75})},
    )
    theirs = await add(world.carol, world, event, lump(world, {"bob": 7, "carol": 3}, title="Taxi"))
    r = await put(world.alice, world, event, theirs, changed(theirs, title="Cab"))
    assert r.status_code == 200, r.text
    assert (await remove(world.bob, world, event, mine)).status_code == 204
    assert (await remove(world.bob, world, event, r.json())).status_code == 204
    # Bob leaves: his data stays his.
    assert (await world.bob.leave(world.group)).status_code == 204
    r = await world.bob.get("/v1/me/export")
    assert r.status_code == 200, r.text
    document = r.json()
    ids = {"group_id": world.group["id"], "event_id": event["id"]}
    paid_rows = document["expenses_paid"]
    assert [
        {k: v for k, v in row.items() if k not in ("created_at", "deleted_at")} for row in paid_rows
    ] == [
        ids
        | {"expense_id": mine["id"], "title": "Market", "category": "groceries", "my_amount": 25},
        ids | {"expense_id": theirs["id"], "title": "Cab", "category": "food", "my_amount": 7},
    ]
    assert all(row["created_at"] and row["deleted_at"] for row in paid_rows)
    entries = document["expense_entries"]
    assert [(e["expense_id"], e["version"], e["action"]) for e in entries] == [
        (mine["id"], 1, "created"),
        (mine["id"], 2, "deleted"),
        (theirs["id"], 3, "deleted"),
    ]
    assert entries[0]["content"] == {
        "title": "Market",
        "category": "groceries",
        "kind": "itemised",
        "amount": 100,
        "adjustment": 0,
        "lines": [
            {"name": "Tea", "amount": 60, "quantity": 2, "unit_price": 30},
            {"name": "Cake", "amount": 40, "quantity": None, "unit_price": None},
        ],
        "my_paid_amount": 25,
    }
    assert [e["content"] for e in entries[1:]] == [None, None]
    # Nothing of anybody else.
    for name in ("alice", "carol", "child"):
        assert world.pid[name] not in r.text
    assert "75" not in str(entries[0]["content"])
    # Carol wrote one: no amount of hers in what Bob paid, and the other way round.
    carols = (await world.carol.get("/v1/me/export")).json()
    assert [e["content"]["my_paid_amount"] for e in carols["expense_entries"]] == [3]
    assert [row["my_amount"] for row in carols["expenses_paid"]] == [75, 3]
    assert world.pid["bob"] not in str(carols["expense_entries"] + carols["expenses_paid"])


async def test_an_editor_who_paid_nothing_has_no_paid_amount(world: World, event: dict) -> None:
    await add(world.alice, world, event, lump(world, {"bob": 10}))
    document = (await world.alice.get("/v1/me/export")).json()
    assert document["expenses_paid"] == []
    assert document["expense_entries"][0]["content"]["my_paid_amount"] is None


async def test_ids_that_are_no_uuid_are_422(world: World, event: dict) -> None:
    for path in (base(world, event, "/x"), base(world, event, "/x/history")):
        assert (await world.alice.get(path)).status_code == 422
    r = await world.alice.get(base(world, {"id": str(uuid.uuid4())}))
    assert error(r) == (404, "not_found")
