"""The outbox of objects to delete, its sweeper, its privileges and migration 0003."""

import asyncio
import logging
import uuid

import pytest
from alembic import command
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.db import user_session
from app.storage.outbox import enqueue
from tests.conftest import PASSWORD, AuthApi, DbEnv, admin_query, alembic_config
from tests.test_profile_avatar import png_with_metadata


async def _signup(api: AuthApi, phone: str = "09121234567") -> dict:
    return (await api.signup(phone=phone)).json()["tokens"]


async def _upload(api: AuthApi, tokens: dict):
    return await api.client.put(
        "/v1/me/avatar",
        files={"file": ("a.png", png_with_metadata((64, 64)), "image/png")},
        headers=api.bearer(tokens),
    )


async def _remove(api: AuthApi, tokens: dict):
    return await api.client.delete("/v1/me/avatar", headers=api.bearer(tokens))


async def _delete_account(api: AuthApi, tokens: dict):
    return await api.client.post(
        "/v1/me/delete", json={"password": PASSWORD}, headers=api.bearer(tokens)
    )


async def _outbox(api: AuthApi) -> list[tuple[str, int]]:
    return await api.sql("SELECT key, attempts FROM pending_object_deletes ORDER BY key")


def _queue(api: AuthApi):
    return api.app.state.profile.deletes


async def _replace(api: AuthApi, tokens: dict):
    return await _upload(api, tokens)


@pytest.mark.parametrize("operation", [_replace, _remove, _delete_account])
async def test_failed_delete_stays_queued_until_the_sweeper_removes_it(
    api: AuthApi, operation
) -> None:
    tokens = await _signup(api)
    await _upload(api, tokens)
    (old,) = api.store.objects

    async def delete_fails(key: str) -> None:
        raise OSError("store down")

    real_delete, api.store.delete = api.store.delete, delete_fails
    assert (await operation(api, tokens)).status_code in (200, 204)
    assert await _outbox(api) == [(old, 0)]
    assert old in api.store.objects

    # The sweeper counts failures and keeps the row.
    for attempts in (1, 2):
        assert await _queue(api).sweep_once() == 0
        assert await _outbox(api) == [(old, attempts)]
    assert await api.sql(
        "SELECT count(*) FROM pending_object_deletes WHERE last_attempt_at IS NOT NULL"
    ) == [(1,)]

    api.store.delete = real_delete
    assert await _queue(api).sweep_once() == 1
    assert old not in api.store.objects and await _outbox(api) == []


@pytest.mark.parametrize("operation", [_replace, _remove, _delete_account])
async def test_successful_delete_leaves_no_row(api: AuthApi, operation) -> None:
    tokens = await _signup(api)
    await _upload(api, tokens)
    (old,) = api.store.objects
    assert (await operation(api, tokens)).status_code in (200, 204)
    assert old not in api.store.objects and await _outbox(api) == []


@pytest.mark.parametrize("operation", [_replace, _remove, _delete_account])
async def test_key_is_queued_in_the_same_transaction(api: AuthApi, operation) -> None:
    """When the store is first asked to delete, the row and the user change are committed."""
    tokens = await _signup(api)
    await _upload(api, tokens)
    (old,) = api.store.objects
    seen: list = []

    async def delete(key: str) -> None:
        seen.append(
            (
                key,
                await _outbox(api),
                await api.sql("SELECT count(*) FROM users WHERE avatar_key = :k", k=key),
            )
        )

    api.store.delete = delete
    await operation(api, tokens)
    assert seen == [(old, [(old, 0)], [(0,)])]


async def test_rolled_back_deletion_queues_nothing(make_api) -> None:
    class Owes:
        async def is_open(self, session, person_id) -> bool:
            return True

    api = await make_api(balance_guard=Owes())
    tokens = await _signup(api)
    await _upload(api, tokens)
    r = await api.client.post("/v1/groups", json={"name": "A"}, headers=api.bearer(tokens))
    assert r.status_code == 201, r.text
    assert (await _delete_account(api, tokens)).status_code == 409
    assert await _outbox(api) == []


def _break_swap(api: AuthApi, *, commit_first: bool) -> None:
    profile = api.app.state.profile
    swap = profile._swap_avatar

    async def broken(user_id, key):
        if commit_first:
            await swap(user_id, key)  # committed, but the answer is lost
        raise ConnectionError("database connection lost")

    profile._swap_avatar = broken


async def test_upload_whose_swap_fails_is_queued_and_swept(api: AuthApi) -> None:
    tokens = await _signup(api)
    _break_swap(api, commit_first=False)
    with pytest.raises(ConnectionError):
        await _upload(api, tokens)
    ((key, attempts),) = await _outbox(api)
    assert attempts == 0 and list(api.store.objects) == [key]
    assert await _queue(api).sweep_once() == 1
    assert api.store.objects == {} and await _outbox(api) == []


async def test_lost_commit_answer_never_deletes_the_live_photo(api: AuthApi) -> None:
    tokens = await _signup(api)
    _break_swap(api, commit_first=True)
    with pytest.raises(ConnectionError):
        await _upload(api, tokens)
    ((live,),) = await api.sql("SELECT avatar_key FROM users")
    assert [k for k, _ in await _outbox(api)] == [live]
    assert await _queue(api).sweep_once() == 0
    assert list(api.store.objects) == [live] and await _outbox(api) == []


async def test_failed_put_is_queued_because_it_may_have_stored_the_object(api: AuthApi) -> None:
    tokens = await _signup(api)
    real_put = api.store.put

    async def put_then_time_out(key: str, data: bytes, content_type: str) -> None:
        from app.storage import ObjectStoreError

        await real_put(key, data, content_type)
        raise ObjectStoreError("timed out")

    api.store.put = put_then_time_out
    assert (await _upload(api, tokens)).status_code == 503
    assert len(await _outbox(api)) == 1
    assert await _queue(api).sweep_once() == 1
    assert api.store.objects == {} and await _outbox(api) == []


async def test_background_sweeper_runs_survives_errors_and_stops(api: AuthApi) -> None:
    queue = _queue(api)
    key = f"avatars/{uuid.uuid4()}.jpg"
    await api.store.put(key, b"x", "image/jpeg")
    await queue.add(key)
    await queue.add(key)  # a repeated key is not an error
    real_sweep, calls = queue.sweep_once, []

    async def first_call_fails() -> int:
        calls.append(1)
        if len(calls) == 1:
            raise ConnectionError("database down")
        return await real_sweep()

    queue.sweep_once = first_call_fails
    task = asyncio.create_task(queue.run(0.01))
    try:
        async with asyncio.timeout(10):
            while api.store.objects or await _outbox(api):  # noqa: ASYNC110 - polls the DB
                await asyncio.sleep(0.02)
    finally:
        task.cancel()
        await asyncio.wait([task])
    assert task.cancelled() and len(calls) >= 2


async def test_a_step_of_the_sweeper_that_fails_stops_no_other_work(
    api: AuthApi, caplog: pytest.LogCaptureFixture
) -> None:
    queue = _queue(api)
    swept, failed, purged = [], [], []

    async def sweep() -> int:
        swept.append(1)
        if len(swept) == 1:
            raise ConnectionError("database down")
        return 0

    async def broken() -> None:
        failed.append(1)
        raise RuntimeError("secret detail")

    async def purge() -> int:
        purged.append(1)
        return 0

    queue.sweep_once = sweep
    task = asyncio.create_task(queue.run(0.01, also=[("broken step", broken), ("purge", purge)]))
    try:
        async with asyncio.timeout(10):
            while len(purged) < 3:  # noqa: ASYNC110 - waits for the loop of the task
                await asyncio.sleep(0.02)
    finally:
        task.cancel()
        await asyncio.wait([task])
    assert task.cancelled() and len(swept) >= 3 and len(failed) >= 3
    assert "broken step failed (RuntimeError)" in caplog.text
    assert "secret detail" not in caplog.text


async def test_lifespan_starts_and_stops_the_sweeper(make_api) -> None:
    api = await make_api()
    task = api.app.state.object_sweeper
    assert not task.done()
    assert api.app.state.settings.object_sweep_interval_seconds == 300
    lifespan = api.app.router.lifespan_context(api.app)
    async with lifespan:  # a second run of the same app, to observe its shutdown
        second = api.app.state.object_sweeper
        assert second is not task and not second.done()
    assert second.cancelled()
    task.cancel()


async def test_sweeper_logs_no_keys(api: AuthApi, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    tokens = await _signup(api)
    await _upload(api, tokens)
    (key,) = api.store.objects
    api.store.fail = True
    await _remove(api, tokens)
    await _queue(api).sweep_once()
    api.store.fail = False
    await _queue(api).sweep_once()
    assert "will retry" in caplog.text
    server_logs = "\n".join(r.getMessage() for r in caplog.records if r.name != "httpx")
    assert key not in server_logs


# ---------------------------------------------------------------- privileges (as opendong_app)
@pytest.mark.parametrize(
    "statement",
    [
        "SELECT key FROM pending_object_deletes",
        "SELECT count(*) FROM pending_object_deletes",
        "DELETE FROM pending_object_deletes",
        "UPDATE pending_object_deletes SET attempts = 0",
        "TRUNCATE pending_object_deletes",
        "INSERT INTO pending_object_deletes (key) VALUES ('avatars/n.jpg') RETURNING key",
    ],
)
async def test_app_role_can_only_insert(api: AuthApi, app_sessionmaker, statement: str) -> None:
    await _queue(api).add("avatars/x.jpg")
    with pytest.raises(DBAPIError, match="permission denied"):
        async with user_session(uuid.uuid4(), sessionmaker=app_sessionmaker) as s:
            await s.execute(text(statement))
    assert await _outbox(api) == [("avatars/x.jpg", 0)]


async def test_app_role_insert_works_with_and_without_a_user(
    api: AuthApi, app_sessionmaker
) -> None:
    async with user_session(uuid.uuid4(), sessionmaker=app_sessionmaker) as s:
        await enqueue(s, "avatars/a.jpg")
        await enqueue(s, "avatars/a.jpg")
    async with app_sessionmaker() as s, s.begin():
        await enqueue(s, "avatars/b.jpg")
    assert await _outbox(api) == [("avatars/a.jpg", 0), ("avatars/b.jpg", 0)]


async def test_pending_never_returns_a_key_in_use(api: AuthApi, app_sessionmaker) -> None:
    tokens = await _signup(api)
    await _upload(api, tokens)
    (live,) = api.store.objects
    await _queue(api).add(live)  # a hostile or mistaken entry
    await _queue(api).add("avatars/dead.jpg")
    async with app_sessionmaker() as s, s.begin():
        query = text("SELECT object_delete_pending(1000)")
        assert (await s.execute(query)).scalars().all() == ["avatars/dead.jpg"]
    assert await _outbox(api) == [("avatars/dead.jpg", 0)]


async def test_pending_is_bounded(api: AuthApi, app_sessionmaker) -> None:
    await api.sql(
        "INSERT INTO pending_object_deletes (key) "
        "SELECT 'avatars/' || n || '.jpg' FROM generate_series(1, 130) AS n"
    )
    for limit, expected in ((1000, 100), (7, 7), (-1, 0)):
        async with app_sessionmaker() as s, s.begin():
            query = text("SELECT object_delete_pending(:n)")
            assert len((await s.execute(query, {"n": limit})).all()) == expected


async def test_function_and_table_properties(db_env: DbEnv) -> None:
    rows = await admin_query(
        db_env.admin_url,
        "SELECT p.proname, pg_get_userbyid(p.proowner), p.prosecdef, p.proconfig, "
        "has_function_privilege('opendong_app', p.oid, 'EXECUTE'), "
        "EXISTS (SELECT 1 FROM aclexplode(p.proacl) a WHERE a.grantee = 0) "
        "FROM pg_proc p WHERE p.proname LIKE 'object\\_delete\\_%' ORDER BY 1",
    )
    assert [r[0] for r in rows] == [
        "object_delete_done",
        "object_delete_failed",
        "object_delete_pending",
    ]
    for _, owner, definer, config, app_may_run, public_may_run in rows:
        assert (owner, definer, app_may_run, public_may_run) == (
            "opendong_owner",
            True,
            True,
            False,
        )
        assert config == ["search_path=pg_catalog, public, pg_temp"]
    assert await admin_query(
        db_env.admin_url,
        "SELECT pg_get_userbyid(relowner), relrowsecurity, relforcerowsecurity FROM pg_class "
        "WHERE relname = 'pending_object_deletes'",
    ) == [("opendong_owner", True, True)]


def _objects(admin_url: str) -> tuple:
    ((table, index, functions),) = asyncio.run(
        admin_query(
            admin_url,
            "SELECT to_regclass('public.pending_object_deletes') IS NOT NULL, "
            "to_regclass('public.users_avatar_key') IS NOT NULL, "
            "(SELECT count(*) FROM pg_proc WHERE proname LIKE 'object\\_delete\\_%')",
        )
    )
    return table, index, functions


@pytest.mark.usefixtures("no_receipts")
def test_profile_migration_downgrade_then_upgrade(db_env: DbEnv) -> None:
    cfg = alembic_config(db_env.owner_url)
    assert _objects(db_env.admin_url) == (True, True, 3)
    command.downgrade(cfg, "0002_auth")
    try:
        assert _objects(db_env.admin_url) == (False, False, 0)
        users = "SELECT to_regclass('public.users') IS NOT NULL"
        assert asyncio.run(admin_query(db_env.admin_url, users)) == [(True,)]
    finally:
        command.upgrade(cfg, "head")
    assert _objects(db_env.admin_url) == (True, True, 3)
