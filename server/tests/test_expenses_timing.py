"""The cost of the deferred ``expense_commit`` check in its worst case: 20 payers, 100 lines
and 5 receipts.

It fires once per changed row and judges the whole expense each time, so its cost grows with
(rows changed) x (rows of the expense), both bounded. Run with ``-s`` to see the numbers. The
bounds are far above what was measured: they catch a change of the order of magnitude and do
not depend on the load of the machine.
"""

import time

import pytest
from sqlalchemy import text

from tests.events_helpers import FixedClock, make_world
from tests.expenses_helpers import (
    TOUCH,
    Sm,
    as_replica,
    attach,
    base,
    changed,
    drop_receipt,
    itemised,
    keys,
    line,
    put,
    remove,
    run,
    tenant,
    url,
    violations,
)
from tests.groups_helpers import Users

PAYERS = 20
RECEIPTS = 5
BOUND_SECONDS = 10.0


@pytest.mark.parametrize("rows_before", [0, 999])
async def test_the_cost_of_the_commit_check(
    db_env, make_api, app_sessionmaker: Sm, rows_before: int
) -> None:
    users = Users(await make_api(clock=FixedClock()))
    world = await make_world(users)
    ids = [world.pid[n] for n in ("alice", "bob", "carol", "dan")]
    while len(ids) < PAYERS:
        user = await users.new()
        ids.append((await user.join(world.alice, world.group))["my_person_id"])
    r = await world.alice.post(
        world.base,
        {"name": "n", "start_date": "2026-03-10", "attendees": [{"person_id": i} for i in ids]},
    )
    assert r.status_code == 201, r.text
    event = (await world.alice.post(world.url(r.json(), "/publish"))).json()
    if rows_before:
        # The check counts the rows of the event: as many as can be, 99 of them live.
        await as_replica(
            db_env,
            (
                "INSERT INTO expenses (id, group_id, event_id, title, category, kind, amount, "
                "created_by_person_id, create_hash, version, change_action, change_txid, "
                "deleted_at) SELECT gen_random_uuid(), CAST(:g AS uuid), CAST(:e AS uuid), "
                "'f', 'other', 'lump', 1, CAST(:me AS uuid), sha256('f'), 1, 'created', "
                "'3'::xid8, CASE WHEN n > 99 THEN now() END FROM generate_series(1, :n) n",
                {"g": world.group["id"], "e": event["id"], "me": ids[0], "n": rows_before},
            ),
        )

    for lines in (25, 50, 100):
        body = itemised(world, [line(f"line {n}" + "x" * 50, 20) for n in range(lines)])
        body["payers"] = [{"person_id": i, "amount": lines} for i in ids]
        if rows_before and lines != 100:
            continue

        started = time.perf_counter()
        r = await world.alice.post(base(world, event), body)
        api_create = time.perf_counter() - started
        assert r.status_code == 201, r.text
        expense = r.json()

        # As many receipts as can be, each on a line; every later check reads them.
        for line_of_receipt in [entry["id"] for entry in expense["lines"][:RECEIPTS]]:
            started = time.perf_counter()
            expense = await attach(world.alice, world, event, expense, line_id=line_of_receipt)
            api_upload = time.perf_counter() - started  # the fifth one is reported
        assert len(expense["receipts"]) == RECEIPTS

        # Every line and every payer changes.
        new_lines = [e | {"name": "other", "amount": 40} for e in expense["lines"]]
        payers = [{"person_id": i, "amount": 2 * lines} for i in ids]
        started = time.perf_counter()
        r = await put(
            world.alice,
            world,
            event,
            expense,
            changed(expense, lines=new_lines, payers=payers),
        )
        api_update = time.perf_counter() - started
        assert r.status_code == 200, r.text

        # The heaviest write there is: every line is removed and a new one added, every
        # payer changes and every receipt loses its line: 1 + 2 x lines + 2 x 20 + 5 checks.
        replaced = [line(f"new {n}", 20) for n in range(lines)]
        started = time.perf_counter()
        r = await put(
            world.alice,
            world,
            event,
            r.json(),
            changed(r.json(), lines=replaced, payers=body["payers"]),
        )
        api_replace = time.perf_counter() - started
        assert r.status_code == 200, r.text
        assert [x["line_id"] for x in r.json()["receipts"]] == [None] * RECEIPTS
        # Back to the amounts the raw writes below expect.
        r = await put(
            world.alice,
            world,
            event,
            r.json(),
            changed(
                r.json(),
                lines=[e | {"amount": 40} for e in r.json()["lines"]],
                payers=payers,
            ),
        )
        assert r.status_code == 200, r.text

        # The deferred triggers alone: made immediate after the same writes in raw SQL.
        async with tenant(world, app_sessionmaker, "alice") as s:
            k = keys(world, event, expense)
            await run(s, TOUCH, k)
            await run(s, "DELETE FROM expense_payers WHERE expense_id = :x", k)
            await run(
                s,
                "INSERT INTO expense_payers (group_id, event_id, expense_id, person_id, amount) "
                "SELECT CAST(:g AS uuid), CAST(:e AS uuid), CAST(:x AS uuid), p, :amount "
                "FROM unnest(CAST(:people AS uuid[])) p",
                k | {"people": ids, "amount": 2 * lines},
            )
            await run(s, "UPDATE expense_lines SET name = 'third' WHERE expense_id = :x", k)
            # One per changed row: the expense, 20 payers out, 20 in, every line.
            fired = 1 + 2 * PAYERS + lines
            started = time.perf_counter()
            await s.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
            deferred = time.perf_counter() - started

        # With the five receipts still there: removing one, and deleting the expense with
        # the other four (9 queued checks plus those of the delete).
        current = (await world.alice.get(url(world, event, expense))).json()
        started = time.perf_counter()
        r = await drop_receipt(world.alice, world, event, current, current["receipts"][0]["id"])
        api_removal = time.perf_counter() - started
        assert r.status_code == 200, r.text
        current = await attach(world.alice, world, event, r.json())
        started = time.perf_counter()
        r = await remove(world.alice, world, event, current)
        api_delete = time.perf_counter() - started
        assert r.status_code == 204, r.text

        print(
            f"\nexpense_commit: {lines} lines, {PAYERS} payers, {RECEIPTS} receipts, "
            f"{rows_before} other rows: "
            f"API create {api_create * 1000:.0f} ms, API update {api_update * 1000:.0f} ms, "
            f"API replace all lines {api_replace * 1000:.0f} ms, "
            f"{fired} queued checks {deferred * 1000:.0f} ms "
            f"({deferred * 1000 / fired:.2f} ms each), "
            f"API fifth receipt {api_upload * 1000:.0f} ms, "
            f"API receipt removal {api_removal * 1000:.0f} ms, "
            f"API delete with 5 receipts {api_delete * 1000:.0f} ms"
        )
        times = (api_create, api_update, api_replace, deferred)
        assert max(*times, api_upload, api_removal, api_delete) < BOUND_SECONDS
        if not rows_before:  # the filler rows have no payers
            assert await violations(db_env) == []
