"""Media gating by entitlements (ADR-0011, "Media rules"; DONG-106 second half; migration 0022).

No gated upload path exists on main: the tests drive the SQL rule (``media_gate_reason`` as the
owner, ``media_upload_reason`` and the Python adapter as the application role) in both states of
the switch, for each way to hold an entitlement and for the scope of a group grant.
Purchases and grants are written straight into the tables (as the superuser)."""

import asyncio
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from alembic import command
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.billing.media_gate import media_gate_reason
from app.db import tenant_session
from tests.chat_helpers import Chat, clean_chat, open_chat, world  # noqa: F401
from tests.conftest import DbEnv, admin_query, alembic_config, set_enforcement, wipe
from tests.events_helpers import World, day
from tests.groups_helpers import User

Sm = async_sessionmaker[AsyncSession]


@pytest.fixture(autouse=True)
async def clean_media(db_env: DbEnv):
    yield
    await wipe(
        db_env.admin_url,
        "TRUNCATE event_chat_unlocks, billing_purchase_tokens, billing_purchases, "
        "entitlement_grants CASCADE",
    )


@pytest.fixture
async def enforced(world: World, db_env: DbEnv):
    """Enforcement on. It needs ``world``: every API fixture starts the switch off."""
    await set_enforcement(db_env.admin_url, True)
    yield
    await set_enforcement(db_env.admin_url, False)


def uid(user: User | str) -> uuid.UUID:
    return uuid.UUID(user if isinstance(user, str) else user.id)


async def buy_media(
    db_env: DbEnv, user: User, *, until: datetime | None = None, kind: str = "media"
) -> None:
    until = until or datetime.now(UTC) + timedelta(days=30)
    await admin_query(
        db_env.admin_url,
        "INSERT INTO billing_purchases (user_id, sku, kind, purchase_token, valid_until) "
        "VALUES (:u, :sku, :kind, :token, :until)",
        u=uid(user),
        sku="chat_unlock" if kind == "chat" else "media_30d",
        kind=kind,
        token=f"media-{uuid.uuid4()}",
        until=None if kind == "chat" else until,
    )


async def give(
    db_env: DbEnv,
    *,
    user: User | None = None,
    group: str | None = None,
    until: datetime | None = None,
    kind: str = "media",
) -> None:
    await admin_query(
        db_env.admin_url,
        "INSERT INTO entitlement_grants "
        "(kind, user_id, group_id, reason, granted_by, valid_until) "
        "VALUES (:kind, :u, :g, 'team', 'cli', :until)",
        kind=kind,
        u=uid(user) if user else None,
        g=uid(group) if group else None,
        until=until,
    )


async def gate(db_env: DbEnv, event: dict, user: User) -> str | None:
    ((reason,),) = await admin_query(
        db_env.admin_url,
        "SELECT media_gate_reason(:e, :u)",
        e=uid(event["id"]),
        u=uid(user),
    )
    return reason


async def as_app(
    app_sessionmaker: Sm, user: User, group: dict, event: dict | str, *, adapter: bool = False
) -> str | None:
    """The answer the application gets for ``user`` working in ``group``."""
    event_id = uid(event if isinstance(event, str) else event["id"])
    async with tenant_session(uid(user), uid(group["id"]), sessionmaker=app_sessionmaker) as s:
        if adapter:
            return await media_gate_reason(s, event_id)
        return (await s.execute(text("SELECT media_upload_reason(:e)"), {"e": event_id})).scalar()


async def other_event(world: World) -> dict:
    """A published event in Eve's group B."""
    base = f"/v1/groups/{world.other['id']}/events"
    r = await world.eve.post(base, {"name": "Other", "start_date": day()})
    assert r.status_code == 201, r.text
    r = await world.eve.post(f"{base}/{r.json()['id']}/publish")
    assert r.status_code == 200, r.text
    return r.json()


# ---------------------------------------------------------------- the switch is off
async def test_with_enforcement_off_nothing_is_gated(
    world: World, db_env: DbEnv, app_sessionmaker: Sm
) -> None:
    chat = await open_chat(world, ("alice", "carol"))
    for user in (world.alice, world.carol):
        assert await gate(db_env, chat.event, user) is None
        assert await as_app(app_sessionmaker, user, world.group, chat.event) is None
    # Also for an event that does not exist and for a stranger: no answer is computed.
    assert await gate(db_env, {"id": str(uuid.uuid4())}, world.eve) is None
    assert await as_app(app_sessionmaker, world.eve, world.other, chat.event) is None


async def test_turning_enforcement_off_again_ungates(
    world: World, enforced: None, db_env: DbEnv, app_sessionmaker: Sm
) -> None:
    chat = await open_chat(world, ("alice", "carol"))
    assert await as_app(app_sessionmaker, world.carol, world.group, chat.event) == "not_paid"
    await set_enforcement(db_env.admin_url, False)
    assert await as_app(app_sessionmaker, world.carol, world.group, chat.event) is None


# ---------------------------------------------------------------- the entitlement
async def test_without_an_entitlement_the_upload_is_not_paid(
    world: World, enforced: None, db_env: DbEnv, app_sessionmaker: Sm
) -> None:
    chat = await open_chat(world, ("alice", "carol"))
    for user in (world.alice, world.carol):
        assert await gate(db_env, chat.event, user) == "not_paid"
        assert await as_app(app_sessionmaker, user, world.group, chat.event) == "not_paid"
    # An event that does not exist is locked, not an error.
    assert await gate(db_env, {"id": str(uuid.uuid4())}, world.alice) == "locked"


async def test_an_own_media_purchase_allows_the_upload(
    world: World, enforced: None, db_env: DbEnv, app_sessionmaker: Sm
) -> None:
    chat = await open_chat(world, ("alice", "carol"))
    await buy_media(db_env, world.carol)
    assert await as_app(app_sessionmaker, world.carol, world.group, chat.event) is None
    assert (
        await as_app(app_sessionmaker, world.carol, world.group, chat.event, adapter=True) is None
    )
    # It is the uploader's own entitlement: the organizer who did not buy has none.
    assert await as_app(app_sessionmaker, world.alice, world.group, chat.event) == "not_paid"
    assert (
        await as_app(app_sessionmaker, world.alice, world.group, chat.event, adapter=True)
        == "not_paid"
    )


async def test_an_own_grant_allows_the_upload_and_a_chat_entitlement_does_not(
    world: World, enforced: None, db_env: DbEnv, app_sessionmaker: Sm
) -> None:
    chat = await open_chat(world, ("alice", "carol"))
    await buy_media(db_env, world.alice, kind="chat")
    await give(db_env, user=world.alice, kind="chat")
    assert await gate(db_env, chat.event, world.alice) == "not_paid"
    await give(db_env, user=world.alice)  # a media grant without an end
    assert await gate(db_env, chat.event, world.alice) is None
    await give(db_env, user=world.carol, until=datetime.now(UTC) + timedelta(days=1))
    assert await as_app(app_sessionmaker, world.carol, world.group, chat.event) is None


async def test_an_expired_entitlement_is_not_paid(
    world: World, enforced: None, db_env: DbEnv, app_sessionmaker: Sm
) -> None:
    chat = await open_chat(world, ("alice", "carol"))
    gone = datetime.now(UTC) - timedelta(seconds=1)
    await buy_media(db_env, world.carol, until=gone)
    await give(db_env, user=world.alice, until=gone)
    for user in (world.alice, world.carol):
        assert await as_app(app_sessionmaker, user, world.group, chat.event) == "not_paid"
    # A renewal restores it at once (valid_until, not state, decides).
    await buy_media(db_env, world.carol)
    assert await as_app(app_sessionmaker, world.carol, world.group, chat.event) is None


async def test_a_revoked_grant_and_a_refunded_purchase_are_not_paid(
    world: World, enforced: None, db_env: DbEnv, app_sessionmaker: Sm
) -> None:
    chat = await open_chat(world, ("alice", "carol"))
    await give(db_env, user=world.alice)
    await buy_media(db_env, world.carol)
    await admin_query(db_env.admin_url, "UPDATE entitlement_grants SET revoked_at = now()")
    await admin_query(db_env.admin_url, "UPDATE billing_purchases SET state = 'refunded'")
    for user in (world.alice, world.carol):
        assert await as_app(app_sessionmaker, user, world.group, chat.event) == "not_paid"


# ---------------------------------------------------------------- group grants
async def test_a_group_grant_counts_for_a_member_inside_that_group(
    world: World, enforced: None, db_env: DbEnv, app_sessionmaker: Sm
) -> None:
    chat = await open_chat(world, ("alice", "carol"))
    await give(db_env, group=world.group["id"])
    for user in (world.alice, world.carol):  # the organizer and a plain member
        assert await gate(db_env, chat.event, user) is None
        assert await as_app(app_sessionmaker, user, world.group, chat.event) is None


async def test_a_group_grant_does_not_count_in_another_groups_event(
    world: World, enforced: None, db_env: DbEnv, app_sessionmaker: Sm
) -> None:
    # Alice belongs to both groups; the grant is of group A only.
    await world.alice.join(world.eve, world.other)
    mine = await open_chat(world, ("alice", "carol"))
    theirs = await other_event(world)
    await give(db_env, group=world.group["id"])
    assert await as_app(app_sessionmaker, world.alice, world.group, mine.event) is None
    assert await gate(db_env, theirs, world.alice) == "not_paid"
    assert await as_app(app_sessionmaker, world.alice, world.other, theirs) == "not_paid"
    # The other way round: a grant of group B counts in B and not in A.
    await admin_query(db_env.admin_url, "UPDATE entitlement_grants SET revoked_at = now()")
    await give(db_env, group=world.other["id"])
    assert await as_app(app_sessionmaker, world.alice, world.other, theirs) is None
    assert await as_app(app_sessionmaker, world.alice, world.group, mine.event) == "not_paid"


async def test_a_group_grant_does_not_cover_someone_who_left_the_group(
    world: World, enforced: None, db_env: DbEnv
) -> None:
    chat = await open_chat(world, ("alice", "carol"))
    await give(db_env, group=world.group["id"])
    assert (await world.carol.leave(world.group)).status_code in (200, 204)
    assert await gate(db_env, chat.event, world.carol) == "not_paid"


# ---------------------------------------------------------------- tenants and the application role
async def test_another_tenant_gets_nothing(
    world: World, enforced: None, db_env: DbEnv, app_sessionmaker: Sm
) -> None:
    chat = await open_chat(world, ("alice", "carol"))
    await buy_media(db_env, world.alice)
    await buy_media(db_env, world.eve)
    await give(db_env, group=world.group["id"])
    assert await as_app(app_sessionmaker, world.alice, world.group, chat.event) is None
    # Eve (group B) and Alice with the wrong tenant: the event might as well not exist, and the
    # answer is the same whatever the entitlements are.
    for user, group in ((world.eve, world.other), (world.alice, world.other)):
        assert await as_app(app_sessionmaker, user, group, chat.event) == "locked"
        assert await as_app(app_sessionmaker, user, group, chat.event, adapter=True) == "locked"
    assert await as_app(app_sessionmaker, world.eve, world.group, chat.event) == "locked"
    assert await as_app(app_sessionmaker, world.alice, world.group, str(uuid.uuid4())) == "locked"


async def test_an_empty_session_is_locked_not_an_error(
    world: World, enforced: None, db_env: DbEnv, app_sessionmaker: Sm
) -> None:
    chat = await open_chat(world, ("alice", "carol"))
    await buy_media(db_env, world.alice)
    async with app_sessionmaker() as s, s.begin():
        await s.execute(text("SELECT set_config('app.user_id', '', true)"))
        await s.execute(text("SELECT set_config('app.group_id', '', true)"))
        got = (
            await s.execute(text("SELECT media_upload_reason(:e)"), {"e": uid(chat.event["id"])})
        ).scalar()
    assert got == "locked"
    async with app_sessionmaker() as s, s.begin():
        got = (
            await s.execute(text("SELECT media_upload_reason(:e)"), {"e": uid(chat.event["id"])})
        ).scalar()
    assert got == "locked"


async def test_the_application_role_may_call_only_the_session_function(
    world: World, enforced: None, db_env: DbEnv, app_sessionmaker: Sm
) -> None:
    chat = await open_chat(world, ("alice", "carol"))
    params = {"e": uid(chat.event["id"]), "u": uid(world.alice)}
    with pytest.raises(DBAPIError) as excinfo:
        async with tenant_session(
            uid(world.alice), uid(world.group["id"]), sessionmaker=app_sessionmaker
        ) as s:
            await s.execute(text("SELECT media_gate_reason(:e, :u)"), params)
    assert "permission denied for function" in str(excinfo.value)
    rows = await admin_query(
        db_env.admin_url,
        "SELECT p.proname, p.prosecdef, p.proconfig, pg_get_userbyid(p.proowner), "
        "has_function_privilege('opendong_app', p.oid, 'EXECUTE'), "
        "EXISTS (SELECT 1 FROM aclexplode(COALESCE(p.proacl, acldefault('f', p.proowner))) a "
        "WHERE a.grantee = 0) "
        "FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace "
        "WHERE n.nspname = 'public' AND p.proname LIKE 'media\\_%' ORDER BY 1",
    )
    path = ["search_path=pg_catalog, public, pg_temp"]
    assert rows == [
        ("media_gate_reason", True, path, "opendong_owner", False, False),
        ("media_gift_grant", True, path, "opendong_owner", False, False),
        ("media_gift_room", True, path, "opendong_owner", True, False),
        ("media_unlimited", True, path, "opendong_owner", False, False),
        ("media_upload_reason", True, path, "opendong_owner", True, False),
    ]


# ---------------------------------------------------------------- the migration
def test_media_gating_downgrade_then_upgrade(db_env: DbEnv) -> None:
    cfg = alembic_config(db_env.owner_url)
    url = db_env.admin_url

    def names() -> list[tuple]:
        return asyncio.run(
            admin_query(
                url,
                "SELECT p.proname FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace "
                "WHERE n.nspname = 'public' AND p.proname LIKE 'media\\_%' ORDER BY 1",
            )
        )

    everything = [
        ("media_gate_reason",),
        ("media_gift_grant",),
        ("media_gift_room",),
        ("media_unlimited",),
        ("media_upload_reason",),
    ]
    assert names() == everything
    command.downgrade(cfg, "0021_chat_gating_followup")
    assert names() == []
    command.upgrade(cfg, "head")
    assert names() == everything
