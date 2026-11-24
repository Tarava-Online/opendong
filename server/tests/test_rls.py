import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db import tenant_session

Sm = async_sessionmaker[AsyncSession]
Ids = tuple[uuid.UUID, uuid.UUID, uuid.UUID]

INSERT = text("INSERT INTO rls_probe (group_id, note) VALUES (:g, :n)")
COUNT = text("SELECT count(*) FROM rls_probe")


async def seed(sm: Sm, user: uuid.UUID, group: uuid.UUID, note: str) -> None:
    async with tenant_session(user, group, sessionmaker=sm) as s:
        await s.execute(INSERT, {"g": group, "n": note})


async def test_group_isolation(app_sessionmaker: Sm, ids: Ids) -> None:
    user, group_a, group_b = ids
    await seed(app_sessionmaker, user, group_a, "a")
    await seed(app_sessionmaker, user, group_b, "b")

    async with tenant_session(user, group_a, sessionmaker=app_sessionmaker) as s:
        rows = (await s.execute(text("SELECT note FROM rls_probe"))).scalars().all()
        assert rows == ["a"]
        # Group B rows are invisible, so they can be neither updated nor deleted.
        upd = await s.execute(
            text("UPDATE rls_probe SET note = 'x' WHERE group_id = :g"), {"g": group_b}
        )
        assert upd.rowcount == 0
        dele = await s.execute(text("DELETE FROM rls_probe WHERE group_id = :g"), {"g": group_b})
        assert dele.rowcount == 0

    async with tenant_session(user, group_b, sessionmaker=app_sessionmaker) as s:
        assert (await s.execute(text("SELECT note FROM rls_probe"))).scalars().all() == ["b"]


async def test_insert_into_other_group_fails(app_sessionmaker: Sm, ids: Ids) -> None:
    user, group_a, group_b = ids
    with pytest.raises(DBAPIError, match="row-level security"):
        async with tenant_session(user, group_a, sessionmaker=app_sessionmaker) as s:
            await s.execute(INSERT, {"g": group_b, "n": "evil"})


async def test_update_cannot_move_row_to_other_group(app_sessionmaker: Sm, ids: Ids) -> None:
    user, group_a, group_b = ids
    await seed(app_sessionmaker, user, group_a, "a")
    with pytest.raises(DBAPIError, match="row-level security"):
        async with tenant_session(user, group_a, sessionmaker=app_sessionmaker) as s:
            await s.execute(text("UPDATE rls_probe SET group_id = :g"), {"g": group_b})


async def test_no_setting_and_empty_setting_see_nothing(app_sessionmaker: Sm, ids: Ids) -> None:
    user, group_a, _ = ids
    await seed(app_sessionmaker, user, group_a, "a")

    # No setting at all (fresh transaction on a fresh connection).
    async with app_sessionmaker() as s, s.begin():
        assert (await s.execute(COUNT)).scalar_one() == 0

    # Explicitly empty setting: NULLIF turns '' into NULL instead of a cast error.
    async with app_sessionmaker() as s, s.begin():
        await s.execute(text("SELECT set_config('app.group_id', '', true)"))
        assert (await s.execute(COUNT)).scalar_one() == 0
        assert (await s.execute(text("SELECT app_current_group_id() IS NULL"))).scalar_one()

    # The setting does not leak out of the transaction that set it.
    async with tenant_session(user, group_a, sessionmaker=app_sessionmaker) as s:
        assert (await s.execute(COUNT)).scalar_one() == 1
    async with app_sessionmaker() as s, s.begin():
        assert (await s.execute(COUNT)).scalar_one() == 0


async def test_app_role_is_not_privileged(app_sessionmaker: Sm, ids: Ids) -> None:
    user, group_a, _ = ids
    async with tenant_session(user, group_a, sessionmaker=app_sessionmaker) as s:
        owner = (
            await s.execute(text("SELECT tableowner FROM pg_tables WHERE tablename = 'rls_probe'"))
        ).scalar_one()
        assert owner != "opendong_app"
        assert owner == "opendong_owner"
        flags = (
            await s.execute(
                text("SELECT rolbypassrls, rolsuper FROM pg_roles WHERE rolname = current_user")
            )
        ).one()
        assert tuple(flags) == (False, False)

    with pytest.raises(DBAPIError, match="must be owner"):
        async with tenant_session(user, group_a, sessionmaker=app_sessionmaker) as s:
            await s.execute(text("ALTER TABLE rls_probe DISABLE ROW LEVEL SECURITY"))
