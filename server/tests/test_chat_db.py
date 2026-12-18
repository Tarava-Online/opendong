"""The database layer of the chat (ADR-0010) as the non-owner application role: no table access,
the privileges and search path of every function, empty settings, the isolation level, the host
functions, and the comparison of ``event_visible_to`` with the body of 0006."""

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db import make_engine, tenant_session
from tests.chat_helpers import Chat, clean_chat, open_chat, world  # noqa: F401
from tests.conftest import DbEnv, admin_query
from tests.events_helpers import World, day

Sm = async_sessionmaker[AsyncSession]
TABLES = (
    "chat_conversations",
    "chat_messages",
    "chat_mentions",
    "chat_reactions",
    "chat_hidden",
    "chat_reads",
    "chat_former_senders",
)
SET_TENANT = "SELECT set_config('app.user_id', :u, true), set_config('app.group_id', :g, true)"
SEND = "SELECT * FROM chat_send('event', :e, gen_random_uuid(), 'x', NULL, '[]'::jsonb)"
# A column of each table, for an UPDATE that has to fail on privileges, not on names.
UPDATE_COLUMN = {
    "chat_conversations": "rev",
    "chat_messages": "rev",
    "chat_mentions": "ord",
    "chat_reactions": "created_at",
    "chat_hidden": "rev",
    "chat_reads": "updated_at",
    "chat_former_senders": "rev",
}
APP_FUNCTIONS = {
    "chat_access": "text, uuid",
    "chat_state": "text, uuid",
    "chat_history": "text, uuid, bigint, integer",
    "chat_changes": "text, uuid, bigint, integer",
    "chat_message": "text, uuid, uuid",
    "chat_members": "text, uuid",
    "chat_summaries": "",
    "chat_publish_view": "text, uuid, text, uuid",
    "chat_export": "",
    "chat_send": "text, uuid, uuid, text, uuid, jsonb",
    "chat_edit": "text, uuid, uuid, text, jsonb",
    "chat_delete": "text, uuid, uuid",
    "chat_hide": "text, uuid, uuid",
    "chat_react": "text, uuid, uuid, text, boolean",
    "chat_pin": "text, uuid, uuid",
    "chat_mark_read": "text, uuid, bigint",
    # Migration 0020: stores the unlock of an event's conversation (the send path calls it).
    "chat_unlock_event": "uuid",
}
NOT_FOR_APP = {
    # Migration 0020: the one copy of the money rule and the validity of a stored unlock.
    "chat_gate_reason": "uuid, uuid",
    "chat_unlock_valid": "uuid",
    # The one copy of the source order of a stored unlock, and the two trigger functions that
    # call it when the organizer changes or leaves (a trigger fires without EXECUTE).
    "chat_unlock_store": "uuid, uuid",
    "chat_unlock_organizer_changed": "",
    "chat_unlock_member_left": "",
    "chat_user_can_read": "text, uuid, uuid",
    "chat_audience": "text, uuid",
    "chat_user_name": "uuid",
    "event_visible_to": "uuid, uuid",
    "chat_user_deleted": "",
    "chat_ts": "timestamptz",
    "chat_sender_json": "uuid, uuid",
    "chat_reply_json": "uuid, uuid, uuid",
    "chat_message_json": "uuid, uuid",
    "chat_pin_json": "uuid, uuid",
    "chat_mentions_equal": "uuid, jsonb",
    "chat_open": "text, uuid, text, uuid[]",
}


def _tenant(world: World, sm: Sm, name: str = "alice"):
    user = getattr(world, name)
    return tenant_session(uuid.UUID(user.id), uuid.UUID(world.group["id"]), sessionmaker=sm)


async def test_direct_access_to_every_chat_table_is_refused(
    world: World, app_sessionmaker: Sm
) -> None:
    chat = await open_chat(world)
    await chat.say(world.alice, "x")
    statements = []
    for table, column in UPDATE_COLUMN.items():
        statements += [
            f"SELECT * FROM {table}",  # noqa: S608
            f"INSERT INTO {table} DEFAULT VALUES",  # noqa: S608
            f"UPDATE {table} SET {column} = {column}",  # noqa: S608
            f"DELETE FROM {table}",  # noqa: S608
        ]
    for sql in statements:
        with pytest.raises(DBAPIError) as refused:
            async with _tenant(world, app_sessionmaker) as s:
                await s.execute(text(sql))
        assert "permission denied" in str(refused.value), sql
    for table in TABLES:
        for privilege in ("SELECT", "INSERT", "UPDATE", "DELETE", "TRUNCATE", "REFERENCES"):
            (row,) = await admin_query(
                world.alice.api.db_env.admin_url,
                f"SELECT has_table_privilege('opendong_app', '{table}', '{privilege}')",  # noqa: S608
            )
            assert row == (False,), (table, privilege)


async def test_tables_force_rls_with_the_owner_policy_only(db_env: DbEnv) -> None:
    rows = await admin_query(
        db_env.admin_url,
        "SELECT c.relname, c.relrowsecurity, c.relforcerowsecurity, pg_get_userbyid(c.relowner), "
        "(SELECT array_agg(p.policyname || ':' || p.roles::text || ':' || p.cmd) "
        "FROM pg_policies p WHERE p.tablename = c.relname), c.relacl IS NULL "
        "FROM pg_class c WHERE c.relname = ANY(:names) AND c.relkind = 'r' ORDER BY c.relname",
        names=list(TABLES),
    )
    assert [r[0] for r in rows] == sorted(TABLES)
    for name, enabled, forced, owner, policies, no_acl in rows:
        assert enabled and forced and owner == "opendong_owner", name
        assert policies == [f"{name}_owner:{{opendong_owner}}:ALL"], name
        # No ACL beyond the owner's default, so nothing is granted to anybody.
        assert no_acl, name


async def test_function_privileges_and_search_path(db_env: DbEnv) -> None:
    signatures = APP_FUNCTIONS | NOT_FOR_APP
    rows = await admin_query(
        db_env.admin_url,
        "SELECT p.proname, p.prosecdef, p.proconfig, pg_get_userbyid(p.proowner), "
        "has_function_privilege('opendong_app', p.oid, 'EXECUTE'), "
        "EXISTS (SELECT 1 FROM aclexplode(COALESCE(p.proacl, acldefault('f', p.proowner))) a "
        "WHERE a.grantee = 0), p.pronargs "
        "FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace "
        "WHERE n.nspname = 'public' AND (p.proname LIKE 'chat\\_%' "
        "OR p.proname IN ('event_visible_to', 'app_can_see_event')) ORDER BY p.proname",
    )
    names = {r[0] for r in rows}
    assert names == set(signatures) | {"app_can_see_event"}
    for name, definer, config, owner, app_may, public_may, _ in rows:
        assert definer and owner == "opendong_owner", name
        assert config == ["search_path=pg_catalog, public, pg_temp"], name
        assert not public_may, name
        assert app_may is (name in APP_FUNCTIONS or name == "app_can_see_event"), name
    # The signatures are the ones the service calls.
    for name, args in signatures.items():
        (row,) = await admin_query(
            db_env.admin_url, f"SELECT to_regprocedure('public.{name}({args})') IS NOT NULL"
        )
        assert row == (True,), name


async def test_no_function_takes_the_acting_user(db_env: DbEnv) -> None:
    rows = await admin_query(
        db_env.admin_url,
        "SELECT p.proname, COALESCE(p.proargnames[1:p.pronargs], '{}') FROM pg_proc p "
        "JOIN pg_namespace n ON n.oid = p.pronamespace "
        "WHERE n.nspname = 'public' AND p.proname = ANY(:names)",
        names=list(APP_FUNCTIONS),
    )
    for name, arguments in rows:
        assert not any("user" in a for a in arguments), name


async def test_the_application_cannot_call_internal_or_host_functions(
    world: World, app_sessionmaker: Sm
) -> None:
    event = (await open_chat(world)).event["id"]
    calls = [
        "SELECT chat_user_can_read('event', :e, :u)",
        "SELECT * FROM chat_audience('event', :e)",
        "SELECT * FROM chat_user_name(:u)",
        "SELECT event_visible_to(:e, :u)",
        "SELECT chat_message_json(:u, :e)",
        "SELECT chat_pin_json(:u, :e)",
        "SELECT * FROM chat_open('event', :e, 'create', ARRAY[]::uuid[])",
    ]
    for sql in calls:
        with pytest.raises(DBAPIError) as refused:
            async with _tenant(world, app_sessionmaker) as s:
                await s.execute(text(sql), {"e": uuid.UUID(event), "u": uuid.UUID(world.alice.id)})
        assert "permission denied" in str(refused.value), sql
    # The one host function it may call answers for the current user and group only.
    async with _tenant(world, app_sessionmaker) as s:
        row = (
            await s.execute(text("SELECT * FROM chat_access('event', :e)"), {"e": uuid.UUID(event)})
        ).one()
        assert tuple(row) == (True, True, True, None)
        row = (
            await s.execute(text("SELECT * FROM chat_access('topic', :e)"), {"e": uuid.UUID(event)})
        ).one()
        assert tuple(row) == (False, False, False, None)
    async with _tenant(world, app_sessionmaker, "bob") as s:
        row = (
            await s.execute(text("SELECT * FROM chat_access('event', :e)"), {"e": uuid.UUID(event)})
        ).one()
        assert tuple(row) == (False, False, False, None)


async def test_an_empty_setting_reads_nothing_and_writes_nothing(
    world: World, app_sessionmaker: Sm
) -> None:
    chat = await open_chat(world)
    m = await chat.say(world.alice, "hello")
    e, mid = uuid.UUID(chat.event["id"]), uuid.UUID(m["id"])
    reads = [
        "SELECT * FROM chat_summaries()",
        "SELECT * FROM chat_state('event', :e)",
        "SELECT * FROM chat_history('event', :e, NULL, 50)",
        "SELECT * FROM chat_changes('event', :e, 0, 100)",
        "SELECT * FROM chat_message('event', :e, :m)",
        "SELECT * FROM chat_members('event', :e)",
        "SELECT * FROM chat_publish_view('event', :e, 'message', :m)",
    ]
    writes = [
        SEND,
        "SELECT * FROM chat_edit('event', :e, :m, 'x', '[]'::jsonb)",
        "SELECT * FROM chat_delete('event', :e, :m)",
        "SELECT * FROM chat_hide('event', :e, :m)",
        "SELECT * FROM chat_react('event', :e, :m, 'heart', true)",
        "SELECT * FROM chat_pin('event', :e, :m)",
        "SELECT chat_mark_read('event', :e, 1)",
    ]
    # The export needs a user and no group; without a user it reads nothing.
    async with app_sessionmaker() as s, s.begin():
        await s.execute(text("SELECT set_config('app.user_id', '', true)"))
        assert (await s.execute(text("SELECT * FROM chat_export()"))).all() == []
    async with app_sessionmaker() as s, s.begin():
        await s.execute(text("SELECT set_config('app.user_id', :u, true)"), {"u": world.alice.id})
        assert len((await s.execute(text("SELECT * FROM chat_export()"))).all()) == 1
    for user, group in (("", ""), (world.alice.id, ""), ("", world.group["id"])):
        for sql in reads:
            async with app_sessionmaker() as s, s.begin():
                await s.execute(
                    text(SET_TENANT),
                    {"u": user, "g": group},
                )
                assert (await s.execute(text(sql), {"e": e, "m": mid})).all() == [], (sql, user)
        for sql in writes:
            with pytest.raises(DBAPIError) as refused:
                async with app_sessionmaker() as s, s.begin():
                    await s.execute(
                        text(SET_TENANT),
                        {"u": user, "g": group},
                    )
                    await s.execute(text(sql), {"e": e, "m": mid})
            assert "opendong_chat_not_found" in str(refused.value), (sql, user)


async def test_a_write_needs_read_committed(world: World, app_sessionmaker: Sm) -> None:
    chat = await open_chat(world)
    e = uuid.UUID(chat.event["id"])
    with pytest.raises(DBAPIError) as refused:
        async with app_sessionmaker() as s, s.begin():
            await s.connection(execution_options={"isolation_level": "REPEATABLE READ"})
            await s.execute(
                text(SET_TENANT),
                {"u": world.alice.id, "g": world.group["id"]},
            )
            await s.execute(
                text(SEND),
                {"e": e},
            )
    assert "read committed" in str(refused.value)
    assert await world.alice.api.sql("SELECT count(*) FROM chat_messages") == [(0,)]


async def test_a_message_of_another_group_cannot_be_reached(
    world: World, app_sessionmaker: Sm
) -> None:
    chat = await open_chat(world)
    m = await chat.say(world.alice, "hello")
    e, mid = uuid.UUID(chat.event["id"]), uuid.UUID(m["id"])
    # Eve in her own group, naming the event and message of group A.
    async with tenant_session(
        uuid.UUID(world.eve.id), uuid.UUID(world.other["id"]), sessionmaker=app_sessionmaker
    ) as s:
        for sql in (
            "SELECT * FROM chat_state('event', :e)",
            "SELECT * FROM chat_message('event', :e, :m)",
            "SELECT * FROM chat_changes('event', :e, 0, 10)",
        ):
            assert (await s.execute(text(sql), {"e": e, "m": mid})).all() == []


async def test_the_audience_of_a_bearer_who_does_not_attend(world: World, db_env: DbEnv) -> None:
    chat = await open_chat(world, ("alice", "child"))
    published = await open_chat(world, ("alice", "carol"), status="cancelled")
    engine = make_engine(db_env.admin_url, pooled=False)
    try:
        async with engine.begin() as conn:
            await conn.execute(
                text("SELECT set_config('app.group_id', :g, true)"), {"g": world.group["id"]}
            )
            rows = (
                await conn.execute(
                    text("SELECT user_id, can_post FROM chat_audience('event', :e)"),
                    {"e": uuid.UUID(chat.event["id"])},
                )
            ).all()
            audience = {str(u): post for u, post in rows}
            assert audience == {world.alice.id: True, world.bob.id: True}
            rows = (
                await conn.execute(
                    text("SELECT user_id, can_post FROM chat_audience('event', :e)"),
                    {"e": uuid.UUID(published.event["id"])},
                )
            ).all()
            assert {str(u): post for u, post in rows} == {
                world.alice.id: False,
                world.carol.id: False,
            }
    finally:
        await engine.dispose()


_OLD_BODY = (
    "SELECT EXISTS (SELECT 1 FROM public.events e "
    "JOIN public.group_people me ON me.group_id = e.group_id "
    "AND me.user_id = public.app_current_user_id() "
    "AND me.kind = 'member' AND me.left_at IS NULL "
    "WHERE e.id = CAST(:e AS uuid) AND e.group_id = public.app_current_group_id() "
    "AND public.app_is_group_member() "
    "AND (e.organizer_person_id = me.id OR (e.published_at IS NOT NULL AND EXISTS ("
    "SELECT 1 FROM public.event_attendees a "
    "JOIN public.group_people p ON p.group_id = a.group_id AND p.id = a.person_id "
    "WHERE a.event_id = e.id AND (a.person_id = me.id "
    "OR COALESCE(a.bearer_person_id_snapshot, a.bearer_override_person_id, "
    "p.bearer_person_id) = me.id)))))"
)


async def test_event_visible_to_answers_as_the_body_of_0006(world: World, db_env: DbEnv) -> None:
    """The new predicate, the wrapper and the old body agree for every user, group and event of
    fixtures that cover an effective bearer, a household bearer, a dependent, a draft, a
    published and a never published cancelled event, a second group, a member who left and an
    empty user setting."""
    alice = world.alice
    events = [
        await world.event(alice, ("alice", "child")),  # the bearer of the dependent: Bob
        await world.event(alice, ("alice", "carol")),
        await world.event(alice, ("alice",), status="draft"),
        await world.event(alice, ("alice", "carol"), status="cancelled"),
        await world.event(alice, ("alice", "bob"), status="finalized"),
    ]
    # A household: Bob bears the share of Carol, who attends.
    household = (
        await alice.post(
            world.base,
            {
                "name": "Household",
                "start_date": day(),
                "attendees": [
                    {"person_id": world.pid["alice"]},
                    {"person_id": world.pid["carol"]},
                ],
            },
        )
    ).json()
    await world.stored_override(household, "carol", "bob")
    assert (await alice.post(world.url(household, "/publish"))).status_code == 200
    events.append(household)
    never = await world.event(alice, ("alice",), status="draft")
    cancelled_draft = await alice.post(world.url(never, "/cancel"))
    assert cancelled_draft.status_code == 200
    events.append(never)
    # A member who left: Carol.
    assert (await world.carol.leave(world.group)).status_code == 204

    users = [u.id for u in (world.alice, world.bob, world.carol, world.dan, world.eve)] + [""]
    groups = [world.group["id"], world.other["id"], ""]
    engine = make_engine(db_env.admin_url, pooled=False)
    seen = {True: 0, False: 0}
    try:
        for user in users:
            for group in groups:
                for event in events:
                    async with engine.begin() as conn:
                        await conn.execute(
                            text(
                                "SELECT set_config('app.user_id', :u, true), "
                                "set_config('app.group_id', :g, true)"
                            ),
                            {"u": user, "g": group},
                        )
                        params = {"e": event["id"]}
                        old = (await conn.execute(text(_OLD_BODY), params)).scalar_one()
                        wrapper = (
                            await conn.execute(
                                text("SELECT app_can_see_event(CAST(:e AS uuid))"), params
                            )
                        ).scalar_one()
                        new = (
                            await conn.execute(
                                text(
                                    "SELECT event_visible_to(CAST(:e AS uuid), "
                                    "NULLIF(current_setting('app.user_id'), '')::uuid)"
                                ),
                                params,
                            )
                        ).scalar_one()
                    assert old == wrapper == new, (user, group, event["id"], old, wrapper, new)
                    seen[bool(old)] += 1
    finally:
        await engine.dispose()
    assert seen[True] > 5 and seen[False] > 50  # the fixtures see both answers
