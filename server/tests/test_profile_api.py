"""PATCH /v1/me, export, account deletion, PII in logs, and cross-user isolation."""

import asyncio
import json
import logging
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.db import user_session
from tests.conftest import EMAIL, PASSWORD, PHONE, AuthApi
from tests.test_profile_avatar import png_with_metadata
from tests.test_profile_validation import CARD, IBAN

E164 = "+989121234567"
OTHER_PHONE = "09351234567"
ME_KEYS = {
    "id",
    "adult_confirmed",
    "phone",
    "display_name",
    "email",
    "pending_email",
    "avatar_url",
    "payment_card",
    "iban",
    "created_at",
}


async def _signup(api: AuthApi, phone: str = PHONE, **kw) -> dict:
    return (await api.signup(phone=phone, **kw)).json()["tokens"]


async def _patch(api: AuthApi, tokens: dict, body: object):
    return await api.client.patch("/v1/me", json=body, headers=api.bearer(tokens))


async def _me(api: AuthApi, tokens: dict) -> dict:
    return (await api.client.get("/v1/me", headers=api.bearer(tokens))).json()


async def _export(api: AuthApi, tokens: dict):
    return await api.client.get("/v1/me/export", headers=api.bearer(tokens))


async def _delete(api: AuthApi, tokens: dict, password: str = PASSWORD, **extra):
    return await api.client.post(
        "/v1/me/delete", json={"password": password, **extra}, headers=api.bearer(tokens)
    )


async def _upload(api: AuthApi, tokens: dict):
    return await api.client.put(
        "/v1/me/avatar",
        files={"file": ("a.png", png_with_metadata(), "image/png")},
        headers=api.bearer(tokens),
    )


# ---------------------------------------------------------------- PATCH /v1/me
async def test_update_sets_and_normalises_every_field(api: AuthApi) -> None:
    tokens = await _signup(api)
    r = await _patch(
        api,
        tokens,
        {
            "display_name": "  سارا  ",
            "payment_card": "۴۱۱۱-۱۱۱۱-۱۱۱۱-۱۱۱۱",
            "iban": "ir06 2960 0000 0010 0324 2000 01",
        },
    )
    assert r.status_code == 200 and set(r.json()) == ME_KEYS
    assert r.json()["display_name"] == "سارا"
    assert r.json()["payment_card"] == CARD and r.json()["iban"] == IBAN
    assert await _me(api, tokens) == r.json()


async def test_absent_is_unchanged_and_null_clears(api: AuthApi) -> None:
    tokens = await _signup(api)
    await _patch(api, tokens, {"payment_card": CARD, "iban": IBAN})
    r = await _patch(api, tokens, {"display_name": "New"})
    assert (r.json()["display_name"], r.json()["payment_card"], r.json()["iban"]) == (
        "New",
        CARD,
        IBAN,
    )
    r = await _patch(api, tokens, {"payment_card": None})
    assert (r.json()["display_name"], r.json()["payment_card"], r.json()["iban"]) == (
        "New",
        None,
        IBAN,
    )
    r = await _patch(api, tokens, {"iban": None})
    assert r.json()["iban"] is None and r.json()["display_name"] == "New"


@pytest.mark.parametrize(
    ("body", "code"),
    [
        ({"display_name": "   "}, "invalid_display_name"),
        ({"display_name": "a\tb"}, "invalid_display_name"),
        ({"display_name": "x" * 65}, "invalid_display_name"),
        ({"payment_card": "4111111111111112"}, "invalid_card"),
        ({"payment_card": ""}, "invalid_card"),
        ({"iban": IBAN[:-1] + "2"}, "invalid_iban"),
        ({"iban": ""}, "invalid_iban"),
        # One bad field: nothing at all is written.
        ({"display_name": "Changed", "payment_card": CARD, "iban": "IR00"}, "invalid_iban"),
    ],
)
async def test_update_input_errors(api: AuthApi, body: dict, code: str) -> None:
    tokens = await _signup(api)
    before = await _me(api, tokens)
    r = await _patch(api, tokens, body)
    assert r.status_code == 400 and r.json() == {"error": code}
    assert await _me(api, tokens) == before


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"display_name": None},
        {"display_name": ""},
        {"phone": "+989351234567"},
        {"display_name": "ok", "avatar_key": "avatars/x.jpg"},
        {"payment_card": 4111111111111111},
        {"payment_card": "4" * 33},
        {"iban": "I" * 41},
        [],
    ],
)
async def test_update_schema_violations_are_422_without_echo(api: AuthApi, body: object) -> None:
    tokens = await _signup(api)
    before = await _me(api, tokens)
    r = await _patch(api, tokens, body)
    assert r.status_code == 422 and '"input"' not in r.text
    assert await _me(api, tokens) == before


async def test_update_changes_only_the_caller(api: AuthApi) -> None:
    a = await _signup(api)
    b = await _signup(api, OTHER_PHONE)
    before = await _me(api, b)
    await _patch(api, a, {"display_name": "A2", "payment_card": CARD, "iban": IBAN})
    assert await _me(api, b) == before
    # B never receives A's card or IBAN from any of B's own documents.
    for body in ((await _me(api, b)), (await _export(api, b)).json()):
        assert CARD not in json.dumps(body) and IBAN not in json.dumps(body)


async def test_profile_operations_require_authentication(api: AuthApi) -> None:
    for method, path, body in [
        ("PATCH", "/v1/me", {"display_name": "x"}),
        ("GET", "/v1/me/export", None),
        ("POST", "/v1/me/delete", {"password": "x"}),
    ]:
        r = await api.client.request(method, path, json=body)
        assert r.status_code == 401 and r.json() == {"error": "unauthenticated"}, path


# ---------------------------------------------------------------- export
def _keys(value: object) -> set[str]:
    if isinstance(value, dict):
        return set(value) | {k for v in value.values() for k in _keys(v)}
    if isinstance(value, list):
        return {k for v in value for k in _keys(v)}
    return set()


async def test_export_contains_own_data_and_no_secrets(api: AuthApi) -> None:
    tokens, _ = await api.verified_account()
    await _patch(api, tokens, {"payment_card": CARD, "iban": IBAN})
    await _upload(api, tokens)
    second = (await api.login(device=api.device(name="Tablet"))).json()["tokens"]
    await api.client.post("/v1/auth/logout", headers=api.bearer(second))
    assert (await api.set_email(tokens, "pending@example.org")).status_code == 202
    pending_code = api.mailer.last_code("pending@example.org")

    r = await _export(api, tokens)
    assert r.status_code == 200
    assert r.headers["content-disposition"] == 'attachment; filename="opendong-export.json"'
    assert r.headers["content-type"].startswith("application/json")
    assert r.headers["cache-control"] == "no-store"
    doc = r.json()
    assert set(doc) == {
        "format_version",
        "exported_at",
        "user",
        "sessions",
        "groups",
        "expenses_paid",
        "expense_entries",
        "ledger_lines",
        "transfers",
        "debts",
        "chat_messages",
        "files_uploaded",
        "bearer_requests",
    }
    assert doc["bearer_requests"] == []
    assert doc["chat_messages"] == []
    assert doc["files_uploaded"] == []
    assert doc["groups"] == doc["expenses_paid"] == doc["expense_entries"] == []
    assert doc["ledger_lines"] == doc["transfers"] == doc["debts"] == []
    assert doc["format_version"] == 1
    assert set(doc["user"]) == {
        "id",
        "phone",
        "display_name",
        "email",
        "has_avatar",
        "payment_card",
        "iban",
        "created_at",
        "password_changed_at",
    }
    user = doc["user"]
    assert (user["phone"], user["email"], user["has_avatar"]) == (E164, EMAIL, True)
    assert (user["payment_card"], user["iban"]) == (CARD, IBAN)
    for session in doc["sessions"]:
        assert set(session) == {
            "device_name",
            "platform",
            "created_at",
            "last_seen_at",
            "revoked_at",
        }
    assert {s["device_name"]: s["revoked_at"] is None for s in doc["sessions"]} == {
        "Pixel": True,
        "Tablet": False,
    }
    assert not [k for k in _keys(doc) if any(w in k for w in ("hash", "token", "code", "pending"))]
    ((password_hash, avatar_key),) = await api.sql("SELECT password_hash, avatar_key FROM users")
    for secret in (
        password_hash,
        avatar_key,
        "$argon2",
        "odr1_",
        tokens["access_token"],
        tokens["refresh_token"],
        pending_code,
        "pending@example.org",
        PASSWORD,
    ):
        assert secret not in r.text


async def test_export_has_only_the_callers_sessions(api: AuthApi) -> None:
    a = await _signup(api, device=api.device(name="Phone of A"))
    await _signup(api, OTHER_PHONE, name="Bee", device=api.device(name="Phone of B"))
    doc = (await _export(api, a)).json()
    assert [s["device_name"] for s in doc["sessions"]] == ["Phone of A"]
    assert "Bee" not in json.dumps(doc)


async def test_export_is_limited_to_5_per_hour_per_user(api: AuthApi) -> None:
    a = await _signup(api)
    b = await _signup(api, OTHER_PHONE)
    for _ in range(5):
        assert (await _export(api, a)).status_code == 200
    r = await _export(api, a)
    assert r.status_code == 429 and r.json() == {"error": "rate_limited"}
    assert 0 < int(r.headers["retry-after"]) <= 3600
    assert (await _export(api, b)).status_code == 200


async def test_export_is_503_when_redis_is_down(api: AuthApi) -> None:
    tokens = await _signup(api)
    api.server.connected = False
    r = await _export(api, tokens)
    assert r.status_code == 503 and r.json() == {"error": "unavailable"}


# ---------------------------------------------------------------- delete
async def test_delete_leaves_a_tombstone_and_erases_everything(api: AuthApi) -> None:
    tokens, _ = await api.verified_account()
    await _patch(api, tokens, {"payment_card": CARD, "iban": IBAN})
    await _upload(api, tokens)
    assert (await api.set_email(tokens, "pending@example.org")).status_code == 202
    user_id = (await _me(api, tokens))["id"]
    # One session revoked before the deletion and one still active, plus another user's.
    old = (await api.login(device=api.device(name="Ali's old phone"))).json()["tokens"]
    await api.client.post("/v1/auth/logout", headers=api.bearer(old))
    await _signup(api, OTHER_PHONE, device=api.device(name="Bystander"))
    kept = "SELECT id, device_id FROM sessions ORDER BY id"
    sessions_before = await api.sql(kept)
    hashes = "SELECT token_hash FROM refresh_tokens ORDER BY id"
    hashes_before = await api.sql(hashes)

    r = await _delete(api, tokens)
    assert r.status_code == 204 and r.content == b""
    names = "SELECT device_name FROM sessions WHERE user_id = CAST(:u AS uuid)"
    assert await api.sql(names, u=user_id) == [("",), ("",)]
    others = "SELECT device_name FROM sessions WHERE user_id <> CAST(:u AS uuid)"
    assert await api.sql(others, u=user_id) == [("Bystander",)]
    # Kept for reuse detection.
    assert await api.sql(kept) == sessions_before
    assert await api.sql(hashes) == hashes_before
    ((uid, deleted, *erased),) = await api.sql(
        "SELECT id, deleted_at IS NOT NULL, phone_e164, display_name, avatar_key, payment_card, "
        "iban, email, email_verified_at, pending_email, password_hash FROM users "
        "WHERE id = CAST(:u AS uuid)",
        u=user_id,
    )
    assert str(uid) == user_id and deleted is True
    assert erased == [None] * 9
    live = "SELECT count(*) FROM sessions WHERE revoked_at IS NULL AND user_id = CAST(:u AS uuid)"
    assert await api.sql(live, u=user_id) == [(0,)]
    assert api.store.objects == {}


async def test_delete_revokes_every_way_in_and_frees_the_number(api: AuthApi) -> None:
    device = api.device()
    tokens, device_id = await api.verified_account(device=device)
    other_device = api.device(name="Tablet")
    other = (await api.login(device=other_device)).json()["tokens"]
    old_id = (await _me(api, tokens))["id"]
    assert (await _delete(api, tokens)).status_code == 204

    for pair, did in ((tokens, device_id), (other, other_device["device_id"])):
        assert (await api.client.get("/v1/me", headers=api.bearer(pair))).status_code == 401
        assert (await _export(api, pair)).status_code == 401
        assert (await _patch(api, pair, {"display_name": "x"})).status_code == 401
        assert (await _upload(api, pair)).status_code == 401
        r = await api.refresh(pair["refresh_token"], did)
        assert r.status_code == 401 and r.json() == {"error": "invalid_token"}
    r = await api.login()
    assert r.status_code == 401 and r.json() == {"error": "invalid_credentials"}

    r = await api.signup(name="Newcomer", device=device)
    assert r.status_code == 201 and r.json()["user"]["id"] != old_id
    assert r.json()["user"]["email"] is None and r.json()["user"]["avatar_url"] is None
    assert (await api.login()).status_code == 200
    assert await api.sql("SELECT count(*) FROM users") == [(2,)]


async def test_a_deleted_user_is_refused_even_with_a_live_session_row(api: AuthApi) -> None:
    """The user's deleted_at alone is enough, independent of session revocation."""
    device = api.device()
    tokens = await _signup(api, device=device)
    await api.sql("UPDATE users SET deleted_at = now()")
    assert (await api.client.get("/v1/me", headers=api.bearer(tokens))).status_code == 401
    r = await api.refresh(tokens["refresh_token"], device["device_id"])
    assert r.status_code == 401
    assert (await api.login()).status_code == 401


async def test_delete_revokes_outstanding_email_codes(api: AuthApi) -> None:
    tokens, _ = await api.verified_account()
    assert (await api.recover_request()).status_code == 202
    assert (await api.set_email(tokens, "pending@example.org")).status_code == 202
    assert len([k async for k in api.redis.scan_iter("od:code:*:hash")]) == 2
    assert (await _delete(api, tokens)).status_code == 204
    assert [k async for k in api.redis.scan_iter("od:code:*")] == []


async def test_delete_wrong_password_counts_toward_the_shared_lockout(api: AuthApi) -> None:
    tokens = await _signup(api)
    for _ in range(3):
        r = await _delete(api, tokens, "bad bad bad")
        assert r.status_code == 403 and r.json() == {"error": "wrong_password"}
    for _ in range(2):  # the same counter as the other password confirmations
        r = await api.set_email(tokens, "x@example.org", current_password="bad bad bad")
        assert r.status_code == 403
    r = await _delete(api, tokens)
    assert r.status_code == 429 and int(r.headers["retry-after"]) > 0
    assert await api.sql("SELECT deleted_at FROM users") == [(None,)]
    assert (await api.client.get("/v1/me", headers=api.bearer(tokens))).status_code == 200


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"password": ""},
        {"current_password": PASSWORD},
        {"password": PASSWORD, "confirm_balance": "yes"},
        {"password": PASSWORD, "extra": 1},
    ],
)
async def test_delete_schema_violations_are_422(api: AuthApi, body: dict) -> None:
    tokens = await _signup(api)
    r = await api.client.post("/v1/me/delete", json=body, headers=api.bearer(tokens))
    assert r.status_code == 422 and PASSWORD not in r.text
    assert await api.sql("SELECT deleted_at FROM users") == [(None,)]


async def test_delete_is_503_and_changes_nothing_when_redis_is_down(api: AuthApi) -> None:
    tokens = await _signup(api)
    api.server.connected = False
    assert (await _delete(api, tokens)).status_code == 503
    assert await api.sql("SELECT deleted_at FROM users") == [(None,)]


async def test_delete_succeeds_when_cleanup_fails_after_the_commit(api: AuthApi) -> None:
    tokens = await _signup(api)
    await _upload(api, tokens)
    api.store.fail = True

    async def broken_revoke(purpose, user_id) -> None:
        from app.errors import unavailable

        raise unavailable()

    api.app.state.auth.codes.revoke = broken_revoke
    assert (await _delete(api, tokens)).status_code == 204
    assert await api.sql("SELECT phone_e164, avatar_key FROM users") == [(None, None)]


class _OwesMoney:
    def __init__(self) -> None:
        self.asked: list = []

    async def is_open(self, session, person_id) -> bool:
        self.asked.append(person_id)
        return True


async def test_an_open_state_is_409_unless_confirmed(make_api) -> None:
    guard = _OwesMoney()
    api = await make_api(balance_guard=guard)
    tokens = await _signup(api)
    await _upload(api, tokens)
    # The guard is asked per group.
    r = await api.client.post("/v1/groups", json={"name": "A"}, headers=api.bearer(tokens))
    assert r.status_code == 201, r.text
    r = await _delete(api, tokens)
    assert r.status_code == 409 and r.json() == {"error": "balance_not_zero"}
    assert await api.sql("SELECT deleted_at FROM users") == [(None,)]
    assert len(api.store.objects) == 1
    assert (await api.client.get("/v1/me", headers=api.bearer(tokens))).status_code == 200
    assert (await _delete(api, tokens, confirm_balance=True)).status_code == 204
    assert len(guard.asked) == 2


# Requests that passed authentication just before a deletion committed.
def _delete_after_password_check(api: AuthApi) -> None:
    svc = api.app.state.auth
    confirm = svc._confirm_password

    async def confirm_then_delete(ctx, password):
        phone = await confirm(ctx, password)
        await api.sql(
            "UPDATE users SET phone_e164 = NULL, password_hash = NULL, display_name = NULL, "
            "deleted_at = now()"
        )
        return phone

    svc._confirm_password = confirm_then_delete


async def test_email_set_racing_a_deletion_stores_nothing(api: AuthApi) -> None:
    tokens = await _signup(api)
    _delete_after_password_check(api)
    assert (await api.set_email(tokens)).status_code == 401
    assert await api.sql("SELECT pending_email FROM users") == [(None,)]


async def test_password_change_racing_a_deletion_stores_nothing(api: AuthApi) -> None:
    tokens = await _signup(api)
    _delete_after_password_check(api)
    r = await api.client.post(
        "/v1/me/password",
        json={"current_password": PASSWORD, "new_password": "another good passphrase"},
        headers=api.bearer(tokens),
    )
    assert r.status_code == 401
    assert await api.sql("SELECT password_hash FROM users") == [(None,)]


async def test_login_racing_a_deletion_opens_no_session(api: AuthApi) -> None:
    await _signup(api)
    passwords = api.app.state.auth.passwords
    verify = passwords.verify

    async def verify_then_delete(stored, password):
        ok = await verify(stored, password)
        await api.sql(
            "UPDATE users SET phone_e164 = NULL, password_hash = NULL, display_name = NULL, "
            "deleted_at = now()"
        )
        return ok

    passwords.verify = verify_then_delete
    sessions = await api.sql("SELECT count(*) FROM sessions")
    r = await api.login()
    assert r.status_code == 401 and r.json() == {"error": "invalid_credentials"}
    assert await api.sql("SELECT count(*) FROM sessions") == sessions


async def test_email_verify_racing_a_deletion_promotes_nothing(api: AuthApi) -> None:
    tokens = await _signup(api)
    assert (await api.set_email(tokens)).status_code == 202
    code = api.mailer.last_code(EMAIL)
    codes = api.app.state.auth.codes
    check = codes.check

    async def check_then_delete(purpose, user_id, raw) -> bool:
        ok = await check(purpose, user_id, raw)
        # pending_email is left in place so that only the deleted_at condition can stop this.
        await api.sql("UPDATE users SET deleted_at = now()")
        return ok

    codes.check = check_then_delete
    assert (await api.verify_email_code(tokens, code)).status_code == 401
    assert await api.sql("SELECT email, email_verified_at FROM users") == [(None, None)]


async def test_login_and_a_refresh_of_the_same_device_do_not_deadlock(
    api: AuthApi, app_sessionmaker
) -> None:
    """A refresh locks its session, then inserts a token, which needs KEY SHARE on the user
    row. A login on that device locks the user row, then revokes that session."""
    device = api.device()
    tokens = await _signup(api, device=device)
    user_id = uuid.UUID((await _me(api, tokens))["id"])
    waiting = (
        "SELECT count(*) FROM pg_stat_activity "
        "WHERE datname = current_database() AND usename = 'opendong_app' "
        "AND wait_event_type = 'Lock'"
    )
    async with user_session(user_id, sessionmaker=app_sessionmaker) as s:
        session_id = (await s.execute(text("SELECT id FROM sessions FOR UPDATE"))).scalar_one()
        login = asyncio.create_task(api.login(device=device))
        async with asyncio.timeout(10):
            while await api.sql(waiting) == [(0,)]:  # noqa: ASYNC110 - polls the DB
                await asyncio.sleep(0.02)
        await s.execute(
            text(
                "INSERT INTO refresh_tokens (session_id, user_id, token_hash, expires_at) "
                "VALUES (:s, :u, :h, now() + interval '1 day')"
            ),
            {"s": session_id, "u": user_id, "h": uuid.uuid4().bytes},
        )
    assert (await login).status_code == 200


# ---------------------------------------------------------------- RLS (as opendong_app)
async def test_app_role_cannot_read_update_or_delete_another_user(
    api: AuthApi, app_sessionmaker
) -> None:
    a_tokens = await _signup(api)
    b_tokens = await _signup(api, OTHER_PHONE)
    await _patch(api, b_tokens, {"payment_card": CARD, "iban": IBAN})
    await _upload(api, b_tokens)
    a = uuid.UUID((await _me(api, a_tokens))["id"])
    b = uuid.UUID((await _me(api, b_tokens))["id"])
    before = await api.sql("SELECT * FROM users WHERE id = :b", b=b)
    async with user_session(a, sessionmaker=app_sessionmaker) as s:
        query = "SELECT payment_card, iban, avatar_key FROM users WHERE id = :b"
        assert (await s.execute(text(query), {"b": b})).all() == []
        assert (await s.execute(text("SELECT id FROM users"))).scalars().all() == [a]
        for statement in (
            "UPDATE users SET payment_card = NULL, iban = NULL, avatar_key = 'x' WHERE id = :b",
            "UPDATE users SET phone_e164 = NULL, password_hash = NULL, deleted_at = now() "
            "WHERE id = :b",
            "UPDATE sessions SET revoked_at = now() WHERE user_id = :b",
        ):
            assert (await s.execute(text(statement), {"b": b})).rowcount == 0
    with pytest.raises(DBAPIError, match="permission denied"):
        async with user_session(a, sessionmaker=app_sessionmaker) as s:
            await s.execute(text("DELETE FROM users WHERE id = :a"), {"a": a})
    assert await api.sql("SELECT * FROM users WHERE id = :b", b=b) == before


# ---------------------------------------------------------------- PII in logs
async def test_profile_operations_log_no_personal_data(
    api: AuthApi, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    tokens, _ = await api.verified_account()
    caplog.clear()
    name = "Zebulon Quixote"
    file_name = "zebulon-home-address.png"
    image = png_with_metadata()
    headers = api.bearer(tokens)

    assert (
        await _patch(api, tokens, {"display_name": name, "payment_card": CARD, "iban": IBAN})
    ).status_code == 200
    assert (await _patch(api, tokens, {"payment_card": "4111111111111112"})).status_code == 400
    assert (await _patch(api, tokens, {"iban": [IBAN]})).status_code == 422
    r = await api.client.put(
        "/v1/me/avatar", files={"file": (file_name, image, "image/png")}, headers=headers
    )
    assert r.status_code == 200
    r = await api.client.put(
        "/v1/me/avatar", files={"file": (file_name, b"nonsense", "image/png")}, headers=headers
    )
    assert r.status_code == 400
    (key,) = api.store.objects
    jpeg = api.store.objects[key][0]
    api.store.fail = True  # the failure paths log too
    assert (await api.client.delete("/v1/me/avatar", headers=headers)).status_code == 204
    api.store.fail = False
    await _upload(api, tokens)
    assert (await _export(api, tokens)).status_code == 200
    assert (await _delete(api, tokens, "bad bad bad")).status_code == 403
    api.store.fail = True
    assert (await _delete(api, tokens)).status_code == 204

    # The test client's own request log is not the server's.
    logged = "\n".join(
        f"{r.getMessage()} {r.exc_text or ''}" for r in caplog.records if r.name != "httpx"
    )
    assert "will retry" in logged  # the capture works
    for secret in (
        name,
        "Quixote",
        file_name,
        CARD,
        "4111111111111112",
        IBAN,
        EMAIL,
        PHONE,
        E164,
        PASSWORD,
        "bad bad bad",
        key,
        "SecretCameraOwner",
        repr(image[:16]),
        repr(jpeg[:16]),
    ):
        assert secret not in logged
