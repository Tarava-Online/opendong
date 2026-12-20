"""Gift codes (ADR-0011, "Gift codes"; migration 0024): who may use a code and how often, what the
gift opens and when it ends, the limits of its photos, the isolation of tenants and of the
application role, the operator commands and the migration."""

import asyncio
import io
import uuid
from datetime import UTC, date, datetime, timedelta

import httpx
import pytest
from alembic import command
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.billing import cli
from app.billing.gifts import fold_code
from app.db import tenant_session
from tests.chat_helpers import Chat, clean_chat, open_chat, world  # noqa: F401
from tests.conftest import DbEnv, admin_query, alembic_config, set_enforcement, wipe
from tests.events_helpers import World, day
from tests.expenses_helpers import jpeg
from tests.groups_helpers import UNKNOWN, User, error
from tests.test_chat_gating import buy_chat, move_organizer
from tests.test_event_files import listed, remove, share, store, upload
from tests.test_media_gating import buy_media, give
from tests.test_migrations import _schema

Sm = async_sessionmaker[AsyncSession]
CODE = "yalda"
MIB = 1024 * 1024
NOT_FOUND = (404, "not_found")
INVALID = (404, "invalid_gift_code")
NOT_PAID = (403, "media_not_paid")
READ_ONLY = (403, "chat_read_only")


@pytest.fixture(autouse=True)
async def clean_gifts(db_env: DbEnv):
    yield
    await set_enforcement(db_env.admin_url, False)
    await wipe(
        db_env.admin_url,
        "TRUNCATE gift_redemptions, gift_codes, event_chat_unlocks, event_files, "
        "billing_purchase_tokens, billing_purchases, entitlement_grants",
    )


@pytest.fixture
async def enforced(world: World, db_env: DbEnv):  # noqa: F811
    """Enforcement on. It needs ``world``: every API fixture starts the switch off."""
    await set_enforcement(db_env.admin_url, True)


def uid(user: User | dict) -> uuid.UUID:
    return uuid.UUID(user["id"] if isinstance(user, dict) else user.id)


async def verify(db_env: DbEnv, *users: User) -> None:
    """A confirmed email address, without the mail round trip."""
    for user in users:
        await admin_query(
            db_env.admin_url,
            "UPDATE users SET email = :mail, email_verified_at = now() WHERE id = :u",
            mail=f"{user.id}@example.org",
            u=uid(user),
        )


async def make_code(
    db_env: DbEnv,
    code: str = CODE,
    *,
    days: int = 30,
    groups: int = 50,
    photos: int = 20,
    size: int = 30 * MIB,
    until: timedelta = timedelta(days=10),
) -> None:
    await admin_query(
        db_env.admin_url,
        "INSERT INTO gift_codes (code, valid_days, max_groups, max_photos, max_bytes, "
        "redeem_until, created_by) VALUES (:c, :d, :g, :p, :b, :u, 'test')",
        c=code,
        d=days,
        g=groups,
        p=photos,
        b=size,
        u=datetime.now(UTC) + until,
    )


def gift_url(group: dict) -> str:
    return f"/v1/groups/{group['id']}/gift"


async def redeem(user: User, group: dict, code: str = CODE) -> httpx.Response:
    return await user.post(gift_url(group), {"code": code})


async def state(user: User, group: dict) -> dict:
    r = await user.get(gift_url(group))
    assert r.status_code == 200, r.text
    return r.json()


async def start(db_env: DbEnv, user: User, group: dict, **code: object) -> dict:
    """A code and a running gift of ``group``. ``user`` has no email address: none is needed."""
    await make_code(db_env, **code)
    r = await redeem(user, group)
    assert r.status_code == 201, r.text
    return r.json()


async def end_gifts(db_env: DbEnv) -> None:
    await admin_query(
        db_env.admin_url, "UPDATE entitlement_grants SET valid_until = now() - interval '1 second'"
    )


async def uses(db_env: DbEnv) -> int:
    ((count,),) = await admin_query(db_env.admin_url, "SELECT count(*) FROM gift_redemptions")
    ((grants,),) = await admin_query(db_env.admin_url, "SELECT count(*) FROM entitlement_grants")
    assert grants == 2 * count  # nothing half done
    return count


# ---------------------------------------------------------------- the code
@pytest.mark.parametrize(
    ("raw", "folded"),
    [
        ("Yalda", "yalda"),
        ("  YAL DA\n", "yalda"),
        ("ＹＡＬＤＡ", "yalda"),
        ("یلدا۱۴۰۵", "یلدا1405"),
        ("يلدا١٤٠٥", "یلدا1405"),  # Arabic yeh and digits
        ("یلدا‌۱۴۰۵‏", "یلدا1405"),  # zero-width non-joiner and a direction mark
        ("كتاب", "کتاب"),
        ("gift-2026_a", "gift-2026_a"),
        ("abc", None),
        ("a" * 32, "a" * 32),
        ("a" * 33, None),
        ("a'; --b", None),
        ("\x00\x00\x00\x00", None),
        ("", None),
    ],
)
def test_folding(raw: str, folded: str | None) -> None:
    assert fold_code(raw) == folded
    if folded is not None:
        assert fold_code(folded) == folded


# ---------------------------------------------------------------- using a code
@pytest.mark.usefixtures("enforced")
async def test_a_member_starts_a_gift_for_the_whole_group(
    db_env: DbEnv,
    world: World,  # noqa: F811
) -> None:
    await verify(db_env, world.carol)
    assert await state(world.carol, world.group) == {"can_redeem": False, "gift": None}
    await make_code(db_env)
    assert await state(world.carol, world.group) == {"can_redeem": True, "gift": None}
    r = await redeem(world.carol, world.group, " YALDA ")  # a plain member, folded
    assert r.status_code == 201, r.text
    body = r.json()
    until = datetime.fromisoformat(body["gift"].pop("valid_until"))
    assert timedelta(days=29, hours=23) < until - datetime.now(UTC) <= timedelta(days=30)
    assert body == {
        "can_redeem": False,
        "gift": {
            "active": True,
            "photos_max": 20,
            "photos_used": 0,
            "bytes_max": 30 * MIB,
            "bytes_used": 0,
        },
    }
    assert (await state(world.bob, world.group))["gift"]["active"] is True
    rows = await admin_query(
        db_env.admin_url,
        "SELECT kind, user_id, group_id, max_photos, max_bytes, "
        "valid_until = max(valid_until) OVER () FROM entitlement_grants ORDER BY kind",
    )
    assert rows == [
        ("chat", None, uid(world.group), None, None, True),
        ("media", None, uid(world.group), 20, 30 * MIB, True),
    ]


@pytest.mark.usefixtures("enforced")
async def test_a_gift_is_not_shown_as_a_purchase(
    db_env: DbEnv,
    world: World,  # noqa: F811
) -> None:
    """Who may use the gift of the group can still buy: the purchase screen offers nothing to an
    account that already holds it."""
    await start(db_env, world.alice, world.group)
    for user in (world.alice, world.bob):
        r = await user.get("/v1/billing/entitlements")
        assert r.status_code == 200, r.text
        assert (r.json()["chat"]["active"], r.json()["media"]["active"]) == (False, False)
    # A grant of the operator still counts.
    await give(db_env, group=world.group["id"])
    r = await world.bob.get("/v1/billing/entitlements")
    assert (r.json()["chat"]["active"], r.json()["media"]["active"]) == (False, True)


@pytest.mark.usefixtures("enforced")
async def test_a_replay_answers_200_and_changes_nothing(
    db_env: DbEnv,
    world: World,  # noqa: F811
) -> None:
    first = await start(db_env, world.alice, world.group)
    r = await redeem(world.alice, world.group)
    assert (r.status_code, r.json()) == (200, first)
    assert await uses(db_env) == 1
    # A revoked gift does not come back.
    await admin_query(db_env.admin_url, "UPDATE entitlement_grants SET revoked_at = now()")
    assert error(await redeem(world.alice, world.group)) == (409, "gift_group_used")
    assert (await state(world.alice, world.group))["gift"] is None


async def emails(db_env: DbEnv) -> list[tuple]:
    return await admin_query(
        db_env.admin_url, "SELECT email, email_verified_at FROM users WHERE email IS NOT NULL"
    )


@pytest.mark.usefixtures("enforced")
async def test_an_account_without_email_starts_a_gift(
    db_env: DbEnv,
    world: World,  # noqa: F811
) -> None:
    """No email address and none verified, anywhere: the code works all the same."""
    assert await emails(db_env) == []
    await make_code(db_env)
    assert (await state(world.alice, world.group))["can_redeem"] is True  # (e)
    r = await redeem(world.alice, world.group)
    assert r.status_code == 201, r.text  # (a)
    assert r.json()["gift"]["active"] is True
    assert await uses(db_env) == 1
    rows = await admin_query(
        db_env.admin_url, "SELECT kind, group_id, max_photos FROM entitlement_grants ORDER BY kind"
    )
    assert rows == [("chat", uid(world.group), None), ("media", uid(world.group), 20)]
    assert (await state(world.bob, world.group))["gift"]["active"] is True
    assert await emails(db_env) == []


@pytest.mark.usefixtures("enforced")
async def test_an_unverified_address_does_not_matter_either(
    db_env: DbEnv,
    world: World,  # noqa: F811
) -> None:
    await admin_query(
        db_env.admin_url,
        "UPDATE users SET email = 'pending@example.org', email_verified_at = NULL WHERE id = :u",
        u=uid(world.alice),
    )
    await make_code(db_env)
    assert (await state(world.alice, world.group))["can_redeem"] is True
    assert (await redeem(world.alice, world.group)).status_code == 201


@pytest.mark.usefixtures("enforced")
async def test_unknown_stopped_and_expired_codes_answer_the_same(
    db_env: DbEnv,
    world: World,  # noqa: F811
) -> None:
    await verify(db_env, world.alice)
    await make_code(db_env, "stopped")
    await make_code(db_env, "late", until=timedelta(seconds=-1))
    await admin_query(
        db_env.admin_url, "UPDATE gift_codes SET stopped_at = now() WHERE code = 'stopped'"
    )
    for code in ("unknown", "stopped", "late", "x", "a' OR 1=1"):
        assert error(await redeem(world.alice, world.group, code)) == INVALID, code
    assert (await state(world.alice, world.group))["can_redeem"] is False
    assert await uses(db_env) == 0


@pytest.mark.usefixtures("enforced")
async def test_once_per_account_and_once_per_group(
    db_env: DbEnv,
    world: World,  # noqa: F811
) -> None:
    await start(db_env, world.alice, world.group)
    second = await world.alice.create_group("Second")
    assert error(await redeem(world.alice, second)) == (409, "gift_account_used")  # (c)
    assert error(await redeem(world.bob, world.group)) == (409, "gift_group_used")  # (b)
    # Also after the gift ended.
    await end_gifts(db_env)
    assert error(await redeem(world.alice, second)) == (409, "gift_account_used")
    assert error(await redeem(world.bob, world.group)) == (409, "gift_group_used")
    assert await uses(db_env) == 1


@pytest.mark.usefixtures("enforced")
async def test_a_shared_address_no_longer_links_accounts(
    db_env: DbEnv,
    world: World,  # noqa: F811
) -> None:
    """The address is not looked at any more: the limits are per account, per group and the
    number of groups of the code."""
    await start(db_env, world.alice, world.group)
    for user in (world.alice, world.eve):
        await admin_query(
            db_env.admin_url,
            "UPDATE users SET email = 'one@example.org', email_verified_at = now() WHERE id = :u",
            u=uid(user),
        )
    assert (await redeem(world.eve, world.other)).status_code == 201
    assert await uses(db_env) == 2


@pytest.mark.usefixtures("enforced")
async def test_the_number_of_groups_still_limits_a_code(
    db_env: DbEnv,
    world: World,  # noqa: F811
) -> None:
    await make_code(db_env, groups=1)  # (d)
    assert (await redeem(world.alice, world.group)).status_code == 201
    assert error(await redeem(world.eve, world.other)) == (409, "gift_used_up")
    assert await uses(db_env) == 1


@pytest.mark.usefixtures("enforced")
async def test_two_codes_at_once_start_one_gift(
    db_env: DbEnv,
    world: World,  # noqa: F811
) -> None:
    await make_code(db_env)
    await make_code(db_env, "nowruz")
    await verify(db_env, world.bob, world.carol)
    answers = await asyncio.gather(
        redeem(world.bob, world.group), redeem(world.carol, world.group, "nowruz")
    )
    assert sorted(r.status_code for r in answers) == [201, 409]
    assert [error(r) for r in answers if r.status_code == 409] == [(409, "gift_active")]
    assert await uses(db_env) == 1


@pytest.mark.usefixtures("enforced")
async def test_another_code_waits_for_the_end_of_the_running_gift(
    db_env: DbEnv,
    world: World,  # noqa: F811
) -> None:
    await start(db_env, world.alice, world.group)
    await make_code(db_env, "nowruz", photos=5)
    await verify(db_env, world.bob)
    assert error(await redeem(world.bob, world.group, "nowruz")) == (409, "gift_active")
    await end_gifts(db_env)
    r = await redeem(world.bob, world.group, "nowruz")
    assert (r.status_code, r.json()["gift"]["photos_max"]) == (201, 5)


@pytest.mark.usefixtures("enforced")
async def test_the_last_place_goes_to_one_of_many_concurrent_calls(
    db_env: DbEnv,
    world: World,  # noqa: F811
) -> None:
    await make_code(db_env, groups=2)
    users = (world.alice, world.bob, world.carol, world.dan, world.eve)
    await verify(db_env, *users)
    groups = [await user.create_group("Own") for user in users]
    answers = await asyncio.gather(
        *(redeem(user, group) for user, group in zip(users, groups, strict=True))
    )
    assert sorted(r.status_code for r in answers) == [201, 201, 409, 409, 409]
    assert {error(r) for r in answers if r.status_code == 409} == {(409, "gift_used_up")}
    assert await uses(db_env) == 2
    assert (await state(world.eve, world.other))["can_redeem"] is False


@pytest.mark.usefixtures("enforced")
async def test_concurrent_calls_of_one_account_or_one_group_start_one_gift(
    db_env: DbEnv,
    world: World,  # noqa: F811
) -> None:
    await make_code(db_env)
    await verify(db_env, world.alice, world.bob, world.carol, world.dan)
    own = [await world.alice.create_group(f"G{i}") for i in range(3)]
    answers = await asyncio.gather(*(redeem(world.alice, group) for group in own))
    assert sorted(r.status_code for r in answers) == [201, 409, 409]
    assert await uses(db_env) == 1
    answers = await asyncio.gather(
        *(redeem(user, world.group) for user in (world.bob, world.carol, world.dan))
    )
    assert sorted(r.status_code for r in answers) == [201, 409, 409]
    assert await uses(db_env) == 2


@pytest.mark.usefixtures("enforced")
async def test_a_use_still_counts_after_the_account_is_deleted(
    db_env: DbEnv,
    world: World,  # noqa: F811
) -> None:
    await start(db_env, world.eve, world.other, groups=1)
    assert (await world.eve.delete_account()).status_code == 204
    await verify(db_env, world.alice)
    assert error(await redeem(world.alice, world.group)) == (409, "gift_used_up")


# ---------------------------------------------------------------- tenants and the role
@pytest.mark.usefixtures("enforced")
async def test_a_member_of_another_group_sees_and_starts_nothing(
    db_env: DbEnv,
    world: World,  # noqa: F811
) -> None:
    await verify(db_env, world.eve)
    await make_code(db_env)
    for group in (world.group, {"id": UNKNOWN}):
        assert error(await world.eve.get(gift_url(group))) == NOT_FOUND
        assert error(await redeem(world.eve, group)) == NOT_FOUND
    r = await world.alice.api.client.get(gift_url(world.group))
    assert r.status_code == 401
    assert await uses(db_env) == 0


@pytest.mark.usefixtures("enforced")
async def test_a_former_member_is_a_stranger(db_env: DbEnv, world: World) -> None:  # noqa: F811
    await verify(db_env, world.carol)
    await make_code(db_env)
    assert (await world.carol.leave(world.group)).status_code == 204
    assert error(await world.carol.get(gift_url(world.group))) == NOT_FOUND
    assert error(await redeem(world.carol, world.group)) == NOT_FOUND


@pytest.mark.usefixtures("enforced")
async def test_the_gift_of_one_group_gives_nothing_in_another(
    db_env: DbEnv,
    world: World,  # noqa: F811
) -> None:
    second = await world.alice.create_group("Second")
    await start(db_env, world.alice, world.group)
    assert (await state(world.alice, second))["gift"] is None
    base = f"/v1/groups/{second['id']}/events"
    event = (await world.alice.post(base, {"name": "Other", "start_date": day()})).json()
    assert (await world.alice.post(f"{base}/{event['id']}/publish")).status_code == 200
    r = await upload(world.alice, world, event, jpeg(), name="a.jpg", group=second["id"])
    assert r.status_code == 403, r.text
    chat = f"/v1/groups/{second['id']}/chats/event/{event['id']}/messages"
    r = await world.alice.post(chat, {"client_msg_id": str(uuid.uuid4()), "body": "hi"})
    assert error(r) == READ_ONLY


@pytest.mark.usefixtures("enforced")
async def test_a_second_tenant_cannot_see_or_use_the_grants_of_the_first(
    db_env: DbEnv,
    world: World,  # noqa: F811
    app_sessionmaker: Sm,
) -> None:
    """Nobody here has an email address. The gift of ``world.group`` belongs to it alone."""
    await start(db_env, world.alice, world.group)
    # eve, of the other group, sees no gift there and may start her own.
    assert await state(world.eve, world.other) == {"can_redeem": True, "gift": None}
    assert error(await world.eve.get(gift_url(world.group))) == NOT_FOUND
    # Her group is not open by the gift of the first one.
    room = await call(
        app_sessionmaker, world.eve.id, world.other["id"], "SELECT * FROM media_gift_room()"
    )
    assert room == [(False, False)]
    # With her ids in the session but the group of the first, the database answers nothing.
    for sql in ("SELECT * FROM gift_state()", "SELECT * FROM media_gift_room()"):
        rows = await call(app_sessionmaker, world.eve.id, world.group["id"], sql)
        assert rows in ([], [(False, False)]), sql
    assert error(await redeem(world.eve, world.group)) == NOT_FOUND
    granted = await admin_query(
        db_env.admin_url,
        "SELECT DISTINCT group_id FROM entitlement_grants WHERE max_photos IS NOT NULL "
        "OR kind = 'chat'",
    )
    assert granted == [(uid(world.group),)]
    # Her own start leaves the first group's grants alone.
    assert (await redeem(world.eve, world.other)).status_code == 201
    assert await uses(db_env) == 2


async def call(sm: Sm, user: str, group: str, sql: str, **params: object) -> list[tuple]:
    """``sql`` as the application role with raw settings (also empty ones)."""
    async with sm() as s, s.begin():
        await s.execute(
            text(
                "SELECT set_config('app.user_id', :u, true), set_config('app.group_id', :g, true)"
            ),
            {"u": user, "g": group},
        )
        return [tuple(r) for r in (await s.execute(text(sql), params)).all()]


@pytest.mark.usefixtures("enforced")
async def test_the_database_judges_the_caller_below_the_service(
    db_env: DbEnv,
    world: World,  # noqa: F811
    app_sessionmaker: Sm,
) -> None:
    await start(db_env, world.alice, world.group)
    a, b = world.group["id"], world.other["id"]
    strangers = [(world.eve.id, a), (world.alice.id, b), ("", ""), ("", a), (world.eve.id, "")]
    for user, group in strangers:
        assert await call(app_sessionmaker, user, group, "SELECT * FROM gift_state()") == []
        redeemed = await call(app_sessionmaker, user, group, "SELECT gift_redeem('yalda')")
        assert redeemed == [("not_found",)]
        room = await call(app_sessionmaker, user, group, "SELECT * FROM media_gift_room()")
        assert room == [(False, False)]
    assert await uses(db_env) == 1


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT code FROM gift_codes",
        "SELECT id FROM gift_redemptions",
        "INSERT INTO gift_codes (code) VALUES ('mine')",
        "UPDATE gift_codes SET max_groups = 9999",
        "DELETE FROM gift_redemptions",
        "SELECT max_photos FROM entitlement_grants",
        "UPDATE event_files SET gift_grant_id = NULL",
        "SELECT media_unlimited(gen_random_uuid(), gen_random_uuid())",
        "SELECT media_gift_grant(gen_random_uuid(), gen_random_uuid())",
    ],
)
async def test_the_application_role_has_no_direct_access(
    db_env: DbEnv,
    world: World,  # noqa: F811
    app_sessionmaker: Sm,
    sql: str,
) -> None:
    with pytest.raises(DBAPIError) as excinfo:
        async with tenant_session(
            uid(world.alice), uid(world.group), sessionmaker=app_sessionmaker
        ) as s:
            await s.execute(text(sql))
    assert excinfo.value.orig.sqlstate == "42501"


async def test_the_functions_of_0024(db_env: DbEnv) -> None:
    rows = await admin_query(
        db_env.admin_url,
        "SELECT p.proname, pg_get_userbyid(p.proowner), p.prosecdef, p.proconfig, "
        "has_function_privilege('opendong_app', p.oid, 'EXECUTE'), "
        "EXISTS (SELECT 1 FROM aclexplode(COALESCE(p.proacl, acldefault('f', p.proowner))) a "
        "WHERE a.grantee = 0) FROM pg_proc p WHERE p.proname IN ('chat_unlock_store', "
        "'event_file_add', 'gift_redeem', "
        "'gift_state', 'media_gift_grant', 'media_gift_room', 'media_unlimited') ORDER BY 1",
    )
    path = ["search_path=pg_catalog, public, pg_temp"]
    assert rows == [
        ("chat_unlock_store", "opendong_owner", True, path, False, False),
        ("event_file_add", "opendong_owner", True, path, True, False),
        ("gift_redeem", "opendong_owner", True, path, True, False),
        ("gift_state", "opendong_owner", True, path, True, False),
        ("media_gift_grant", "opendong_owner", True, path, False, False),
        ("media_gift_room", "opendong_owner", True, path, True, False),
        ("media_unlimited", "opendong_owner", True, path, False, False),
    ]
    assert await admin_query(
        db_env.admin_url,
        "SELECT relname, relrowsecurity, relforcerowsecurity FROM pg_class "
        "WHERE relname IN ('gift_codes', 'gift_redemptions') ORDER BY 1",
    ) == [("gift_codes", True, True), ("gift_redemptions", True, True)]


# ---------------------------------------------------------------- rate limits
@pytest.mark.usefixtures("enforced")
async def test_failed_codes_are_limited_and_good_ones_are_not_counted(
    db_env: DbEnv,
    world: World,  # noqa: F811
) -> None:
    await start(db_env, world.alice, world.group)
    for _ in range(3):
        assert (await redeem(world.alice, world.group)).status_code == 200
    for _ in range(10):
        assert error(await redeem(world.alice, world.group, "wrong")) == INVALID
    r = await redeem(world.alice, world.group)
    assert error(r) == (429, "rate_limited") and int(r.headers["Retry-After"]) > 0
    # Another account of the same address is not hit by it.
    await verify(db_env, world.bob)
    assert error(await redeem(world.bob, world.group)) == (409, "gift_group_used")


@pytest.mark.usefixtures("enforced")
async def test_all_calls_of_an_account_are_limited(db_env: DbEnv, world: World) -> None:  # noqa: F811
    await start(db_env, world.alice, world.group)  # the first of 20
    for _ in range(19):
        assert (await redeem(world.alice, world.group)).status_code == 200
    assert error(await redeem(world.alice, world.group)) == (429, "rate_limited")


@pytest.mark.usefixtures("enforced")
async def test_failed_codes_are_limited_per_address(
    db_env: DbEnv,
    world: World,  # noqa: F811
) -> None:
    await verify(db_env, world.alice, world.bob, world.carol, world.dan)
    await make_code(db_env)
    redis = world.alice.api.redis
    assert error(await redeem(world.alice, world.group, "wrong")) == INVALID
    (key,) = [k async for k in redis.scan_iter("od:rl:gift-fail:ip:*")]
    await redis.set(key, 60, keepttl=True)
    assert error(await redeem(world.bob, world.group)) == (429, "rate_limited")
    # The refused call is not counted against the account.
    assert int(await redis.get(f"od:rl:gift-fail:usr:{world.bob.id}") or 0) == 0


async def test_the_body_is_strict(world: World) -> None:  # noqa: F811
    for body in ({}, {"code": ""}, {"code": "a" * 65}, {"code": "yalda", "days": 99}):
        r = await world.alice.post(gift_url(world.group), body)
        assert r.status_code == 422
        assert "yalda" not in r.text


# ---------------------------------------------------------------- chat
@pytest.mark.usefixtures("enforced")
async def test_chat_opens_with_the_gift_and_posting_locks_at_its_end(
    db_env: DbEnv,
    world: World,  # noqa: F811
) -> None:
    chat: Chat = await open_chat(world, ("alice", "carol"))
    assert error(await chat.send(world.carol)) == READ_ONLY
    await start(db_env, world.carol, world.group)
    await chat.say(world.alice, "first")  # the organizer unlocks with the gift
    await chat.say(world.carol, "second")
    await end_gifts(db_env)
    for user in (world.alice, world.carol):
        assert error(await chat.send(user)) == READ_ONLY
        page = await chat.page(user)
        assert page.status_code == 200 and "second" in page.text  # reading stays
    # A right of their own opens it again.
    await give(db_env, user=world.alice, kind="chat")
    await chat.say(world.alice, "third")


@pytest.mark.usefixtures("enforced")
async def test_chat_locks_when_the_gift_is_revoked(db_env: DbEnv, world: World) -> None:  # noqa: F811
    chat: Chat = await open_chat(world, ("alice", "carol"))
    await start(db_env, world.alice, world.group)
    await chat.say(world.alice)
    await admin_query(db_env.admin_url, "UPDATE entitlement_grants SET revoked_at = now()")
    assert error(await chat.send(world.alice)) == READ_ONLY
    assert (await chat.page(world.carol)).status_code == 200


async def unlock_source(db_env: DbEnv) -> tuple[bool, bool]:
    """Whether the stored unlock comes from a purchase, and whether from a gift."""
    (row,) = await admin_query(
        db_env.admin_url,
        "SELECT purchase_id IS NOT NULL, EXISTS (SELECT 1 FROM gift_redemptions r "
        "WHERE r.chat_grant_id = c.grant_id) FROM event_chat_unlocks c",
    )
    return tuple(row)


@pytest.mark.usefixtures("enforced")
@pytest.mark.parametrize("posts_again", [True, False])
async def test_a_purchase_during_the_gift_outlives_it(
    db_env: DbEnv,
    world: World,  # noqa: F811
    posts_again: bool,
) -> None:
    """The unlock came from the gift. The organizer buys, hands the event on, and the gift ends:
    what they paid for still keeps the conversation open."""
    chat: Chat = await open_chat(world, ("alice", "carol"))
    await start(db_env, world.alice, world.group)
    await chat.say(world.alice, "with the gift")
    assert await unlock_source(db_env) == (False, True)
    await buy_chat(db_env, world.alice)
    if posts_again:
        await chat.say(world.alice, "paid")
        assert await unlock_source(db_env) == (True, False)
    await move_organizer(world, chat, "carol")
    assert await unlock_source(db_env) == (True, False)
    await end_gifts(db_env)
    await chat.say(world.alice, "still open")


@pytest.mark.usefixtures("enforced")
async def test_the_unlock_of_a_gift_stays_without_a_better_right(
    db_env: DbEnv,
    world: World,  # noqa: F811
) -> None:
    chat: Chat = await open_chat(world, ("alice", "carol"))
    await start(db_env, world.alice, world.group)
    await chat.say(world.alice)
    await chat.say(world.alice)
    await move_organizer(world, chat, "carol")
    await chat.say(world.carol)
    assert await unlock_source(db_env) == (False, True)


# ---------------------------------------------------------------- photos
async def photo(user: User, world: World, event: dict) -> httpx.Response:  # noqa: F811
    return await upload(user, world, event, jpeg(), name="a.jpg")


@pytest.mark.usefixtures("enforced")
async def test_twenty_photos_for_the_group_and_not_one_more(
    db_env: DbEnv,
    world: World,  # noqa: F811
) -> None:
    event = await world.event(world.alice, ("alice", "bob"))
    other = await world.event(world.alice, ("alice", "bob"))
    page = await listed(world.bob, world, event)
    assert (page["can_upload"], page["upload_block"], page["gift_only"]) == (
        False,
        "not_paid",
        False,
    )
    await start(db_env, world.alice, world.group)
    page = await listed(world.bob, world, event)
    assert (page["can_upload"], page["upload_block"], page["gift_only"]) == (True, None, True)
    files = []
    for i in range(20):
        user, where = ((world.alice, event), (world.bob, other))[i % 2]
        files.append((user, where, await share(user, world, where, jpeg(), name="a.jpg")))
    assert error(await photo(world.alice, world, event)) == (409, "gift_full")
    gift = (await state(world.bob, world.group))["gift"]
    assert gift["photos_used"] == 20
    assert gift["bytes_used"] == sum(f["byte_size"] for _, _, f in files)
    # Deleting one frees its place.
    user, where, file = files[0]
    assert (await remove(user, world, where, file["id"])).status_code == 204
    assert (await photo(world.bob, world, other)).status_code == 201
    assert error(await photo(world.bob, world, other)) == (409, "gift_full")


@pytest.mark.usefixtures("enforced")
async def test_concurrent_uploads_cannot_pass_the_limit(db_env: DbEnv, world: World) -> None:  # noqa: F811
    event = await world.event(world.alice, ("alice", "bob"))
    await start(db_env, world.alice, world.group, photos=1)
    answers = await asyncio.gather(*(photo(u, world, event) for u in (world.alice, world.bob)))
    assert sorted(r.status_code for r in answers) == [201, 409]
    assert (
        len(store(world).objects) == 1
        or (await state(world.bob, world.group))["gift"]["photos_used"] == 1
    )


@pytest.mark.usefixtures("enforced")
async def test_the_bytes_are_limited_too(db_env: DbEnv, world: World) -> None:  # noqa: F811
    event = await world.event(world.alice, ("alice", "bob"))
    await start(db_env, world.alice, world.group)
    size = (await share(world.bob, world, event, jpeg(), name="a.jpg"))["byte_size"]
    for limit, answer in ((2 * size - 1, 409), (2 * size, 201)):
        await admin_query(
            db_env.admin_url,
            "UPDATE entitlement_grants SET max_bytes = :b WHERE kind = 'media'",
            b=limit,
        )
        r = await photo(world.bob, world, event)
        assert r.status_code == answer, r.text
    assert error(await photo(world.bob, world, event)) == (409, "gift_full")


@pytest.mark.usefixtures("enforced")
async def test_the_gift_is_for_photos_only(db_env: DbEnv, world: World) -> None:  # noqa: F811
    event = await world.event(world.alice, ("alice", "bob"))
    await start(db_env, world.alice, world.group)
    r = await upload(world.bob, world, event, b"a note\n", name="note.txt")
    assert error(r) == (409, "gift_photos_only")
    assert (await listed(world.bob, world, event))["files"] == []


@pytest.mark.usefixtures("enforced")
async def test_a_right_without_limits_does_not_use_the_gift(
    db_env: DbEnv,
    world: World,  # noqa: F811
) -> None:
    event = await world.event(world.alice, ("alice", "bob", "carol"))
    await start(db_env, world.alice, world.group, photos=1)
    await share(world.carol, world, event, jpeg(), name="a.jpg")  # the gift is full now
    await buy_media(db_env, world.bob)
    assert (await listed(world.bob, world, event))["gift_only"] is False
    await share(world.bob, world, event)  # a document
    await share(world.bob, world, event, jpeg(), name="b.jpg")
    assert error(await photo(world.alice, world, event)) == (409, "gift_full")
    await give(db_env, user=world.alice)
    assert (await photo(world.alice, world, event)).status_code == 201
    assert error(await photo(world.carol, world, event)) == (409, "gift_full")
    await give(db_env, group=world.group["id"])  # without limits, for everybody
    assert (await listed(world.carol, world, event))["gift_only"] is False
    await share(world.carol, world, event)
    assert (await state(world.carol, world.group))["gift"]["photos_used"] == 1


@pytest.mark.usefixtures("enforced")
async def test_uploads_stop_at_the_end_and_the_photos_stay(
    db_env: DbEnv,
    world: World,  # noqa: F811
) -> None:
    event = await world.event(world.alice, ("alice", "bob"))
    await start(db_env, world.alice, world.group)
    await share(world.bob, world, event, jpeg(), name="a.jpg")
    await end_gifts(db_env)
    assert error(await photo(world.bob, world, event)) == NOT_PAID
    page = await listed(world.bob, world, event)
    assert (page["upload_block"], page["gift_only"], len(page["files"])) == ("not_paid", False, 1)
    gift = (await state(world.bob, world.group))["gift"]
    assert (gift["active"], gift["photos_used"]) == (False, 1)


async def test_with_enforcement_off_the_gift_plays_no_part(
    db_env: DbEnv,
    world: World,  # noqa: F811
) -> None:
    event = await world.event(world.alice, ("alice", "bob"))
    await verify(db_env, world.bob)
    await make_code(db_env, photos=1)
    # No place is used up by a gift that would mean nothing.
    assert error(await redeem(world.bob, world.group)) == INVALID
    assert await uses(db_env) == 0
    await set_enforcement(db_env.admin_url, True)
    assert (await redeem(world.bob, world.group)).status_code == 201
    await set_enforcement(db_env.admin_url, False)
    for _ in range(2):
        await share(world.bob, world, event, jpeg(), name="a.jpg")
    await share(world.bob, world, event)
    assert (await listed(world.bob, world, event))["gift_only"] is False
    current = await state(world.bob, world.group)
    assert (current["can_redeem"], current["gift"]["photos_used"]) == (False, 0)


# ---------------------------------------------------------------- the operator commands
async def run(db_env: DbEnv, *argv: str) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    code = await cli.execute(list(argv), db_env.owner_url, out=out, err=err)
    return code, out.getvalue(), err.getvalue()


def create_args(code: str = "Yalda", **changes: str) -> list[str]:
    last = (datetime.now(UTC) + timedelta(days=5)).date().isoformat()
    options = {"days": "30", "max-groups": "50", "photos": "20", "mib": "30", "redeem-until": last}
    options |= {k.replace("_", "-"): v for k, v in changes.items()}
    return ["gift-create", code, *(x for k, v in options.items() for x in (f"--{k}", v))]


@pytest.mark.usefixtures("enforced")
async def test_the_operator_makes_lists_and_stops_a_code(
    db_env: DbEnv,
    world: World,  # noqa: F811
) -> None:
    await verify(db_env, world.alice, world.eve)
    code, out, err = await run(db_env, *create_args("يلدا ١٤٠٥"))
    assert (code, err) == (0, "") and "یلدا1405" in out
    ((days, groups, photos, size, until),) = await admin_query(
        db_env.admin_url,
        "SELECT valid_days, max_groups, max_photos, max_bytes, redeem_until FROM gift_codes",
    )
    assert (days, groups, photos, size) == (30, 50, 20, 31_457_280)
    last = datetime.now(UTC).date() + timedelta(days=5)
    assert until == datetime.combine(last + timedelta(days=1), datetime.min.time(), UTC)
    assert (await redeem(world.alice, world.group, "یلدا۱۴۰۵")).status_code == 201
    code, out, _ = await run(db_env, "gift-list")
    assert code == 0 and out.splitlines()[1].split("\t")[:2] == ["یلدا1405", "1/50"]
    _, out, _ = await run(db_env, "list")
    assert "20 photos, 31457280 bytes" in out
    code, _, err = await run(db_env, *create_args("یلدا1405"))
    assert (code, "exists already" in err) == (2, True)
    assert (await run(db_env, "gift-stop", "یلدا ۱۴۰۵"))[0] == 0
    assert error(await redeem(world.eve, world.other, "یلدا۱۴۰۵")) == INVALID
    assert (await state(world.alice, world.group))["gift"]["active"] is True  # it goes on
    for argv, message in (
        (["gift-stop", "یلدا1405"], "already stopped"),
        (["gift-stop", "nothing"], "no such code"),
    ):
        code, _, err = await run(db_env, *argv)
        assert (code, message in err) == (2, True)


@pytest.mark.parametrize(
    ("argv", "message"),
    [
        (create_args("abc"), "4 to 32"),
        (create_args(days="0"), "--days"),
        (create_args(max_groups="-1"), "--max-groups"),
        (create_args(photos="501"), "--photos"),
        (create_args(mib="0"), "--mib"),
        (create_args(redeem_until=date(2020, 1, 1).isoformat()), "--redeem-until is in the past"),
        (create_args(redeem_until="soon"), "--redeem-until must be a date"),
        (create_args()[:-2], "--redeem-until"),
    ],
)
async def test_a_wrong_code_is_refused(
    db_env: DbEnv,
    world: World,  # noqa: F811
    argv: list[str],
    message: str,
    capsys: pytest.CaptureFixture[str],
) -> None:
    code, out, err = await run(db_env, *argv)
    assert (code, out) == (2, "")
    assert message in err + capsys.readouterr().err  # argparse writes to the real stderr
    assert await admin_query(db_env.admin_url, "SELECT count(*) FROM gift_codes") == [(0,)]


# ---------------------------------------------------------------- the migration
def _bodies(url: str) -> list[tuple]:
    return asyncio.run(
        admin_query(
            url,
            "SELECT proname, prosrc, proconfig, proacl::text FROM pg_proc p "
            "JOIN pg_namespace n ON n.oid = p.pronamespace "
            "WHERE n.nspname = 'public' ORDER BY 1, 2",
        )
    )


@pytest.mark.usefixtures("no_receipts")
def test_downgrade_then_upgrade(db_env: DbEnv) -> None:
    cfg, url = alembic_config(db_env.owner_url), db_env.admin_url
    # Built again from 0022: what the downgrade of 0024 has to restore, to the letter.
    command.downgrade(cfg, "0022_media_gating")
    command.upgrade(cfg, "0023_event_files")
    before, old = _schema(url), _bodies(url)
    command.upgrade(cfg, "0024_gift_codes")
    after, new = _schema(url), _bodies(url)
    assert after != before and new != old
    # The application role gets no right on a table or a column.
    assert after["table_grants"] == before["table_grants"]
    for _ in range(2):
        command.downgrade(cfg, "0023_event_files")
        assert _schema(url) == before and _bodies(url) == old
        command.upgrade(cfg, "0024_gift_codes")
        assert _schema(url) == after and _bodies(url) == new
    command.upgrade(cfg, "head")


async def _refuses_downgrade(db_env: DbEnv, why: str) -> None:
    with pytest.raises(DBAPIError) as excinfo:
        await asyncio.to_thread(
            command.downgrade, alembic_config(db_env.owner_url), "0023_event_files"
        )
    assert why in str(excinfo.value)
    assert await admin_query(db_env.admin_url, "SELECT version_num FROM alembic_version") == [
        ("0030_gift_no_email",)
    ]


@pytest.mark.usefixtures("no_receipts")
def test_0030_downgrade_restores_the_body_of_0024(db_env: DbEnv) -> None:
    cfg, url = alembic_config(db_env.owner_url), db_env.admin_url
    command.downgrade(cfg, "0029_adult_confirmation")
    old_schema, old = _schema(url), _bodies(url)
    assert "email_not_verified" in str(old)
    command.upgrade(cfg, "head")
    new_schema, new = _schema(url), _bodies(url)
    assert new != old and "email_not_verified" not in str(new)

    # Grants and owners are those of 0024; only the definition of gift_redeem itself differs.
    def without_gift_redeem(schema: dict) -> dict:
        keep = lambda r: not str(r[0]).startswith("gift_redeem")  # noqa: E731
        return {k: [r for r in rows if keep(r)] for k, rows in schema.items()}

    assert without_gift_redeem(new_schema) == without_gift_redeem(old_schema)
    assert "'account_used'" in str(new)  # the per account and per group judgements stay
    command.downgrade(cfg, "0029_adult_confirmation")
    assert _schema(url) == old_schema and _bodies(url) == old
    command.upgrade(cfg, "head")
    assert _bodies(url) == new


@pytest.mark.usefixtures("enforced")
async def test_the_downgrade_refuses_while_a_gift_or_its_photo_exists(
    db_env: DbEnv,
    world: World,  # noqa: F811
) -> None:
    event = await world.event(world.alice, ("alice", "bob"))
    await start(db_env, world.alice, world.group)
    await share(world.bob, world, event, jpeg(), name="a.jpg")
    await _refuses_downgrade(db_env, "a gift is in force")
    await end_gifts(db_env)
    await _refuses_downgrade(db_env, "a file belongs to a gift")
