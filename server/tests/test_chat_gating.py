"""Chat gating by entitlements (ADR-0011, "Chat rules"; DONG-106; migration 0020), in both states
of the switch: who may post, the reasons, the stored unlock and what ends it, the scope of group
grants, the isolation of tenants and of the application role.

Purchases and grants are written straight into the tables (as the superuser): the billing routes
have their own tests. The switch is the row of ``billing_config`` that the owner CLI flips."""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db import tenant_session
from tests.chat_helpers import Chat, clean_chat, open_chat, world  # noqa: F401
from tests.chat_ws_helpers import Sockets, ref, sub
from tests.conftest import DbEnv, admin_query, set_enforcement, wipe
from tests.events_helpers import World
from tests.groups_helpers import User, error

Sm = async_sessionmaker[AsyncSession]
READ_ONLY = (403, "chat_read_only")


@pytest.fixture(autouse=True)
async def clean_gating(db_env: DbEnv):
    """The unlock rows hold keys to the purchases and the grants, and the downgrade tests that
    run later refuse while a purchase exists."""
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


async def buy_chat(db_env: DbEnv, user: User) -> uuid.UUID:
    ((row_id,),) = await admin_query(
        db_env.admin_url,
        "INSERT INTO billing_purchases (user_id, sku, kind, purchase_token) "
        "VALUES (:u, 'chat_unlock', 'chat', :token) RETURNING id",
        u=uid(user),
        token=f"gating-{uuid.uuid4()}",
    )
    return row_id


async def give(
    db_env: DbEnv,
    *,
    user: User | None = None,
    group: str | None = None,
    until: datetime | None = None,
) -> uuid.UUID:
    ((row_id,),) = await admin_query(
        db_env.admin_url,
        "INSERT INTO entitlement_grants "
        "(kind, user_id, group_id, reason, granted_by, valid_until) "
        "VALUES ('chat', :u, :g, 'team', 'cli', :until) RETURNING id",
        u=uid(user) if user else None,
        g=uid(group) if group else None,
        until=until,
    )
    return row_id


async def seen(chat: Chat, user: User) -> tuple[bool, str | None]:
    """(can_post, read_only_reason) as the state route answers it."""
    r = await chat.state(user)
    assert r.status_code == 200, r.text
    body = r.json()
    return body["can_post"], body["read_only_reason"]


async def unlock_row(db_env: DbEnv, chat: Chat) -> tuple | None:
    """(unlocked_by, purchase_id, grant_id) of the stored unlock, if any."""
    rows = await admin_query(
        db_env.admin_url,
        "SELECT unlocked_by::text, purchase_id, grant_id FROM event_chat_unlocks "
        "WHERE event_id = :e",
        e=uid(chat.event["id"]),
    )
    return rows[0] if rows else None


async def gate(db_env: DbEnv, chat: Chat, user: User) -> str | None:
    ((reason,),) = await admin_query(
        db_env.admin_url,
        "SELECT chat_gate_reason(:e, :u)",
        e=uid(chat.event["id"]),
        u=uid(user),
    )
    return reason


# ---------------------------------------------------------------- the switch is off
async def test_with_enforcement_off_nothing_is_gated_and_nothing_is_stored(
    world: World, db_env: DbEnv
) -> None:
    chat = await open_chat(world, ("alice", "carol"))
    for user in (world.alice, world.carol):
        assert await seen(chat, user) == (True, None)
    members = (await chat.members(world.alice)).json()
    assert [m["can_post"] for m in members] == [True, True]
    await chat.say(world.carol, "free")
    await chat.say(world.alice, "free too")
    assert await unlock_row(db_env, chat) is None
    assert await gate(db_env, chat, world.carol) is None
    # Draft and cancelled keep their reasons.
    draft = await open_chat(world, ("alice",), status="draft")
    assert await seen(draft, world.alice) == (False, "draft")
    cancelled = await open_chat(world, ("alice", "carol"), status="cancelled")
    assert await seen(cancelled, world.carol) == (False, "cancelled")


async def test_turning_enforcement_off_again_opens_every_conversation(
    world: World, enforced: None, db_env: DbEnv
) -> None:
    chat = await open_chat(world, ("alice", "carol"))
    assert await seen(chat, world.carol) == (False, "locked")
    await set_enforcement(db_env.admin_url, False)
    assert await seen(chat, world.carol) == (True, None)
    await chat.say(world.carol, "open again")


# ---------------------------------------------------------------- locked
async def test_locked_for_everyone_while_reading_and_moderating_stay(
    world: World, db_env: DbEnv
) -> None:
    chat = await open_chat(world, ("alice", "carol"))
    before = await chat.say(world.carol, "said while the switch was off")
    await set_enforcement(db_env.admin_url, True)
    try:
        for user in (world.alice, world.carol):  # the organizer too
            assert await seen(chat, user) == (False, "locked")
            assert error(await chat.send(user, "no")) == READ_ONLY
        state = (await chat.state(world.alice)).json()
        assert state["can_moderate"] is True  # unchanged
        members = (await chat.members(world.carol)).json()
        assert [m["can_post"] for m in members] == [False, False]
        assert (await chat.page(world.carol)).status_code == 200  # reading is free
        # An unentitled moderator still deletes (as before).
        assert (await chat.delete(world.alice, before)).status_code == 200
    finally:
        await set_enforcement(db_env.admin_url, False)


async def test_draft_and_cancelled_come_before_locked(world: World, enforced: None) -> None:
    draft = await open_chat(world, ("alice",), status="draft")
    assert await seen(draft, world.alice) == (False, "draft")
    cancelled = await open_chat(world, ("alice", "carol"), status="cancelled")
    for user in (world.alice, world.carol):
        assert await seen(cancelled, user) == (False, "cancelled")


# ---------------------------------------------------------------- unlocked by the organizer
async def test_an_organizer_purchase_unlocks_and_the_first_post_stores_it(
    world: World, enforced: None, db_env: DbEnv
) -> None:
    chat = await open_chat(world, ("alice", "carol"))
    purchase = await buy_chat(db_env, world.alice)
    # Reading answers the same before any write stored the unlock.
    assert await seen(chat, world.alice) == (True, None)
    assert await seen(chat, world.carol) == (False, "not_paid")
    assert await unlock_row(db_env, chat) is None
    assert error(await chat.send(world.carol, "I have not paid")) == READ_ONLY
    await chat.say(world.alice, "hello")
    assert await unlock_row(db_env, chat) == (world.alice.id, purchase, None)
    # The member list says who may post into this conversation, not who has paid: Carol, who is
    # not_paid, looks like Alice there. Her own state is the answer that holds for her.
    members = {m["user_id"]: m["can_post"] for m in (await chat.members(world.alice)).json()}
    assert members == {world.alice.id: True, world.carol.id: True}


async def test_the_member_list_does_not_show_who_has_paid(
    world: World, enforced: None, db_env: DbEnv
) -> None:
    """``can_post`` of the list follows the status and the locked state only. In an unlocked
    conversation a member who has paid and one who has not look the same; the difference is in
    each member's own state. Locked: false for all."""
    chat = await open_chat(world, ("alice", "carol", "dan"))
    for user in (world.alice, world.carol):
        members = (await chat.members(user)).json()
        assert [m["can_post"] for m in members] == [False, False, False]  # locked
    await buy_chat(db_env, world.alice)  # unlocks it
    await buy_chat(db_env, world.dan)  # Dan has paid for himself, Carol has not
    assert await seen(chat, world.dan) == (True, None)
    assert await seen(chat, world.carol) == (False, "not_paid")
    for user in (world.alice, world.carol, world.dan):
        members = {m["user_id"]: m["can_post"] for m in (await chat.members(user)).json()}
        assert members[world.carol.id] == members[world.dan.id] == members[world.alice.id] is True


async def test_the_member_list_of_a_draft_or_cancelled_event_is_false_for_all(
    world: World, enforced: None, db_env: DbEnv
) -> None:
    await buy_chat(db_env, world.alice)
    cancelled = await open_chat(world, ("alice", "carol"), status="cancelled")
    members = (await cancelled.members(world.alice)).json()
    assert [m["can_post"] for m in members] == [False, False]


async def test_a_member_with_an_own_purchase_posts(
    world: World, enforced: None, db_env: DbEnv
) -> None:
    chat = await open_chat(world, ("alice", "carol"))
    await buy_chat(db_env, world.alice)
    assert await seen(chat, world.carol) == (False, "not_paid")
    await buy_chat(db_env, world.carol)
    assert await seen(chat, world.carol) == (True, None)
    await chat.say(world.carol, "paid for myself")


async def test_an_organizer_grant_unlocks_and_is_the_stored_source(
    world: World, enforced: None, db_env: DbEnv
) -> None:
    chat = await open_chat(world, ("alice", "carol"))
    grant = await give(db_env, user=world.alice)
    assert await seen(chat, world.alice) == (True, None)
    await chat.say(world.alice, "by grant")
    assert await unlock_row(db_env, chat) == (world.alice.id, None, grant)


async def test_the_unlock_is_stored_once(world: World, enforced: None, db_env: DbEnv) -> None:
    chat = await open_chat(world, ("alice", "carol"))
    await buy_chat(db_env, world.alice)
    await chat.say(world.alice, "one")
    query = "SELECT unlocked_at FROM event_chat_unlocks"
    first = await admin_query(db_env.admin_url, query)
    await chat.say(world.alice, "two")
    assert await admin_query(db_env.admin_url, query) == first


async def test_a_group_grant_covers_every_member_of_the_group(
    world: World, enforced: None, db_env: DbEnv
) -> None:
    chat = await open_chat(world, ("alice", "carol", "dan"))
    await give(db_env, group=world.group["id"])
    for user in (world.alice, world.carol, world.dan):
        assert await seen(chat, user) == (True, None)
    await chat.say(world.carol, "covered")


# ---------------------------------------------------------------- the unlock outlives the organizer
async def test_the_stored_unlock_survives_the_organizer_being_replaced(
    world: World, enforced: None, db_env: DbEnv
) -> None:
    chat = await open_chat(world, ("alice", "carol", "dan"))
    purchase = await buy_chat(db_env, world.alice)
    await chat.say(world.alice, "unlocks it")
    r = await world.alice.call(
        "PUT", world.url(chat.event, "/organizer"), {"organizer_person_id": world.pid["carol"]}
    )
    assert r.status_code == 204, r.text
    # Carol is the organizer now and holds nothing: the conversation is still unlocked, and she
    # is a reader like Dan. Alice, who unlocked it, still posts.
    assert await seen(chat, world.carol) == (False, "not_paid")
    assert await seen(chat, world.dan) == (False, "not_paid")
    assert await seen(chat, world.alice) == (True, None)
    assert await unlock_row(db_env, chat) == (world.alice.id, purchase, None)
    await chat.say(world.alice, "still here")


async def move_organizer(world: World, chat: Chat, to: str) -> None:
    r = await world.alice.call(
        "PUT", world.url(chat.event, "/organizer"), {"organizer_person_id": world.pid[to]}
    )
    assert r.status_code == 204, r.text


# ---------------------------------------------------------------- stored at the change
async def test_the_unlock_is_stored_when_the_role_moves_before_any_post(
    world: World, enforced: None, db_env: DbEnv
) -> None:
    """The organizer bought the module and hands the role to a member who holds nothing, before
    anyone posted: the unlock is stored by the change, so the conversation stays unlocked for
    everyone (it used to lock, because nothing had been stored yet)."""
    chat = await open_chat(world, ("alice", "carol", "dan"))
    purchase = await buy_chat(db_env, world.alice)
    assert await unlock_row(db_env, chat) is None  # nothing before the change
    await move_organizer(world, chat, "carol")
    assert await unlock_row(db_env, chat) == (world.alice.id, purchase, None)
    assert await seen(chat, world.alice) == (True, None)
    for user in (world.carol, world.dan):  # the new organizer holds nothing: a reader like Dan
        assert await seen(chat, user) == (False, "not_paid")
    members = {m["user_id"]: m["can_post"] for m in (await chat.members(world.dan)).json()}
    assert set(members.values()) == {True}  # unlocked for everyone
    await chat.say(world.alice, "still unlocked")
    # The new organizer buys: the stored row is kept, and they post.
    await buy_chat(db_env, world.carol)
    assert await seen(chat, world.carol) == (True, None)
    assert (await unlock_row(db_env, chat))[0] == world.alice.id


async def test_a_grant_of_the_outgoing_organizer_is_stored_at_the_change(
    world: World, enforced: None, db_env: DbEnv
) -> None:
    chat = await open_chat(world, ("alice", "carol"))
    grant = await give(db_env, user=world.alice)
    await move_organizer(world, chat, "carol")
    assert await unlock_row(db_env, chat) == (world.alice.id, None, grant)
    assert await seen(chat, world.carol) == (False, "not_paid")


async def test_no_entitlement_at_the_change_stays_locked_and_stores_nothing(
    world: World, enforced: None, db_env: DbEnv
) -> None:
    chat = await open_chat(world, ("alice", "carol"))
    await move_organizer(world, chat, "carol")
    assert await unlock_row(db_env, chat) is None
    for user in (world.alice, world.carol):
        assert await seen(chat, user) == (False, "locked")
    # What the new organizer buys later unlocks it (and the first post stores it).
    await buy_chat(db_env, world.carol)
    assert await seen(chat, world.carol) == (True, None)
    assert await seen(chat, world.alice) == (False, "not_paid")


async def test_a_valid_row_is_kept_and_an_invalid_one_replaced_at_the_change(
    world: World, enforced: None, db_env: DbEnv
) -> None:
    chat = await open_chat(world, ("alice", "carol", "dan"))
    first = await buy_chat(db_env, world.alice)
    await chat.say(world.alice, "unlocks it")
    await buy_chat(db_env, world.alice)  # a second purchase does not replace a valid row
    await move_organizer(world, chat, "carol")
    assert await unlock_row(db_env, chat) == (world.alice.id, first, None)
    # Refunded, and the organizer (Carol now) hands the role to Dan holding a purchase of their
    # own: the change stores the outgoing organizer's entitlement, replacing the invalid row.
    await admin_query(
        db_env.admin_url,
        "UPDATE billing_purchases SET state = 'refunded' WHERE id = :p",
        p=first,
    )
    second = await buy_chat(db_env, world.carol)
    r = await world.carol.call(
        "PUT", world.url(chat.event, "/organizer"), {"organizer_person_id": world.pid["dan"]}
    )
    assert r.status_code == 204, r.text
    assert await unlock_row(db_env, chat) == (world.carol.id, second, None)


async def test_nothing_is_stored_at_the_change_when_enforcement_is_off(
    world: World, db_env: DbEnv
) -> None:
    chat = await open_chat(world, ("alice", "carol"))
    await buy_chat(db_env, world.alice)
    await give(db_env, group=world.group["id"])
    await move_organizer(world, chat, "carol")
    assert (await world.carol.leave(world.group)).status_code in (200, 204)  # the new one leaves
    assert await unlock_row(db_env, chat) is None
    assert await admin_query(db_env.admin_url, "SELECT count(*) FROM event_chat_unlocks") == [(0,)]


async def test_a_refund_after_the_move_locks_it_again(
    world: World, enforced: None, db_env: DbEnv
) -> None:
    chat = await open_chat(world, ("alice", "carol"))
    purchase = await buy_chat(db_env, world.alice)
    await move_organizer(world, chat, "carol")
    assert await seen(chat, world.alice) == (True, None)
    await admin_query(
        db_env.admin_url,
        "UPDATE billing_purchases SET state = 'refunded' WHERE id = :p",
        p=purchase,
    )
    for user in (world.alice, world.carol):
        assert await seen(chat, user) == (False, "locked")
    assert error(await chat.send(world.alice, "refunded")) == READ_ONLY


async def test_a_member_who_has_not_paid_still_cannot_post_after_the_move(
    world: World, enforced: None, db_env: DbEnv
) -> None:
    chat = await open_chat(world, ("alice", "carol", "dan"))
    await buy_chat(db_env, world.alice)
    await move_organizer(world, chat, "carol")
    assert error(await chat.send(world.dan, "no")) == READ_ONLY
    assert error(await chat.send(world.carol, "no")) == READ_ONLY  # the organizer too
    await chat.say(world.alice, "yes")


async def test_the_unlock_is_stored_when_the_organizer_leaves_before_any_post(
    world: World, enforced: None, db_env: DbEnv
) -> None:
    chat = Chat(world, await world.event(world.dan, ("dan", "carol")))
    purchase = await buy_chat(db_env, world.dan)
    assert await unlock_row(db_env, chat) is None
    assert (await world.dan.leave(world.group)).status_code in (200, 204)
    assert await unlock_row(db_env, chat) == (world.dan.id, purchase, None)
    assert await gate(db_env, chat, world.carol) == "not_paid"  # not locked
    await buy_chat(db_env, world.carol)
    await chat.say(world.carol, "still here")


async def test_a_group_grant_that_covered_the_organizer_is_stored_when_they_leave(
    world: World, enforced: None, db_env: DbEnv
) -> None:
    chat = Chat(world, await world.event(world.dan, ("dan", "carol")))
    grant = await give(db_env, group=world.group["id"])
    assert (await world.dan.leave(world.group)).status_code in (200, 204)
    assert await unlock_row(db_env, chat) == (world.dan.id, None, grant)


async def test_an_organizer_who_leaves_without_an_entitlement_leaves_it_locked(
    world: World, enforced: None, db_env: DbEnv
) -> None:
    chat = Chat(world, await world.event(world.dan, ("dan", "carol")))
    assert (await world.dan.leave(world.group)).status_code in (200, 204)
    assert await unlock_row(db_env, chat) is None
    assert await gate(db_env, chat, world.carol) == "locked"


async def test_leaving_stores_nothing_for_a_cancelled_event_or_an_event_of_somebody_else(
    world: World, enforced: None, db_env: DbEnv
) -> None:
    cancelled = Chat(world, await world.event(world.dan, ("dan", "carol"), status="cancelled"))
    scheduled = Chat(world, await world.event(world.dan, ("dan", "carol")))
    others = await open_chat(world, ("alice", "carol"))
    await buy_chat(db_env, world.dan)
    await buy_chat(db_env, world.alice)
    assert (await world.dan.leave(world.group)).status_code in (200, 204)
    assert await unlock_row(db_env, scheduled) is not None
    assert await unlock_row(db_env, cancelled) is None
    assert await unlock_row(db_env, others) is None  # Alice organizes it and did not leave


async def test_the_stored_unlock_survives_the_organizer_leaving_the_group(
    world: World, enforced: None, db_env: DbEnv
) -> None:
    chat = Chat(world, await world.event(world.dan, ("dan", "carol")))
    purchase = await buy_chat(db_env, world.dan)
    await chat.say(world.dan, "unlocks it")
    assert (await world.dan.leave(world.group)).status_code in (200, 204)
    assert await unlock_row(db_env, chat) == (world.dan.id, purchase, None)
    ((valid,),) = await admin_query(
        db_env.admin_url, "SELECT chat_unlock_valid(:e)", e=uid(chat.event["id"])
    )
    assert str(valid) == world.dan.id
    assert await gate(db_env, chat, world.carol) == "not_paid"  # unlocked, not locked


# ---------------------------------------------------------------- what locks it again
async def test_a_refund_of_the_unlocking_purchase_locks_it_and_a_new_one_unlocks_it(
    world: World, enforced: None, db_env: DbEnv
) -> None:
    chat = await open_chat(world, ("alice", "carol"))
    purchase = await buy_chat(db_env, world.alice)
    await chat.say(world.alice, "unlocks it")
    await admin_query(
        db_env.admin_url,
        "UPDATE billing_purchases SET state = 'refunded' WHERE id = :p",
        p=purchase,
    )
    for user in (world.alice, world.carol):
        assert await seen(chat, user) == (False, "locked")
    assert error(await chat.send(world.alice, "refunded")) == READ_ONLY
    second = await buy_chat(db_env, world.alice)
    assert await seen(chat, world.alice) == (True, None)
    await chat.say(world.alice, "unlocked again")
    assert await unlock_row(db_env, chat) == (world.alice.id, second, None)  # replaced


REVOKE = "UPDATE entitlement_grants SET revoked_at = now() WHERE id = :g"
EXPIRE = "UPDATE entitlement_grants SET valid_until = now() - interval '1 second' WHERE id = :g"


@pytest.mark.parametrize("ending", [REVOKE, EXPIRE], ids=["revoked", "expired"])
async def test_a_revoked_or_expired_grant_locks_it_again(
    world: World, enforced: None, db_env: DbEnv, ending: str
) -> None:
    chat = await open_chat(world, ("alice", "carol"))
    grant = await give(db_env, user=world.alice, until=datetime.now(UTC) + timedelta(days=1))
    await chat.say(world.alice, "unlocks it")
    assert await unlock_row(db_env, chat) == (world.alice.id, None, grant)
    await admin_query(db_env.admin_url, ending, g=grant)
    assert await seen(chat, world.alice) == (False, "locked")
    assert await seen(chat, world.carol) == (False, "locked")


async def test_deleting_the_account_that_holds_the_source_releases_it_and_locks_again(
    world: World, enforced: None, db_env: DbEnv
) -> None:
    """The deletion releases the purchase (0019) and the unlock goes with it: no crash, and no
    conversation stays unlocked by a purchase that no longer exists."""
    chat = Chat(world, await world.event(world.dan, ("dan", "carol")))
    await buy_chat(db_env, world.dan)
    await chat.say(world.dan, "unlocks it")
    assert await unlock_row(db_env, chat) is not None
    await admin_query(
        db_env.admin_url, "UPDATE users SET deleted_at = now() WHERE id = :u", u=uid(world.dan)
    )
    assert await unlock_row(db_env, chat) is None
    assert await admin_query(db_env.admin_url, "SELECT count(*) FROM billing_purchases") == [(0,)]
    assert await gate(db_env, chat, world.carol) == "locked"


async def test_a_deleted_account_is_never_entitled(
    world: World, enforced: None, db_env: DbEnv
) -> None:
    assert (await world.carol.delete_account(confirm_balance=True)).status_code == 204
    await buy_chat(db_env, world.carol)
    await give(db_env, user=world.carol)
    await give(db_env, group=world.group["id"])
    for sql in (
        "SELECT entitlement_active_in(:u, 'chat', :g)",
        "SELECT entitlement_active(:u, 'chat')",
    ):
        rows = await admin_query(
            db_env.admin_url, sql, u=uid(world.carol), g=uid(world.group["id"])
        )
        assert rows == [(False,)], sql


# ---------------------------------------------------------------- the scope of group grants
async def test_a_group_grant_counts_only_inside_its_own_group(
    world: World, enforced: None, db_env: DbEnv
) -> None:
    # Alice is a member of group A and, now, of Eve's group B.
    await world.alice.join(world.eve, world.other)
    chat = await open_chat(world, ("alice", "carol"))
    await give(db_env, group=world.other["id"])  # a grant of group B
    assert await seen(chat, world.alice) == (False, "locked")
    # The billing views are unchanged: entitlement_active still counts it everywhere.
    rows = await admin_query(
        db_env.admin_url,
        "SELECT entitlement_active(:u, 'chat'), entitlement_active_in(:u, 'chat', :a), "
        "entitlement_active_in(:u, 'chat', :b)",
        u=uid(world.alice),
        a=uid(world.group["id"]),
        b=uid(world.other["id"]),
    )
    assert rows == [(True, False, True)]
    await give(db_env, group=world.group["id"])  # a grant of group A
    assert await seen(chat, world.alice) == (True, None)


async def test_a_group_grant_needs_an_active_member(
    world: World, enforced: None, db_env: DbEnv
) -> None:
    chat = await open_chat(world, ("alice", "carol", "dan"))
    await give(db_env, group=world.group["id"])
    await chat.say(world.alice, "unlocks it")
    assert await seen(chat, world.carol) == (True, None)
    assert (await world.carol.leave(world.group)).status_code in (200, 204)
    rows = await admin_query(
        db_env.admin_url,
        "SELECT entitlement_active_in(:u, 'chat', :g)",
        u=uid(world.carol),
        g=uid(world.group["id"]),
    )
    assert rows == [(False,)]


# ---------------------------------------------------------------- tenants and the application role
async def test_another_group_cannot_provoke_or_read_an_unlock(
    world: World, enforced: None, db_env: DbEnv, app_sessionmaker: Sm
) -> None:
    chat = await open_chat(world, ("alice", "carol"))
    await buy_chat(db_env, world.alice)
    event = uid(chat.event["id"])

    async def ask(user: User, group: dict, sql: str) -> list[tuple]:
        async with tenant_session(uid(user), uid(group["id"]), sessionmaker=app_sessionmaker) as s:
            return [tuple(row) for row in (await s.execute(text(sql), {"e": event})).all()]

    # Eve (group B) and Alice with the wrong tenant see nothing and store nothing.
    for user, group in ((world.eve, world.other), (world.alice, world.other)):
        assert await ask(user, group, "SELECT chat_unlock_event(:e)") == [(False,)]
        assert await ask(user, group, "SELECT * FROM chat_access('event', :e)") == [
            (False, False, False, None)
        ]
    assert await unlock_row(db_env, chat) is None
    # Alice in her own group stores it.
    assert await ask(world.alice, world.group, "SELECT chat_unlock_event(:e)") == [(True,)]
    assert await unlock_row(db_env, chat) is not None
    # Carol, who has not paid, reads the answer that the stored unlock gives.
    assert await ask(world.carol, world.group, "SELECT * FROM chat_access('event', :e)") == [
        (True, False, False, "not_paid")
    ]
    assert await ask(world.eve, world.other, "SELECT * FROM chat_access('event', :e)") == [
        (False, False, False, None)
    ]


async def test_the_application_role_reaches_neither_table_and_only_two_functions(
    world: World, enforced: None, db_env: DbEnv, app_sessionmaker: Sm
) -> None:
    chat = await open_chat(world, ("alice", "carol"))
    await buy_chat(db_env, world.alice)
    await chat.say(world.alice, "unlocks it")
    params = {"e": uid(chat.event["id"]), "u": uid(world.alice), "g": uid(world.group["id"])}
    alice, group = uid(world.alice), uid(world.group["id"])

    async def refused(sql: str) -> str:
        with pytest.raises(DBAPIError) as excinfo:
            async with tenant_session(alice, group, sessionmaker=app_sessionmaker) as s:
                await s.execute(text(sql), params)
        return str(excinfo.value)

    for table, column in (("event_chat_unlocks", "unlocked_at"), ("billing_config", "enforced")):
        for sql in (
            f"SELECT * FROM {table}",  # noqa: S608  # nosec B608
            f"INSERT INTO {table} DEFAULT VALUES",  # noqa: S608  # nosec B608
            f"UPDATE {table} SET {column} = {column}",  # noqa: S608  # nosec B608
            f"DELETE FROM {table}",  # noqa: S608  # nosec B608
            f"TRUNCATE {table}",
        ):
            assert "permission denied" in await refused(sql), sql
    for sql in (
        "SELECT entitlement_active_in(:u, 'chat', :g)",
        "SELECT chat_unlock_valid(:e)",
        "SELECT chat_gate_reason(:e, :u)",
    ):
        assert "permission denied for function" in await refused(sql), sql
    async with tenant_session(alice, group, sessionmaker=app_sessionmaker) as s:
        rows = (await s.execute(text("SELECT billing_enforced()"))).all()
    assert [tuple(r) for r in rows] == [(True,)]
    # The row is still what the owner wrote.
    assert await admin_query(db_env.admin_url, "SELECT enforced FROM billing_config") == [(True,)]


# ---------------------------------------------------------------- the gateway
@pytest.fixture
async def sockets(world: World):
    opened = Sockets(world.alice.api)
    yield opened
    await opened.close_all()


async def test_the_socket_carries_the_reason_and_refuses_typing_in_a_locked_conversation(
    world: World, enforced: None, db_env: DbEnv, sockets: Sockets
) -> None:
    chat = await open_chat(world, ("alice", "carol"))
    a, c = await sockets.connect(world.alice), await sockets.connect(world.carol)
    ack = await sub(a, chat)
    assert ack["can_post"] is False and ack["read_only_reason"] == "locked"
    await a.send({"t": "typing", **ref(chat)})
    assert await a.recv() == {"t": "error", "id": None, "code": "chat_read_only"}
    # Unlocked by the organizer's purchase: the organizer posts, the member is a reader.
    await buy_chat(db_env, world.alice)
    ack = await sub(a, chat, "2")
    assert (ack["can_post"], ack["read_only_reason"]) == (True, None)
    ack = await sub(c, chat)
    assert (ack["can_post"], ack["read_only_reason"]) == (False, "not_paid")
    await c.send({"t": "typing", **ref(chat)})
    assert await c.recv() == {"t": "error", "id": None, "code": "chat_read_only"}
    assert await world.alice.api.redis.keys("od:chat:typing:*") == []  # never set
