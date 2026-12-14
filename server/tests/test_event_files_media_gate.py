"""The media gate on the upload of shared files (ADR-0009 "Media rule", ADR-0011 "Media rules";
migration 0022 for the rule, 0023 for the files).

Through the API, as the application role: the database function ``media_upload_reason`` is the
only copy of the rule. Purchases and grants are written straight into the tables (as the
superuser) by the helpers of ``test_media_gating``."""

import uuid
from datetime import UTC, datetime, timedelta

import pytest

from app.events.files import EventFileService
from tests.conftest import DbEnv, admin_query, set_enforcement, wipe
from tests.events_helpers import FixedClock, World, make_world
from tests.groups_helpers import Users, error
from tests.test_event_files import (
    MIB,
    download,
    file_keys,
    fill,
    listed,
    remove,
    share,
    store,
    upload,
)
from tests.test_media_gating import buy_media, give

NOT_PAID = (403, "media_not_paid")


@pytest.fixture
async def world(make_api) -> World:
    return await make_world(Users(await make_api(clock=FixedClock())))


@pytest.fixture(autouse=True)
async def clean_media(db_env: DbEnv):
    yield
    await set_enforcement(db_env.admin_url, False)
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


async def stored(db_env: DbEnv) -> int:
    return len(await file_keys(db_env))


# ---------------------------------------------------------------- the switch is off
async def test_with_enforcement_off_nothing_changes(db_env: DbEnv, world: World) -> None:
    event = await world.event(world.alice, ("alice", "bob"))
    page = await listed(world.bob, world, event)
    assert page["can_upload"] is True and page["upload_block"] is None
    await share(world.bob, world, event)
    assert await stored(db_env) == 1


# ---------------------------------------------------------------- enforcement on
@pytest.mark.usefixtures("enforced")
async def test_no_entitlement_blocks_the_upload_and_says_so(db_env: DbEnv, world: World) -> None:
    event = await world.event(world.alice, ("alice", "bob"))
    r = await upload(world.bob, world, event)
    assert error(r) == NOT_PAID
    assert await stored(db_env) == 0 and not store(world).objects
    page = await listed(world.bob, world, event)
    assert (page["can_upload"], page["upload_block"], page["files"]) == (False, "not_paid", [])


@pytest.mark.usefixtures("enforced")
async def test_an_own_entitlement_opens_the_upload(db_env: DbEnv, world: World) -> None:
    event = await world.event(world.alice, ("alice", "bob", "carol"))
    await buy_media(db_env, world.bob)
    page = await listed(world.bob, world, event)
    assert (page["can_upload"], page["upload_block"]) == (True, None)
    await share(world.bob, world, event)
    # It is the uploader's own: Carol, who attends but did not pay, stays blocked.
    assert error(await upload(world.carol, world, event)) == NOT_PAID
    assert await stored(db_env) == 1


@pytest.mark.usefixtures("enforced")
async def test_a_group_grant_of_the_same_group_opens_the_upload(
    db_env: DbEnv, world: World
) -> None:
    event = await world.event(world.alice, ("alice", "bob", "carol"))
    await give(db_env, group=world.group["id"])
    for user in (world.bob, world.carol):
        page = await listed(user, world, event)
        assert (page["can_upload"], page["upload_block"]) == (True, None)
        await share(user, world, event)
    assert await stored(db_env) == 2


@pytest.mark.usefixtures("enforced")
async def test_a_group_grant_of_another_group_gives_nothing(db_env: DbEnv, world: World) -> None:
    event = await world.event(world.alice, ("alice", "bob"))
    await give(db_env, group=world.other["id"])
    assert error(await upload(world.bob, world, event)) == NOT_PAID
    page = await listed(world.bob, world, event)
    assert (page["can_upload"], page["upload_block"]) == (False, "not_paid")
    assert await stored(db_env) == 0


@pytest.mark.usefixtures("enforced")
async def test_a_user_grant_opens_the_upload(db_env: DbEnv, world: World) -> None:
    event = await world.event(world.alice, ("alice", "bob"))
    await give(db_env, user=world.bob)
    await share(world.bob, world, event)


# ---------------------------------------------------------------- what is never gated
@pytest.mark.usefixtures("enforced")
async def test_a_replay_after_the_entitlement_expired_is_still_200(
    db_env: DbEnv, world: World
) -> None:
    event = await world.event(world.alice, ("alice", "bob"))
    await buy_media(db_env, world.bob)
    upload_id = str(uuid.uuid4())
    first = await share(world.bob, world, event, upload_id=upload_id)
    await admin_query(
        db_env.admin_url,
        "UPDATE billing_purchases SET valid_until = :t",
        t=datetime.now(UTC) - timedelta(seconds=1),
    )
    r = await upload(world.bob, world, event, upload_id=upload_id)
    assert r.status_code == 200 and r.json()["id"] == first["id"]
    # A new upload is blocked, other bytes under the old id too (the replay is judged, not paid).
    assert error(await upload(world.bob, world, event)) == NOT_PAID
    r = await upload(world.bob, world, event, b"other bytes", upload_id=upload_id)
    assert error(r) == (409, "upload_id_conflict")
    assert await stored(db_env) == 1


@pytest.mark.usefixtures("enforced")
async def test_deleting_the_file_between_check_and_add_does_not_skip_the_gate(
    db_env: DbEnv, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The early check lets a replay through. If the stored file goes while the body is
    received, ``add`` sees a new upload: the database judges the money again."""
    event = await world.event(world.alice, ("alice", "bob"))
    await buy_media(db_env, world.bob)
    upload_id = str(uuid.uuid4())
    await share(world.bob, world, event, upload_id=upload_id)
    await admin_query(
        db_env.admin_url,
        "UPDATE billing_purchases SET valid_until = :t",
        t=datetime.now(UTC) - timedelta(seconds=1),
    )
    original = EventFileService._replayed

    async def delete_then_replayed(self: EventFileService, *args: object) -> object:
        # After check_upload answered "replay", before add() looks for the file.
        await admin_query(db_env.admin_url, "DELETE FROM event_files")
        return await original(self, *args)

    monkeypatch.setattr(EventFileService, "_replayed", delete_then_replayed)
    r = await upload(world.bob, world, event, upload_id=upload_id)
    assert error(r) == NOT_PAID
    assert await stored(db_env) == 0
    # Nothing of the refused upload is left: only the object of the deleted file (queued by
    # the delete) may remain until the outbox runs.
    assert len(store(world).objects) <= 1


@pytest.mark.usefixtures("enforced")
async def test_listing_download_and_delete_are_never_gated(db_env: DbEnv, world: World) -> None:
    event = await world.event(world.alice, ("alice", "bob"))
    await buy_media(db_env, world.bob)
    file = await share(world.bob, world, event)
    await admin_query(db_env.admin_url, "UPDATE billing_purchases SET state = 'refunded'")
    page = await listed(world.bob, world, event)
    assert (page["upload_block"], [f["id"] for f in page["files"]]) == ("not_paid", [file["id"]])
    assert (await download(world.bob, world, event, file["id"])).status_code == 200
    # Someone who never paid sees and downloads too.
    assert (await download(world.alice, world, event, file["id"])).status_code == 200
    assert (await remove(world.bob, world, event, file["id"])).status_code == 204
    assert await stored(db_env) == 0


# ---------------------------------------------------------------- the order of the checks
@pytest.mark.usefixtures("enforced")
async def test_the_order_of_the_checks(db_env: DbEnv, world: World) -> None:
    event = await world.event(world.alice, ("alice", "bob"))
    # 404 first: an event of another group, and one that does not exist.
    assert error(await upload(world.bob, world, event, group=world.other["id"])) == (
        404,
        "not_found",
    )
    assert error(await upload(world.bob, world, str(uuid.uuid4()))) == (404, "not_found")
    # An event the caller cannot see answers 404 whatever they hold; not a hint of money.
    await buy_media(db_env, world.eve)
    assert error(await upload(world.eve, world, event, group=world.group["id"])) == (
        404,
        "not_found",
    )
    # 403 not_attendee before the money.
    organizer_only = await world.event(world.alice, ("bob",))
    assert error(await upload(world.alice, world, organizer_only)) == (403, "not_attendee")
    page = await listed(world.alice, world, organizer_only)
    assert (page["can_upload"], page["upload_block"]) == (False, None)
    # 409 not_editable before the money.
    draft = await world.event(world.bob, ("bob",), status="draft")
    assert error(await upload(world.bob, world, draft)) == (409, "not_editable")
    page = await listed(world.bob, world, draft)
    assert (page["can_upload"], page["upload_block"]) == (False, None)
    # The money before the limits: a full event does not hide it, and once paid the limit shows.
    await fill(db_env, world, event, [20 * MIB] * 10)
    assert error(await upload(world.bob, world, event)) == NOT_PAID
    await buy_media(db_env, world.bob)
    assert error(await upload(world.bob, world, event)) == (409, "event_storage_full")
    assert await stored(db_env) == 10  # the rows of fill()
