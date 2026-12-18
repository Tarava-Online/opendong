"""0027_bearer_consent as a migration: what it does to households that already exist, and that
the downgrade restores the schema of 0026 exactly."""

import asyncio

from alembic import command

from tests.conftest import DbEnv, admin_query, alembic_config
from tests.events_helpers import FixedClock, make_world
from tests.expenses_helpers import as_replica
from tests.groups_helpers import Users
from tests.test_migrations import _SCHEMA

BEFORE = "0026_activity_push"
THIS = "0027_bearer_consent"
NEW_KINDS = ("bearer_request", "bearer_accepted", "bearer_ended", "bearer_added")


async def _schema(url: str) -> dict[str, list[tuple]]:
    return {name: await admin_query(url, sql) for name, sql in _SCHEMA.items()}


async def test_existing_households_and_the_way_back(make_api, db_env: DbEnv) -> None:
    cfg = alembic_config(db_env.owner_url)
    url = db_env.admin_url

    async def upgrade(to: str) -> None:
        await asyncio.to_thread(command.upgrade, cfg, to)

    async def downgrade(to: str) -> None:
        await asyncio.to_thread(command.downgrade, cfg, to)

    world = await make_world(Users(await make_api(clock=FixedClock())))
    pid = world.pid
    open_event = await world.event(world.alice, ("alice", "bob", "child"))
    finalized = await world.event(world.alice, ("alice", "carol"), status="finalized")
    try:
        await downgrade(BEFORE)
        before = await _schema(url)

        # The state of an older server: a member paid by another one, the child with them, a
        # member who left while someone paid for them, and an override for a third person.
        bearer = "UPDATE group_people SET bearer_person_id = :b WHERE id = :p"
        await as_replica(
            db_env,
            (bearer, {"b": pid["carol"], "p": pid["bob"]}),
            (bearer, {"b": pid["carol"], "p": pid["child"]}),
            (
                "UPDATE group_people SET bearer_person_id = :b, left_at = now() WHERE id = :p",
                {"b": pid["carol"], "p": pid["dan"]},
            ),
            (
                "UPDATE event_attendees SET bearer_override_person_id = :b "
                "WHERE event_id = :e AND person_id = :p",
                {"b": pid["alice"], "e": open_event["id"], "p": pid["child"]},
            ),
        )
        rows = (
            "SELECT t::text FROM group_people t ORDER BY 1",
            "SELECT t::text FROM event_attendees t ORDER BY 1",
            "SELECT t::text FROM events t ORDER BY 1",
            "SELECT t::text FROM ledger_lines t ORDER BY 1",
        )
        stored = [await admin_query(url, sql) for sql in rows]

        await upgrade(THIS)
        after = await _schema(url)
        for part in before:
            assert after[part] != before[part] or part == "column_grants", part
        assert after["column_grants"] == before["column_grants"]
        assert [await admin_query(url, sql) for sql in rows] == stored
        consents = await admin_query(
            url,
            "SELECT kind, person_id::text, to_person_id::text, requested_by_person_id::text, "
            "status, basis, decided_at IS NOT NULL, ended_at FROM bearer_consents",
        )
        assert consents == [
            (
                "bearer",
                pid["bob"],
                pid["carol"],
                pid["bob"],
                "accepted",
                "before_consent",
                True,
                None,
            )
        ]

        # The household works as one that was accepted: it can end, by the payer too.
        r = await world.carol.person(world.group, pid["bob"], bearer_person_id=pid["bob"])
        assert r.status_code == 200, r.text
        r = await world.alice.get(world.url(finalized))
        assert r.status_code == 200 and r.json()["status"] == "finalized"

        for _ in range(2):
            notice = (
                "INSERT INTO push_outbox (session_id, kind, group_id, object_id) "
                "VALUES (gen_random_uuid(), :kind, gen_random_uuid(), gen_random_uuid())"
            )
            kinds = (*NEW_KINDS, "event_files")
            await as_replica(
                db_env,
                ("DELETE FROM push_outbox", {}),
                *((notice, {"kind": kind}) for kind in kinds),
            )
            await downgrade(BEFORE)
            assert await _schema(url) == before
            assert await admin_query(url, "SELECT kind FROM push_outbox") == [("event_files",)]
            assert await admin_query(url, "SELECT to_regclass('bearer_consents')") == [(None,)]
            await upgrade(THIS)
            assert await _schema(url) == after
    finally:
        await admin_query(url, "DELETE FROM push_outbox")
        await upgrade("head")
