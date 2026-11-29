"""0008_expenses below the service (ADR-0006, test items 9 to 13), as the non-owner app role."""

import asyncio
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.db import user_session
from app.errors import CHECK_VIOLATIONS
from tests.conftest import DbEnv, admin_query
from tests.events_helpers import FixedClock, World, make_world
from tests.expenses_helpers import (
    INSERT_LINE,
    INSERT_PAYER,
    SOFT_DELETE,
    TABLES,
    TOUCH,
    Sm,
    add,
    as_replica,
    changed,
    constraint,
    itemised,
    keys,
    lump,
    outcome,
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
from tests.groups_helpers import Users


@pytest.fixture
async def world(make_api) -> World:
    return await make_world(Users(await make_api(clock=FixedClock())))


@pytest.fixture
async def event(world: World) -> dict:
    """Alice organizes (and is an admin); Bob and Carol attend, the child too."""
    return await world.event(world.alice, ("alice", "bob", "carol", "child"))


async def _count(s, table: str) -> int:
    return (await s.execute(text(f"SELECT count(*) FROM {table}"))).scalar_one()  # noqa: S608


async def _revisions(db_env: DbEnv, expense: dict) -> list[tuple]:
    return await admin_query(
        db_env.admin_url,
        "SELECT version, action, actor_person_id::text, snapshot FROM expense_revisions "
        "WHERE expense_id = :x ORDER BY version",
        x=expense["id"],
    )


def test_the_handler_knows_the_names_of_0008() -> None:
    assert {
        name: answer
        for name, answer in CHECK_VIOLATIONS.items()
        if name.startswith(("opendong_expense", "opendong_attendee", "opendong_member"))
        or name == "opendong_event_has_expenses"
    } == {
        "opendong_expense_not_editable": (409, "not_editable"),
        "opendong_expense_payer": (400, "invalid_payer"),
        "opendong_expense_sum": (400, "payer_sum_mismatch"),
        "opendong_expense_limit": (409, "limit_reached"),
        "opendong_expense_revisions": (409, "limit_reached"),
        "opendong_attendee_is_payer": (409, "attendee_is_payer"),
        "opendong_member_is_payer": (409, "member_is_payer"),
        # 0013, which shares the prefix.
        "opendong_member_open_state": (409, "open_balance"),
        "opendong_event_has_expenses": (409, "event_has_expenses"),
    }


# ---------------------------------------------------------------- 9. isolation of rows
async def test_viewers_read_every_table(world: World, event: dict, app_sessionmaker: Sm) -> None:
    await add(world.alice, world, event, itemised(world))
    for name in ("alice", "bob", "carol"):
        async with tenant(world, app_sessionmaker, name) as s:
            assert [await _count(s, t) for t in TABLES] == [1, 1, 2, 1], name


@pytest.mark.parametrize(
    ("name", "other_group"),
    [("dan", False), ("eve", False), ("eve", True), ("alice", True)],
)
async def test_nothing_is_read_or_written_from_outside(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, name: str, other_group: bool
) -> None:
    # Dan is an admin who does not attend.
    event = await world.event(world.alice, ("alice", "bob", "carol"))
    expense = await add(world.alice, world, event, itemised(world))
    before = await stored(db_env)
    group = world.other if other_group else world.group
    k = keys(world, event, expense)
    async with tenant(world, app_sessionmaker, name, group) as s:
        assert [await _count(s, t) for t in TABLES] == [0, 0, 0, 0]
        for statement in (
            TOUCH,
            SOFT_DELETE,
            "DELETE FROM expense_payers WHERE expense_id = :x",
            "DELETE FROM expense_lines WHERE expense_id = :x",
            "UPDATE expense_lines SET amount = 1 WHERE expense_id = :x",
        ):
            assert await run(s, statement, k) == 0, statement
    for statement, extra in (
        (INSERT_PAYER, {"p": world.pid["carol"], "amount": 1}),
        (INSERT_LINE, {"position": 3, "amount": 1}),
    ):
        with pytest.raises(DBAPIError):
            async with tenant(world, app_sessionmaker, name, group) as s:
                await run(s, statement, k | extra)
    with pytest.raises(DBAPIError):
        async with tenant(world, app_sessionmaker, name, group) as s:
            await raw_create(s, world, event, creator="alice")
    assert await stored(db_env) == before


@pytest.mark.parametrize("settings", [{}, {"app.group_id": ""}, {"app.user_id": ""}])
async def test_empty_settings_match_nothing(
    db_env: DbEnv, world: World, event: dict, app_sessionmaker: Sm, settings: dict
) -> None:
    expense = await add(world.alice, world, event)
    before = await stored(db_env)
    values = {"app.user_id": world.alice.id, "app.group_id": world.group["id"]} | settings
    if not settings:
        values = {}
    k = keys(world, event, expense)
    engine_user = uuid.UUID(world.alice.id)
    async with user_session(engine_user, sessionmaker=app_sessionmaker) as s:
        for key in ("app.user_id", "app.group_id"):
            await s.execute(
                text("SELECT set_config(:k, :v, true)"), {"k": key, "v": values.get(key, "")}
            )
        assert [await _count(s, t) for t in TABLES] == [0, 0, 0, 0]
        assert await run(s, TOUCH, k) == 0
        assert await run(s, "DELETE FROM expense_payers WHERE expense_id = :x", k) == 0
        extras = await s.execute(text("SELECT * FROM app_expense_list_extras(:e)"), {"e": k["e"]})
        assert extras.all() == []
    with pytest.raises(DBAPIError):
        async with user_session(engine_user, sessionmaker=app_sessionmaker) as s:
            await raw_create(s, world, event)
    assert await stored(db_env) == before


async def test_an_expense_is_not_created_in_another_name(
    db_env: DbEnv, world: World, event: dict, app_sessionmaker: Sm
) -> None:
    with pytest.raises(DBAPIError, match="row-level security"):
        async with tenant(world, app_sessionmaker, "carol") as s:
            await raw_create(s, world, event, creator="alice")
    async with tenant(world, app_sessionmaker, "carol") as s:
        await raw_create(s, world, event, creator="carol")
    assert await admin_query(db_env.admin_url, "SELECT count(*) FROM expenses") == [(1,)]


# ---------------------------------------------------------------- 10. definer readers
async def test_the_list_extras_show_only_a_visible_event(
    world: World, app_sessionmaker: Sm
) -> None:
    event = await world.event(world.alice, ("alice", "carol"))
    expense = await add(world.alice, world, event, itemised(world))
    query = text(
        "SELECT expense_id::text, payers, line_count, receipt_count "
        "FROM app_expense_list_extras(:e)"
    )
    expected = [
        (expense["id"], [{"person_id": world.pid["alice"], "amount": 400}], 2, 0),
    ]
    for name, group, rows in (
        ("alice", world.group, expected),
        ("carol", world.group, expected),
        ("bob", world.group, []),
        ("dan", world.group, []),
        ("eve", world.group, []),
        ("eve", world.other, []),
        ("alice", world.other, []),
    ):
        async with tenant(world, app_sessionmaker, name, group) as s:
            found = await s.execute(query, {"e": event["id"]})
            assert [tuple(r) for r in found.all()] == rows, (name, group["id"])


async def test_the_export_functions_return_the_callers_rows_only(
    world: World, event: dict, app_sessionmaker: Sm
) -> None:
    shared = await add(world.alice, world, event, lump(world, {"alice": 700, "bob": 300}))
    await add(world.carol, world, event, lump(world, {"carol": 50}))
    for name, mine in (("alice", 700), ("bob", 300)):
        async with user_session(
            uuid.UUID(getattr(world, name).id), sessionmaker=app_sessionmaker
        ) as s:
            paid = (await s.execute(text("SELECT * FROM my_expense_paid_export()"))).mappings()
            assert [(str(r["expense_id"]), r["my_amount"]) for r in paid] == [(shared["id"], mine)]
    async with user_session(uuid.UUID(world.bob.id), sessionmaker=app_sessionmaker) as s:
        entries = await s.execute(text("SELECT * FROM my_expense_entry_export()"))
        assert entries.all() == []  # Bob wrote nothing
    async with user_session(uuid.UUID(world.alice.id), sessionmaker=app_sessionmaker) as s:
        entries = (await s.execute(text("SELECT * FROM my_expense_entry_export()"))).mappings()
        (entry,) = entries.all()
    assert entry["content"]["my_paid_amount"] == 700
    assert world.pid["bob"] not in str(dict(entry))
    # Without a user: nothing.
    async with app_sessionmaker() as s, s.begin():
        for function in ("my_expense_paid_export", "my_expense_entry_export"):
            rows = await s.execute(text(f"SELECT * FROM {function}()"))  # noqa: S608
            assert rows.all() == []


# ---------------------------------------------------------------- 11. grants
_GRANTS = {
    "expenses": {
        "SELECT": True,
        "INSERT": True,
        "DELETE": False,
        "update": {
            "title",
            "category",
            "kind",
            "amount",
            "adjustment",
            "version",
            "change_action",
            "deleted_at",
        },
    },
    "expense_payers": {"SELECT": True, "INSERT": True, "DELETE": True, "update": set()},
    "expense_lines": {
        "SELECT": True,
        "INSERT": True,
        "DELETE": True,
        "update": {"position", "name", "amount", "quantity", "unit_price"},
    },
    "expense_revisions": {"SELECT": True, "INSERT": False, "DELETE": False, "update": set()},
}


async def test_the_grants_are_those_of_the_adr(db_env: DbEnv) -> None:
    for table, expected in _GRANTS.items():
        ((select, insert, delete, update, truncate, forced, enabled),) = await admin_query(
            db_env.admin_url,
            "SELECT has_table_privilege('opendong_app', c.oid, 'SELECT'), "
            "has_table_privilege('opendong_app', c.oid, 'INSERT'), "
            "has_table_privilege('opendong_app', c.oid, 'DELETE'), "
            "has_table_privilege('opendong_app', c.oid, 'UPDATE'), "
            "has_table_privilege('opendong_app', c.oid, 'TRUNCATE'), "
            "c.relforcerowsecurity, c.relrowsecurity "
            "FROM pg_class c WHERE c.oid = to_regclass(:t)",
            t=f"public.{table}",
        )
        assert (select, insert, delete) == (
            expected["SELECT"],
            expected["INSERT"],
            expected["DELETE"],
        ), table
        assert (update, truncate, forced, enabled) == (False, False, True, True), table
        columns = await admin_query(
            db_env.admin_url,
            "SELECT column_name FROM information_schema.columns WHERE table_name = :t "
            "AND has_column_privilege('opendong_app', CAST('public.' || :t AS regclass), "
            "column_name, 'UPDATE')",
            t=table,
        )
        assert {c for (c,) in columns} == expected["update"], table
        owner = await admin_query(
            db_env.admin_url,
            "SELECT qual, with_check FROM pg_policies WHERE tablename = :t "
            "AND roles = '{opendong_owner}'",
            t=table,
        )
        assert owner == [("true", "true")], table


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE expense_revisions SET snapshot = '{}'",
        "UPDATE expense_revisions SET at = now()",
        "DELETE FROM expense_revisions",
        "INSERT INTO expense_revisions SELECT * FROM expense_revisions",
        "DELETE FROM expenses",
        "UPDATE expenses SET id = gen_random_uuid()",
        "UPDATE expenses SET group_id = group_id",
        "UPDATE expenses SET event_id = event_id",
        "UPDATE expenses SET created_by_person_id = created_by_person_id",
        "UPDATE expenses SET create_hash = create_hash",
        "UPDATE expenses SET change_txid = pg_current_xact_id()",
        "UPDATE expenses SET created_at = now()",
        "UPDATE expenses SET updated_at = now()",
        "UPDATE expense_payers SET amount = 1",
        "UPDATE expense_payers SET person_id = person_id",
        "UPDATE expense_lines SET id = id",
        "UPDATE expense_lines SET expense_id = expense_id",
        "TRUNCATE expense_revisions",
    ],
)
async def test_the_app_has_no_such_privilege(
    db_env: DbEnv, world: World, event: dict, app_sessionmaker: Sm, statement: str
) -> None:
    await add(world.alice, world, event, itemised(world))
    before = await stored(db_env)
    with pytest.raises(DBAPIError, match="permission denied"):
        async with tenant(world, app_sessionmaker, "alice") as s:
            await s.execute(text(statement))
    assert await stored(db_env) == before


@pytest.mark.parametrize(
    "function",
    [
        "expenses_guard",
        "expense_children_guard",
        "expense_commit",
        "event_attendees_keep_payers",
        "group_people_keep_payers",
        "users_keep_payers",
        "events_keep_expenses",
    ],
)
async def test_the_app_cannot_attach_a_trigger_function(
    app_sessionmaker: Sm, function: str
) -> None:
    with pytest.raises(DBAPIError, match=f"permission denied for function public.{function}"):
        async with app_sessionmaker() as s, s.begin():
            await s.execute(text("CREATE TEMP TABLE bait (group_id uuid) ON COMMIT DROP"))
            await s.execute(
                text(
                    "CREATE TRIGGER bait AFTER INSERT ON bait "  # noqa: S608
                    f"FOR EACH ROW EXECUTE FUNCTION public.{function}()"
                )
            )


# ---------------------------------------------------------------- 12. the money rules
BAD = {
    "payers_short": ({"payers": {"alice": 999}}, "opendong_expense_sum"),
    "payers_long": ({"payers": {"alice": 1000, "bob": 1}}, "opendong_expense_sum"),
    "no_payer": ({"payers": {}}, "opendong_expense_sum"),
    "lines_on_a_lump": ({"lines": (1000,)}, "opendong_expense_sum"),
    "itemised_without_lines": ({"kind": "itemised"}, "opendong_expense_sum"),
    "wrong_line_sum": ({"kind": "itemised", "lines": (500, 499)}, "opendong_expense_sum"),
    "wrong_adjustment": (
        {"kind": "itemised", "lines": (1000,), "adjustment": 1},
        "opendong_expense_sum",
    ),
    "non_attending_payer": ({"payers": {"dan": 1000}}, "opendong_expense_payer"),
    "dependent_payer": ({"payers": {"child": 1000}}, "opendong_expense_payer"),
}


@pytest.mark.parametrize("case", BAD)
async def test_a_wrong_expense_fails_at_commit(
    db_env: DbEnv, world: World, event: dict, app_sessionmaker: Sm, case: str
) -> None:
    arguments, name = BAD[case]
    reached_commit = False
    with pytest.raises(DBAPIError) as excinfo:
        async with tenant(world, app_sessionmaker, "alice") as s:
            await raw_create(s, world, event, **arguments)
            reached_commit = True
    assert reached_commit and constraint(excinfo) == name
    assert await stored(db_env) == [[], [], [], [], []]


@pytest.mark.parametrize("case", BAD)
async def test_a_wrong_expense_fails_when_made_immediate(
    db_env: DbEnv, world: World, event: dict, app_sessionmaker: Sm, case: str
) -> None:
    arguments, name = BAD[case]
    with pytest.raises(DBAPIError) as excinfo:
        async with tenant(world, app_sessionmaker, "alice") as s:
            await raw_create(s, world, event, **arguments)
            await s.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
    assert constraint(excinfo) == name
    assert await stored(db_env) == [[], [], [], [], []]


async def test_immediate_from_the_start_is_only_stricter(
    db_env: DbEnv, world: World, event: dict, app_sessionmaker: Sm
) -> None:
    with pytest.raises(DBAPIError) as excinfo:
        async with tenant(world, app_sessionmaker, "alice") as s:
            await s.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
            await raw_create(s, world, event)  # already the parent has no payer
    assert constraint(excinfo) == "opendong_expense_sum"


@pytest.mark.parametrize(
    ("statement", "extra"),
    [
        ("DELETE FROM expense_payers WHERE expense_id = :x AND person_id = :p", {}),
        ("DELETE FROM expense_lines WHERE expense_id = :x AND position = 2", {}),
        ("UPDATE expense_lines SET amount = amount + 1 WHERE expense_id = :x", {}),
        (INSERT_PAYER, {"amount": 5, "p_name": "carol"}),
        (INSERT_LINE, {"position": 3, "amount": 5}),
    ],
)
async def test_a_child_changed_after_the_check_is_checked_again(
    db_env: DbEnv, world: World, event: dict, app_sessionmaker: Sm, statement: str, extra: dict
) -> None:
    extra = dict(extra)
    person = world.pid[extra.pop("p_name", "alice")]
    with pytest.raises(DBAPIError) as excinfo:
        async with tenant(world, app_sessionmaker, "alice") as s:
            expense = await raw_create(s, world, event, kind="itemised", lines=(600, 400))
            await s.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))  # passes
            await run(s, statement, keys(world, event, expense) | {"p": person} | extra)
    assert constraint(excinfo) == "opendong_expense_sum"
    assert await stored(db_env) == [[], [], [], [], []]


@pytest.mark.parametrize("gone", ["attendance", "membership"])
async def test_a_payer_row_taken_away_for_a_moment_is_judged_again(
    db_env: DbEnv, world: World, event: dict, app_sessionmaker: Sm, gone: str
) -> None:
    """While the payer row is gone no guard protects the person. The same rows come back,
    so the expense looks as it did when it was checked: it must be checked again."""
    with pytest.raises(DBAPIError) as excinfo:
        async with tenant(world, app_sessionmaker, "alice") as s:
            expense = await raw_create(s, world, event, payers={"bob": 1000})
            k = keys(world, event, expense) | {"p": world.pid["bob"]}
            await s.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
            await s.execute(text("SET CONSTRAINTS ALL DEFERRED"))
            await run(s, "DELETE FROM expense_payers WHERE expense_id = :x", k)
            statement = (
                "DELETE FROM event_attendees WHERE event_id = :e AND person_id = :p"
                if gone == "attendance"
                else "UPDATE group_people SET left_at = now() WHERE group_id = :g AND id = :p"
            )
            assert await run(s, statement, k) == 1
            await run(s, INSERT_PAYER, k | {"amount": 1000})
    assert constraint(excinfo) == "opendong_expense_payer"
    assert await stored(db_env) == [[], [], [], [], []]


@pytest.mark.parametrize(
    ("statement", "extra"),
    [
        (INSERT_PAYER, {"amount": 5}),
        (INSERT_LINE, {"position": 3, "amount": 5}),
        ("DELETE FROM expense_payers WHERE expense_id = :x", {}),
        ("DELETE FROM expense_lines WHERE expense_id = :x", {}),
        ("UPDATE expense_lines SET name = 'y' WHERE expense_id = :x", {}),
    ],
)
async def test_a_child_changes_only_with_its_expense(
    db_env: DbEnv, world: World, event: dict, app_sessionmaker: Sm, statement: str, extra: dict
) -> None:
    expense = await add(world.alice, world, event, itemised(world))
    before = await stored(db_env)
    # Even the creator, who may write the expense.
    with pytest.raises(DBAPIError, match="only together with its expense"):
        async with tenant(world, app_sessionmaker, "alice") as s:
            await run(s, statement, keys(world, event, expense) | {"p": world.pid["bob"]} | extra)
    assert await stored(db_env) == before


async def test_a_deleting_write_changes_no_child(
    db_env: DbEnv, world: World, event: dict, app_sessionmaker: Sm
) -> None:
    expense = await add(world.alice, world, event)
    before = await stored(db_env)
    with pytest.raises(DBAPIError, match="touches no such row"):
        async with tenant(world, app_sessionmaker, "alice") as s:
            k = keys(world, event, expense)
            assert await run(s, SOFT_DELETE, k) == 1
            await run(s, "DELETE FROM expense_payers WHERE expense_id = :x", k)
    assert await stored(db_env) == before


@pytest.mark.parametrize(
    ("assignment", "message"),
    [
        ("version = version + 2, change_action = 'updated'", "next version"),
        ("version = version, change_action = 'updated'", "next version"),
        ("title = 'x'", "next version"),
        ("version = version + 1, change_action = 'created'", "does not fit"),
        ("version = version + 1, change_action = 'deleted'", "does not fit"),
        ("version = version + 1, change_action = 'updated', deleted_at = now()", "does not fit"),
        (
            "version = version + 1, change_action = 'deleted', deleted_at = now(), title = 'x'",
            "only an update",
        ),
        ("version = version + 1, change_action = 'receipt_added', amount = 5", "only an update"),
        ("version = version + 1, change_action = 'receipt_removed', title = 'x'", "only an update"),
    ],
)
async def test_the_rules_of_a_write_of_the_expense(
    db_env: DbEnv,
    world: World,
    event: dict,
    app_sessionmaker: Sm,
    assignment: str,
    message: str,
) -> None:
    await add(world.alice, world, event)
    before = await stored(db_env)
    with pytest.raises(DBAPIError, match=message):
        async with tenant(world, app_sessionmaker, "alice") as s:
            await s.execute(text(f"UPDATE expenses SET {assignment}"))  # noqa: S608
    assert await stored(db_env) == before


@pytest.mark.parametrize("first", ["insert", "update"])
async def test_an_expense_is_written_once_per_transaction(
    db_env: DbEnv, world: World, event: dict, app_sessionmaker: Sm, first: str
) -> None:
    expense = await add(world.alice, world, event)
    before = await stored(db_env)
    with pytest.raises(DBAPIError, match="once per transaction"):
        async with tenant(world, app_sessionmaker, "alice") as s:
            if first == "insert":
                expense = await raw_create(s, world, event)
            else:
                await run(s, TOUCH, keys(world, event, expense))
            await run(s, TOUCH, keys(world, event, expense))
    assert await stored(db_env) == before


async def test_a_deleted_expense_is_final(
    db_env: DbEnv, world: World, event: dict, app_sessionmaker: Sm
) -> None:
    expense = await add(world.alice, world, event)
    assert (await remove(world.alice, world, event, expense)).status_code == 204
    before = await stored(db_env)
    for statement in (
        TOUCH,
        "UPDATE expenses SET version = version + 1, change_action = 'updated', "
        "deleted_at = NULL WHERE id = :x",
    ):
        with pytest.raises(DBAPIError, match="deleted expense is final"):
            async with tenant(world, app_sessionmaker, "alice") as s:
                await run(s, statement, keys(world, event, expense))
    assert await stored(db_env) == before


@pytest.mark.parametrize("action", ["updated", "receipt_added"])
async def test_no_update_beyond_version_200_but_a_delete(
    db_env: DbEnv, world: World, event: dict, app_sessionmaker: Sm, action: str
) -> None:
    expense = await add(world.alice, world, event)
    await as_replica(db_env, ("UPDATE expenses SET version = 200", {}))
    with pytest.raises(DBAPIError) as excinfo:
        async with tenant(world, app_sessionmaker, "alice") as s:
            await s.execute(
                text("UPDATE expenses SET version = version + 1, change_action = :a WHERE id = :x"),
                {"a": action, "x": expense["id"]},
            )
    assert constraint(excinfo) == "opendong_expense_revisions"
    async with tenant(world, app_sessionmaker, "alice") as s:
        assert await run(s, SOFT_DELETE, keys(world, event, expense)) == 1
    assert [r[0] for r in await _revisions(db_env, expense)] == [1, 201]


@pytest.mark.parametrize("status", ["finalized", "cancelled"])
async def test_a_closed_event_takes_no_expense_write(
    db_env: DbEnv, world: World, app_sessionmaker: Sm, status: str
) -> None:
    event = await world.event(world.alice, ("alice",))
    expense = await add(world.alice, world, event)
    if status == "finalized":
        assert (await world.alice.post(world.url(event, "/finalize"))).status_code == 200
    else:
        assert (await remove(world.alice, world, event, expense)).status_code == 204
        assert (await world.alice.post(world.url(event, "/cancel"))).status_code == 200
    before = await stored(db_env)
    for write in (
        lambda s: raw_create(s, world, event),
        lambda s: run(s, SOFT_DELETE, keys(world, event, expense)),
    ):
        with pytest.raises(DBAPIError) as excinfo:
            async with tenant(world, app_sessionmaker, "alice") as s:
                await write(s)
        if status == "finalized":
            assert constraint(excinfo) == "opendong_expense_not_editable"
    assert await stored(db_env) == before


@pytest.mark.parametrize("level", ["REPEATABLE READ", "SERIALIZABLE"])
async def test_writes_need_read_committed(
    db_env: DbEnv, world: World, event: dict, app_sessionmaker: Sm, level: str
) -> None:
    expense = await add(world.alice, world, event)
    before = await stored(db_env)
    k = keys(world, event, expense) | {"p": world.pid["carol"], "me": world.pid["bob"]}
    for statement in (
        TOUCH,
        "DELETE FROM event_attendees WHERE event_id = :e AND person_id = :p",
        "UPDATE group_people SET left_at = now() WHERE group_id = :g AND id = :me",
        "UPDATE events SET status = 'cancelled' WHERE id = :e",
    ):
        with pytest.raises(DBAPIError, match="read committed") as excinfo:
            async with app_sessionmaker() as s, s.begin():
                await s.execute(text(f"SET TRANSACTION ISOLATION LEVEL {level}"))
                await s.execute(
                    text(
                        "SELECT set_config('app.user_id', :u, true), "
                        "set_config('app.group_id', :g, true)"
                    ),
                    {"u": world.alice.id, "g": world.group["id"]},
                )
                await run(s, statement, k)
        assert constraint(excinfo) is None, statement  # no API error: a 500
    with pytest.raises(DBAPIError, match="read committed"):
        async with app_sessionmaker() as s, s.begin():
            await s.execute(text(f"SET TRANSACTION ISOLATION LEVEL {level}"))
            await s.execute(
                text("SELECT set_config('app.user_id', :u, true)"), {"u": world.alice.id}
            )
            await s.execute(
                text("UPDATE users SET deleted_at = now() WHERE id = :u"), {"u": world.alice.id}
            )
    assert await stored(db_env) == before


# ---------------------------------------------------------------- no timestamp of the caller
_FORGED = "TIMESTAMPTZ '2001-02-03 04:05:06+00'"


async def test_an_insert_takes_the_time_of_the_database(
    db_env: DbEnv, world: World, event: dict, app_sessionmaker: Sm
) -> None:
    expense_id = str(uuid.uuid4())
    # Constant text of this file only.
    statement = (
        "INSERT INTO expenses (id, group_id, event_id, title, category, kind, amount, "  # noqa: S608
        "created_by_person_id, create_hash, version, change_action, change_txid, "
        "created_at, updated_at) VALUES (:x, :g, :e, 'raw', 'other', 'lump', 1000, "
        f":me, sha256('raw'), 1, 'created', '3'::xid8, {_FORGED}, {_FORGED})"
    )
    async with tenant(world, app_sessionmaker, "alice") as s:
        await s.execute(
            text(statement), keys(world, event, expense_id) | {"me": world.pid["alice"]}
        )
        await run(
            s,
            INSERT_PAYER,  # works only because the guard set its own change_txid
            keys(world, event, expense_id) | {"p": world.pid["alice"], "amount": 1000},
        )
        now = (await s.execute(text("SELECT now()"))).scalar_one()
    assert await admin_query(
        db_env.admin_url, "SELECT created_at, updated_at, deleted_at FROM expenses"
    ) == [(now, now, None)]
    # The revision, which only the definer function writes, has the same clock.
    assert await admin_query(db_env.admin_url, "SELECT at FROM expense_revisions") == [(now,)]


async def test_an_expense_is_not_born_deleted(
    db_env: DbEnv, world: World, event: dict, app_sessionmaker: Sm
) -> None:
    statement = (
        "INSERT INTO expenses (id, group_id, event_id, title, category, kind, amount, "  # noqa: S608
        "created_by_person_id, create_hash, version, change_action, deleted_at) "
        "VALUES (:x, :g, :e, 'raw', 'other', 'lump', 1, :me, sha256('raw'), 1, 'created', "
        f"{_FORGED})"
    )
    with pytest.raises(DBAPIError, match="not deleted"):
        async with tenant(world, app_sessionmaker, "alice") as s:
            await s.execute(
                text(statement),
                keys(world, event, str(uuid.uuid4())) | {"me": world.pid["alice"]},
            )
    assert await stored(db_env) == [[], [], [], [], []]


@pytest.mark.parametrize("forged", [_FORGED, "now() + interval '10 years'", "'infinity'"])
async def test_a_delete_takes_the_time_of_the_database(
    db_env: DbEnv, world: World, event: dict, app_sessionmaker: Sm, forged: str
) -> None:
    expense = await add(world.alice, world, event)
    async with tenant(world, app_sessionmaker, "alice") as s:
        await run(
            s,
            "UPDATE expenses SET version = version + 1, change_action = 'deleted', "  # noqa: S608
            f"deleted_at = {forged} WHERE id = :x",
            {"x": expense["id"]},
        )
        now = (await s.execute(text("SELECT now()"))).scalar_one()
    assert await admin_query(db_env.admin_url, "SELECT deleted_at, updated_at FROM expenses") == [
        (now, now)
    ]
    assert await admin_query(
        db_env.admin_url, "SELECT at FROM expense_revisions WHERE version = 2"
    ) == [(now,)]


async def test_an_update_moves_updated_at_and_keeps_created_at(
    db_env: DbEnv, world: World, event: dict, app_sessionmaker: Sm
) -> None:
    expense = await add(world.alice, world, event)
    ((created,),) = await admin_query(db_env.admin_url, "SELECT created_at FROM expenses")
    async with tenant(world, app_sessionmaker, "alice") as s:
        await run(s, TOUCH, keys(world, event, expense))
        now = (await s.execute(text("SELECT now()"))).scalar_one()
    assert now > created
    assert await admin_query(db_env.admin_url, "SELECT created_at, updated_at FROM expenses") == [
        (created, now)
    ]


# ---------------------------------------------------------------- the named payer (amendment)
@pytest.fixture
async def paid_by_bob(world: World, event: dict) -> dict:
    """Carol's expense that Bob paid. Bob is neither creator, organizer nor admin."""
    return await add(world.carol, world, event, lump(world, {"bob": 600, "carol": 400}))


async def _drop_payer(s, world: World, k: dict, name: str) -> int:
    return await run(
        s,
        "DELETE FROM expense_payers WHERE event_id = :e AND expense_id = :x AND person_id = :p",
        k | {"p": world.pid[name]},
    )


async def test_a_payer_writes_the_expense_and_its_rows(
    db_env: DbEnv, world: World, event: dict, paid_by_bob: dict, app_sessionmaker: Sm
) -> None:
    k = keys(world, event, paid_by_bob)
    async with tenant(world, app_sessionmaker, "bob") as s:
        assert await run(s, TOUCH, k) == 1
        assert await _drop_payer(s, world, k, "carol") == 1
        await _drop_payer(s, world, k, "bob")
        await run(s, INSERT_PAYER, k | {"p": world.pid["bob"], "amount": 1000})
    assert await violations(db_env) == []
    async with tenant(world, app_sessionmaker, "bob") as s:
        assert await run(s, SOFT_DELETE, k) == 1


async def test_a_payer_removes_itself_and_is_no_editor_any_more(
    db_env: DbEnv, world: World, event: dict, paid_by_bob: dict, app_sessionmaker: Sm
) -> None:
    k = keys(world, event, paid_by_bob)
    async with tenant(world, app_sessionmaker, "bob") as s:
        assert await run(s, TOUCH, k) == 1
        assert await _drop_payer(s, world, k, "bob") == 1
        assert await _drop_payer(s, world, k, "carol") == 1  # still the same write
        await run(s, INSERT_PAYER, k | {"p": world.pid["alice"], "amount": 1000})
    before = await stored(db_env)
    async with tenant(world, app_sessionmaker, "bob") as s:
        assert await run(s, TOUCH, k) == 0
        assert await run(s, SOFT_DELETE, k) == 0
    assert await stored(db_env) == before


@pytest.mark.parametrize("touch_first", [False, True])
@pytest.mark.parametrize("change", ["insert_self", "insert_other", "delete"])
async def test_a_viewer_cannot_write_payer_rows(
    db_env: DbEnv,
    world: World,
    event: dict,
    app_sessionmaker: Sm,
    change: str,
    touch_first: bool,
) -> None:
    # Bob sees the event and is not named here.
    expense = await add(world.carol, world, event, lump(world, {"carol": 1000}))
    before = await stored(db_env)
    k = keys(world, event, expense)
    with pytest.raises(DBAPIError, match="only together with its expense"):
        async with tenant(world, app_sessionmaker, "bob") as s:
            if touch_first:
                assert await run(s, TOUCH, k) == 0
            if change == "delete":
                await _drop_payer(s, world, k, "carol")
            else:
                name = "bob" if change == "insert_self" else "alice"
                await run(s, INSERT_PAYER, k | {"p": world.pid[name], "amount": 1})
    assert await stored(db_env) == before


async def test_naming_yourself_gives_no_right_in_the_same_statement(
    db_env: DbEnv, world: World, event: dict, app_sessionmaker: Sm
) -> None:
    expense = await add(world.carol, world, event, lump(world, {"carol": 1000}))
    before = await stored(db_env)
    k = keys(world, event, expense) | {"p": world.pid["bob"]}
    statement = (
        "WITH named AS (INSERT INTO expense_payers (group_id, event_id, expense_id, "
        "person_id, amount) VALUES (:g, :e, :x, :p, 1) RETURNING 1) "
        "UPDATE expenses SET version = version + 1, change_action = 'updated' "
        "WHERE event_id = :e AND id = :x AND EXISTS (SELECT 1 FROM named)"
    )
    with pytest.raises(DBAPIError):
        async with tenant(world, app_sessionmaker, "bob") as s:
            await run(s, statement, k)
    assert await stored(db_env) == before


@pytest.mark.parametrize("change", ["insert", "delete", "line"])
async def test_the_creator_of_one_expense_writes_nothing_of_another(
    db_env: DbEnv, world: World, event: dict, app_sessionmaker: Sm, change: str
) -> None:
    mine = await add(world.bob, world, event, lump(world, {"bob": 10}))
    other = await add(world.carol, world, event, itemised(world, payer="carol"))
    before = await stored(db_env)
    k = keys(world, event, other)
    with pytest.raises(DBAPIError, match="only together with its expense"):
        async with tenant(world, app_sessionmaker, "bob") as s:
            assert await run(s, TOUCH, keys(world, event, mine)) == 1
            assert await run(s, TOUCH, k) == 0
            if change == "insert":
                await run(s, INSERT_PAYER, k | {"p": world.pid["bob"], "amount": 1})
            elif change == "delete":
                await _drop_payer(s, world, k, "carol")
            else:
                await run(s, INSERT_LINE, k | {"position": 3, "amount": 1})
    assert await stored(db_env) == before


async def test_a_payer_removed_while_its_own_write_waits_writes_nothing(
    db_env: DbEnv, world: World, event: dict, paid_by_bob: dict, app_sessionmaker: Sm
) -> None:
    """Both skip the event lock. The statement of Bob started while he still was a payer; the
    UPDATE policy judges with that older snapshot, so the guard applies the policy again."""
    k = keys(world, event, paid_by_bob)
    async with two_sessions(world, app_sessionmaker, "carol", "bob") as (carol, bob):
        assert await run(carol, TOUCH, k) == 1
        assert await _drop_payer(carol, world, k, "bob") == 1
        assert await _drop_payer(carol, world, k, "carol") == 1
        await run(carol, INSERT_PAYER, k | {"p": world.pid["carol"], "amount": 1000})
        waiting = asyncio.create_task(outcome(run(bob, TOUCH, k)))
        await until_blocked(db_env, waiting)
        await carol.commit()
        refused = await waiting
    assert refused is not None and "may not change this expense" in refused
    assert [r[0] for r in await _revisions(db_env, paid_by_bob)] == [1, 2]
    assert await violations(db_env) == []


# ---------------------------------------------------------------- 13. history
async def test_every_write_leaves_one_revision(db_env: DbEnv, world: World, event: dict) -> None:
    expense = await add(world.carol, world, event, itemised(world, payer="bob"))
    first = {
        "title": "Market",
        "category": "groceries",
        "kind": "itemised",
        "amount": 400,
        "adjustment": 0,
        "payers": [{"person_id": world.pid["bob"], "amount": 400}],
        "lines": expense["lines"],
        "receipts": [],
    }
    r = await put(
        world.bob,
        world,
        event,
        expense,
        changed(
            expense,
            title="Shop",
            adjustment=-100,
            payers=[{"person_id": world.pid["bob"], "amount": 300}],
        ),
    )
    assert r.status_code == 200, r.text
    second = first | {
        "title": "Shop",
        "amount": 300,
        "adjustment": -100,
        "payers": [{"person_id": world.pid["bob"], "amount": 300}],
    }
    # A change that changes nothing is a version all the same.
    r = await put(world.alice, world, event, r.json(), changed(r.json()))
    assert r.status_code == 200, r.text
    assert (await remove(world.carol, world, event, r.json())).status_code == 204
    assert await _revisions(db_env, expense) == [
        (1, "created", world.pid["carol"], first),
        (2, "updated", world.pid["bob"], second),
        (3, "updated", world.pid["alice"], second),
        (4, "deleted", world.pid["carol"], second),
    ]
    assert await violations(db_env) == []


async def test_the_revision_holds_the_final_state_of_the_transaction(
    db_env: DbEnv, world: World, event: dict, app_sessionmaker: Sm
) -> None:
    async with tenant(world, app_sessionmaker, "carol") as s:
        expense = await raw_create(s, world, event, creator="carol", payers={"carol": 1000})
        await s.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))  # the first revision
        await s.execute(text("SET CONSTRAINTS ALL DEFERRED"))
        k = keys(world, event, expense)
        await _drop_payer(s, world, k, "carol")
        await run(s, INSERT_PAYER, k | {"p": world.pid["bob"], "amount": 1000})
    ((version, action, actor, snapshot),) = await _revisions(db_env, expense)
    assert (version, action, actor) == (1, "created", world.pid["carol"])
    assert snapshot["payers"] == [{"person_id": world.pid["bob"], "amount": 1000}]


async def test_a_write_without_an_actor_fails(db_env: DbEnv, world: World, event: dict) -> None:
    """The owner passes RLS but is nobody: no change goes without a name in the history."""
    expense = await add(world.alice, world, event)
    before = await stored(db_env)
    with pytest.raises(DBAPIError, match="needs an actor"):
        await admin_query(db_env.admin_url, TOUCH, e=event["id"], x=expense["id"])
    assert await stored(db_env) == before


# ---------------------------------------------------------------- limits in the database
_FILL = (
    "INSERT INTO expenses (id, group_id, event_id, title, category, kind, amount, "
    "created_by_person_id, create_hash, version, change_action, change_txid, deleted_at) "
    "SELECT gen_random_uuid(), CAST(:g AS uuid), CAST(:e AS uuid), 'f', 'other', 'lump', 1, "
    "CAST(:me AS uuid), sha256('f'), 1, 'created', '3'::xid8, "
    "CASE WHEN n <= :deleted THEN now() END FROM generate_series(1, :total) n"
)


@pytest.mark.parametrize(
    ("total", "deleted", "allowed"),
    [(299, 0, True), (300, 0, False), (999, 800, True), (1000, 800, False)],
)
async def test_the_database_counts_the_expenses_of_an_event(
    db_env: DbEnv,
    world: World,
    event: dict,
    app_sessionmaker: Sm,
    total: int,
    deleted: int,
    allowed: bool,
) -> None:
    fill = {"g": world.group["id"], "e": event["id"], "me": world.pid["alice"]}
    await as_replica(db_env, (_FILL, fill | {"total": total, "deleted": deleted}))

    async def create() -> None:
        async with tenant(world, app_sessionmaker, "alice") as s:
            await raw_create(s, world, event)

    assert await outcome(create()) == (None if allowed else "opendong_expense_limit")


# The counts run only for a new row. That holds because nothing else raises either of them:
# no deleted expense becomes live again, no expense moves, and every new row is checked.
_UNDELETE = {
    "update": "UPDATE expenses SET version = version + 1, change_action = 'updated', "
    "deleted_at = NULL WHERE event_id = :e AND id = :x",
    "on_conflict": "INSERT INTO expenses (id, group_id, event_id, title, category, kind, "
    "amount, created_by_person_id, create_hash, version, change_action) VALUES (:x, :g, :e, "
    "'raw', 'other', 'lump', 1, :me, sha256('raw'), 1, 'created') "
    "ON CONFLICT (event_id, id) DO UPDATE SET version = expenses.version + 1, "
    "change_action = 'updated', deleted_at = NULL",
}


@pytest.mark.parametrize("how", _UNDELETE)
async def test_a_deleted_expense_never_counts_as_live_again(
    db_env: DbEnv, world: World, event: dict, app_sessionmaker: Sm, how: str
) -> None:
    expense = await add(world.alice, world, event)
    assert (await remove(world.alice, world, event, expense)).status_code == 204
    before = await stored(db_env)
    with pytest.raises(DBAPIError, match="deleted expense is final"):
        async with tenant(world, app_sessionmaker, "alice") as s:
            await run(s, _UNDELETE[how], keys(world, event, expense) | {"me": world.pid["alice"]})
    assert await stored(db_env) == before


@pytest.mark.parametrize("column", ["event_id", "group_id"])
async def test_an_expense_never_moves(
    db_env: DbEnv, world: World, event: dict, app_sessionmaker: Sm, column: str
) -> None:
    """The app has no privilege on the column; the guard refuses even the superuser, who
    passes both the grants and RLS."""
    other = await world.event(world.alice, ("alice",))
    expense = await add(world.alice, world, event)
    before = await stored(db_env)
    target = other["id"] if column == "event_id" else world.other["id"]
    statement = (
        f"UPDATE expenses SET {column} = :target, version = version + 1, "  # noqa: S608
        "change_action = 'updated' WHERE id = :x"
    )
    with pytest.raises(DBAPIError, match="permission denied"):
        async with tenant(world, app_sessionmaker, "alice") as s:
            await run(s, statement, {"target": target, "x": expense["id"]})
    # In another group there is no such event, which the guard sees first.
    refusal = "never change" if column == "event_id" else "only while the event is scheduled"
    with pytest.raises(DBAPIError, match=refusal):
        await admin_query(db_env.admin_url, statement, target=target, x=expense["id"])
    assert await stored(db_env) == before


@pytest.mark.parametrize("toggled", [False, True])
@pytest.mark.parametrize(("total", "deleted"), [(299, 0), (999, 800)])
async def test_the_last_free_place_is_taken_once(
    db_env: DbEnv,
    world: World,
    event: dict,
    app_sessionmaker: Sm,
    total: int,
    deleted: int,
    toggled: bool,
) -> None:
    """Two new expenses where one fits. With ``toggled`` the first passes its check inside
    the transaction; the second still brings its own."""
    fill = {"g": world.group["id"], "e": event["id"], "me": world.pid["alice"]}
    await as_replica(db_env, (_FILL, fill | {"total": total, "deleted": deleted}))
    before = await stored(db_env)
    reached_commit = False
    with pytest.raises(DBAPIError) as excinfo:
        async with tenant(world, app_sessionmaker, "alice") as s:
            await raw_create(s, world, event)
            if toggled:
                await s.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))  # it fits
                await s.execute(text("SET CONSTRAINTS ALL DEFERRED"))
            await raw_create(s, world, event)
            reached_commit = True
            if toggled:
                await s.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
    assert reached_commit and constraint(excinfo) == "opendong_expense_limit"
    assert await stored(db_env) == before


async def test_a_delete_makes_room_in_the_same_transaction(
    db_env: DbEnv, world: World, event: dict, app_sessionmaker: Sm
) -> None:
    expense = await add(world.alice, world, event)
    fill = {"g": world.group["id"], "e": event["id"], "me": world.pid["alice"]}
    await as_replica(db_env, (_FILL, fill | {"total": 299, "deleted": 0}))
    async with tenant(world, app_sessionmaker, "alice") as s:
        await raw_create(s, world, event)
        assert await run(s, SOFT_DELETE, keys(world, event, expense)) == 1
    ((live,),) = await admin_query(
        db_env.admin_url, "SELECT count(*) FROM expenses WHERE deleted_at IS NULL"
    )
    assert live == 300


# ---------------------------------------------------------------- no empty receipt version
@pytest.mark.parametrize("immediate", [False, True])
@pytest.mark.parametrize(
    ("action", "version"),
    [("receipt_added", 1), ("receipt_removed", 1), ("receipt_removed", 250)],
)
async def test_a_receipt_action_without_a_receipt_change_is_refused(
    db_env: DbEnv,
    world: World,
    event: dict,
    app_sessionmaker: Sm,
    action: str,
    version: int,
    immediate: bool,
) -> None:
    """An editor, in SQL, changing nothing but the action. The statement passes the guard;
    the commit check refuses it."""
    expense = await add(world.alice, world, event)
    if version != 1:
        await as_replica(db_env, ("UPDATE expenses SET version = :v", {"v": version}))
    before = await stored(db_env)
    written = False
    with pytest.raises(DBAPIError) as excinfo:
        async with tenant(world, app_sessionmaker, "alice") as s:
            if immediate:
                await s.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
            assert (
                await run(
                    s,
                    "UPDATE expenses SET version = version + 1, change_action = :a WHERE id = :x",
                    {"a": action, "x": expense["id"]},
                )
                == 1
            )
            written = True
    assert written is not immediate
    assert constraint(excinfo) == "opendong_expense_receipt_action"
    assert await stored(db_env) == before


async def test_more_than_twenty_payers_fail(
    db_env: DbEnv, world: World, app_sessionmaker: Sm
) -> None:
    """The count is judged before who they are, so rows set up as the owner are enough."""
    event = await world.event(world.alice, ("alice",))
    expense = await add(world.alice, world, event, lump(world, {"alice": 21}))
    rows = [
        (
            "INSERT INTO expense_payers (group_id, event_id, expense_id, person_id, amount) "
            "VALUES (:g, :e, :x, gen_random_uuid(), 1)",
            keys(world, event, expense),
        )
        for _ in range(20)
    ]
    await as_replica(db_env, *rows, ("UPDATE expense_payers SET amount = 1", {}))
    ((count, total),) = await admin_query(
        db_env.admin_url, "SELECT count(*), sum(amount) FROM expense_payers"
    )
    assert (count, total) == (21, 21)
    with pytest.raises(DBAPIError) as excinfo:
        async with tenant(world, app_sessionmaker, "alice") as s:
            assert await run(s, TOUCH, keys(world, event, expense)) == 1
    assert constraint(excinfo) == "opendong_expense_sum"
    r = await world.alice.delete(f"{world.url(event)}/expenses/{expense['id']}?version=1")
    assert r.status_code == 204  # a delete is judged by none of it
