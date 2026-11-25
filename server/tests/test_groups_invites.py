"""Invite codes, phone invites, their limits, and what the logs must not hold (ADR-0004)."""

import asyncio
import hashlib
import hmac
import logging
import re

import pytest

from app.auth.setup import StartupConfigError
from app.groups.codes import ALPHABET, InviteCodes, build_invite_codes, normalise_code
from app.settings import Settings
from tests.conftest import INVITE_KEY, AuthApi
from tests.groups_helpers import UNKNOWN, User, Users, error

INVALID = (404, "invalid_invite")
INVITE_KEYS = {"id", "kind", "phone", "max_uses", "uses", "expires_at", "created_at"}
NEW_PHONE = "09359998877"
NEW_E164 = "+989359998877"


@pytest.fixture
def users(api: AuthApi) -> Users:
    return Users(api)


async def _setup(users: Users) -> tuple[User, User, dict]:
    admin, guest = await users.new("admin"), await users.new("guest")
    return admin, guest, await admin.create_group("Trip")


async def _preview(user: User, code: str):
    return await user.post("/v1/invites/preview", {"code": code})


async def _accept(user: User, code: str):
    return await user.post("/v1/invites/accept", {"code": code})


async def _mine(user: User) -> list[dict]:
    r = await user.get("/v1/me/invites")
    assert r.status_code == 200
    return r.json()


# ---------------------------------------------------------------- codes
def test_normalise_code() -> None:
    assert normalise_code("abcde-fghjk") == "ABCDEFGHJK"
    assert normalise_code(" ABCDE FGHJK ") == "ABCDEFGHJK"
    assert normalise_code("iIlLoO0000") == "1111000000"
    for bad in (
        "",
        "ABCDEFGHJ",
        "ABCDEFGHJKM",
        "ABCDEFGHJU",
        "ABCDEFGHJ_",
        "ABCDEFGHJ\t",
        "ABCDEFGHJı",  # dotless i upper-cases to I
        "۱۲۳۴۵۶۷۸۹۰",
    ):
        assert normalise_code(bad) is None, bad


def test_new_codes_and_hash() -> None:
    codes = InviteCodes(INVITE_KEY.encode())
    made = {codes.new() for _ in range(200)}
    assert len(made) == 200 and all(len(c) == 10 and set(c) <= set(ALPHABET) for c in made)
    expected = hmac.new(INVITE_KEY.encode(), b"ABCDEFGHJK", hashlib.sha256).digest()
    assert codes.hash("ABCDEFGHJK") == expected


def test_invite_key_is_required_long_and_secret(tmp_path, monkeypatch) -> None:
    url = "postgresql://u:p@127.0.0.1:1/db"
    monkeypatch.delenv("OPENDONG_INVITE_CODE_KEY", raising=False)
    with pytest.raises(StartupConfigError, match="INVITE_CODE_KEY .* is required"):
        build_invite_codes(Settings(database_url=url))
    short = "only-31-bytes-xxxxxxxxxxxxxxxxx"
    assert len(short) == 31
    with pytest.raises(StartupConfigError, match="at least 32 bytes") as info:
        build_invite_codes(Settings(database_url=url, invite_code_key=short))
    assert short not in str(info.value)
    settings = Settings(database_url=url, invite_code_key=INVITE_KEY)
    assert INVITE_KEY not in repr(settings)
    secret = tmp_path / "key"
    secret.write_text(INVITE_KEY + "\n")
    monkeypatch.setenv("OPENDONG_INVITE_CODE_KEY_FILE", str(secret))
    from_file = build_invite_codes(Settings(database_url=url))
    assert from_file.hash("0" * 10) == build_invite_codes(settings).hash("0" * 10)


async def test_server_does_not_start_without_the_key(make_api) -> None:
    with pytest.raises(StartupConfigError, match="INVITE_CODE_KEY"):
        await make_api(invite_code_key=None)


async def test_code_create_preview_accept(api: AuthApi, users: Users) -> None:
    admin, guest, group = await _setup(users)
    created = await admin.code(group)
    assert set(created) == INVITE_KEYS | {"code"}
    assert re.fullmatch(f"[{ALPHABET}]{{5}}-[{ALPHABET}]{{5}}", created["code"])
    assert (created["kind"], created["phone"], created["uses"]) == ("code", None, 0)
    ((stored, days),) = await api.sql(
        "SELECT code_hash, round(extract(epoch FROM expires_at - created_at) / 86400) "
        "FROM group_invites"
    )
    plain = created["code"].replace("-", "")
    assert stored == hmac.new(INVITE_KEY.encode(), plain.encode(), hashlib.sha256).digest()
    assert days == 7
    row = await api.sql("SELECT row_to_json(i)::text FROM group_invites i")
    assert plain not in row[0][0]

    listed = (await admin.get(f"/v1/groups/{group['id']}/invites")).json()
    assert listed == [{k: v for k, v in created.items() if k != "code"}]

    typed = f"  {created['code'].lower().replace('-', ' ')}  "
    r = await _preview(guest, typed)
    assert r.status_code == 200
    assert r.json() == {
        "group_name": "Trip",
        "member_count": 1,
        "expires_at": created["expires_at"],
        "already_member": False,
    }
    r = await _accept(guest, typed)
    assert r.status_code == 200
    assert (r.json()["id"], r.json()["my_role"], r.json()["member_count"]) == (
        group["id"],
        "member",
        2,
    )
    me = (await guest.people(group))[r.json()["my_person_id"]]
    assert me["weight_permille"] == 1000 and me["bearer_person_id"] == me["id"]
    # Already a member: 200 and nothing is used.
    assert (await _accept(guest, typed)).json()["my_person_id"] == me["id"]
    assert (await _accept(admin, typed)).status_code == 200
    assert (await _preview(guest, typed)).json()["already_member"] is True
    assert (await admin.get(f"/v1/groups/{group['id']}/invites")).json()[0]["uses"] == 1


@pytest.mark.parametrize("state", ["expired", "revoked", "used_up", "wrong", "malformed"])
async def test_dead_codes_answer_alike(api: AuthApi, users: Users, state: str) -> None:
    admin, guest, group = await _setup(users)
    created = await admin.code(group, 1)
    code = created["code"]
    if state == "expired":
        await api.sql("UPDATE group_invites SET expires_at = now() - interval '1 second'")
    elif state == "revoked":
        url = f"/v1/groups/{group['id']}/invites/{created['id']}"
        assert (await admin.delete(url)).status_code == 204
        assert (await admin.delete(url)).status_code == 204  # idempotent
    elif state == "used_up":
        assert (await _accept(await users.new(), code)).status_code == 200
    elif state == "wrong":
        code = "00000-00000"
    else:
        code = "not a code!"
    for response in (await _preview(guest, code), await _accept(guest, code)):
        assert error(response) == INVALID
    assert (await guest.get("/v1/groups")).json() == []
    if state not in ("wrong", "malformed"):
        assert (await admin.get(f"/v1/groups/{group['id']}/invites")).json() == []
        # Revoking an expired or used-up invite still answers 204.
        url = f"/v1/groups/{group['id']}/invites/{created['id']}"
        assert (await admin.delete(url)).status_code == 204


async def test_invite_schemas_and_unknown_revoke(users: Users) -> None:
    admin, _, group = await _setup(users)
    url = f"/v1/groups/{group['id']}/invites"
    for body in ({"max_uses": 0}, {"max_uses": 51}, {"max_uses": "5"}, {"x": 1}, None):
        assert (await admin.post(url, body)).status_code == 422
    assert (await admin.post(url, {})).json()["max_uses"] == 10
    assert error(await admin.delete(f"{url}/{UNKNOWN}")) == (404, "not_found")
    for body in ({}, {"code": ""}, {"code": "x" * 33}):
        assert (await admin.post("/v1/invites/accept", body)).status_code == 422


async def test_concurrent_redeem_of_a_single_use_code(api: AuthApi, users: Users) -> None:
    admin = await users.new()
    group = await admin.create_group()
    guests = [await users.new() for _ in range(6)]
    code = (await admin.code(group, 1))["code"]
    results = await asyncio.gather(*[_accept(g, code) for g in guests])
    assert sorted(r.status_code for r in results) == [200] + [404] * 5
    assert await api.sql("SELECT uses FROM group_invites") == [(1,)]
    assert await api.sql("SELECT count(*) FROM group_people") == [(2,)]


async def test_one_user_redeeming_in_parallel_joins_once(api: AuthApi, users: Users) -> None:
    admin, guest, group = await _setup(users)
    code = (await admin.code(group))["code"]
    results = await asyncio.gather(*[_accept(guest, code) for _ in range(4)])
    assert [r.status_code for r in results] == [200] * 4
    assert await api.sql("SELECT uses FROM group_invites") == [(1,)]


# ---------------------------------------------------------------- limits
async def test_failed_codes_are_limited_per_user(users: Users) -> None:
    admin, guest, group = await _setup(users)
    code = (await admin.code(group))["code"]
    # Successes never count.
    for _ in range(15):
        assert (await _preview(guest, code)).status_code == 200
    for i in range(10):
        call = _preview if i % 2 else _accept
        wrong = "00000-00000" if i < 8 else "bad"
        assert error(await call(guest, wrong)) == INVALID
    for call in (_preview, _accept):
        r = await call(guest, "00000-00000")
        assert error(r) == (429, "rate_limited") and int(r.headers["retry-after"]) > 0
        assert (await call(guest, code)).status_code == 429  # even the right code now
    assert (await _preview(admin, code)).status_code == 200  # another user


async def test_failed_codes_are_limited_per_ip(users: Users) -> None:
    guests = [await users.new() for _ in range(4)]
    for guest in guests[:3]:
        for _ in range(10):
            assert error(await _accept(guest, "00000-00000")) == INVALID
    r = await _accept(guests[3], "00000-00000")
    assert error(r) == (429, "rate_limited")
    # The refused attempt is not held against the user.
    assert await guests[3].api.redis.get(f"od:rl:invite-fail:usr:{guests[3].id}") == "0"


async def test_parallel_guesses_cannot_pass_the_limit(users: Users) -> None:
    guest = await users.new()
    results = await asyncio.gather(*[_accept(guest, "00000-00000") for _ in range(25)])
    assert sorted(r.status_code for r in results) == [404] * 10 + [429] * 15


async def test_invite_routes_fail_closed_without_redis(api: AuthApi, users: Users) -> None:
    admin, guest, group = await _setup(users)
    code = (await admin.code(group))["code"]
    api.server.connected = False
    for response in (
        await _preview(guest, code),
        await _accept(guest, code),
        await admin.post(f"/v1/groups/{group['id']}/invites", {}),
        await admin.phone_invite(group, NEW_PHONE),
    ):
        assert error(response) == (503, "unavailable")
    assert await api.sql("SELECT count(*), sum(uses) FROM group_invites") == [(1, 0)]
    assert await api.sql("SELECT count(*) FROM group_people") == [(1,)]


async def test_invite_creation_rate_limit_per_group(users: Users) -> None:
    admin, _, group = await _setup(users)
    url = f"/v1/groups/{group['id']}/invites"
    for _ in range(20):
        created = (await admin.code(group))["id"]
        assert (await admin.delete(f"{url}/{created}")).status_code == 204
    assert error(await admin.post(url, {})) == (429, "rate_limited")
    other = await admin.create_group()
    await admin.code(other)


async def test_phone_invite_rate_limit_per_group(users: Users) -> None:
    admin, _, group = await _setup(users)
    for _ in range(20):
        assert (await admin.phone_invite(group, NEW_PHONE)).status_code == 202
    assert error(await admin.phone_invite(group, NEW_PHONE)) == (429, "rate_limited")


async def test_20_active_codes_per_group(api: AuthApi, users: Users) -> None:
    admin, _, group = await _setup(users)
    url = f"/v1/groups/{group['id']}/invites"
    assert (await admin.phone_invite(group, NEW_PHONE)).status_code == 202
    ids = [(await admin.code(group))["id"] for _ in range(18)]
    # Two more active codes without spending the hourly creation limit.
    await api.sql(
        "INSERT INTO group_invites (group_id, kind, code_hash, max_uses, created_by_person_id, "
        "expires_at) SELECT group_id, 'code', sha256(code_hash || n::text::bytea), max_uses, "
        "created_by_person_id, expires_at FROM group_invites, generate_series(1, 2) n "
        "WHERE id = CAST(:i AS uuid) RETURNING id",
        i=ids[0],
    )
    assert error(await admin.post(url, {})) == (409, "limit_reached")
    # Phone invites are not counted: always 202, whatever the group's codes.
    assert (await admin.phone_invite(group, "09121111111")).status_code == 202
    assert (await admin.delete(f"{url}/{ids[0]}")).status_code == 204
    assert (await admin.post(url, {})).status_code == 201
    active = (
        "SELECT kind, count(*) FROM group_invites WHERE revoked_at IS NULL GROUP BY 1 ORDER BY 1"
    )
    assert await api.sql(active) == [("code", 20), ("phone", 2)]


@pytest.mark.parametrize("how", ["leave", "removal", "demotion"])
async def test_invites_die_with_their_admin(api: AuthApi, users: Users, how: str) -> None:
    admin, _, group = await _setup(users)
    other = await users.new()
    other_person = (await other.join(admin, group))["my_person_id"]
    assert (await admin.person(group, other_person, role="admin")).status_code == 200
    code = (await other.code(group))["code"]
    assert (await other.phone_invite(group, NEW_PHONE)).status_code == 202
    kept = (await admin.code(group))["code"]
    if how == "leave":
        assert (await other.leave(group)).status_code == 204
    elif how == "removal":
        assert (await admin.remove(group, other_person)).status_code == 204
    else:
        assert (await admin.person(group, other_person, role="member")).status_code == 200
    late = await users.new()
    assert error(await _accept(late, code)) == (404, "invalid_invite")
    assert (await _preview(late, kept)).status_code == 200
    open_phone = "SELECT count(*) FROM group_invites WHERE kind = 'phone' AND revoked_at IS NULL"
    assert await api.sql(open_phone) == [(0,)]


# ---------------------------------------------------------------- phone invites
async def test_phone_invite_always_answers_the_same(api: AuthApi, users: Users) -> None:
    admin, known, group = await _setup(users)
    member = await users.new()
    await member.join(admin, group)
    answers = [
        await admin.phone_invite(group, NEW_PHONE),  # no account
        await admin.phone_invite(group, known.phone),  # an account
        await admin.phone_invite(group, member.phone),  # already a member
        await admin.phone_invite(group, admin.phone),  # the caller
        await admin.phone_invite(group, known.phone),  # again
    ]
    assert {(r.status_code, r.content) for r in answers} == {(202, b"")}
    assert len({tuple(sorted(r.headers.items())) for r in answers}) == 1
    count = "SELECT count(*) FROM group_invites WHERE kind = 'phone'"
    assert await api.sql(count) == [(4,)]
    for bad in ("123", "abcdefgh"):
        assert error(await admin.phone_invite(group, bad)) == (400, "invalid_phone")
    url = f"/v1/groups/{group['id']}/phone-invites"
    for body in ({}, {"phone": "1"}, {"phone": NEW_PHONE, "x": 1}):
        assert (await admin.post(url, body)).status_code == 422


async def test_phone_invite_is_normalised_listed_and_refreshed(api: AuthApi, users: Users) -> None:
    admin, _, group = await _setup(users)
    assert (await admin.phone_invite(group, "۰۹۳۵ ۹۹۹ ۸۸۷۷")).status_code == 202
    (first,) = (await admin.get(f"/v1/groups/{group['id']}/invites")).json()
    assert set(first) == INVITE_KEYS
    assert (first["kind"], first["phone"], first["max_uses"], first["uses"]) == (
        "phone",
        NEW_E164,
        1,
        0,
    )
    await api.sql("UPDATE group_invites SET expires_at = now() + interval '1 day'")
    assert (await admin.phone_invite(group, NEW_E164)).status_code == 202
    (second,) = (await admin.get(f"/v1/groups/{group['id']}/invites")).json()
    assert second["id"] == first["id"] and second["expires_at"] >= first["expires_at"]
    ((days,),) = await api.sql(
        "SELECT round(extract(epoch FROM expires_at - now()) / 86400) FROM group_invites"
    )
    assert days == 30


async def test_phone_invite_visible_after_signup_and_accept(users: Users) -> None:
    admin, bystander, group = await _setup(users)
    assert (await admin.phone_invite(group, NEW_PHONE)).status_code == 202
    invitee = await users.new("late", phone=NEW_E164)
    (invite,) = await _mine(invitee)
    assert set(invite) == {"id", "group_name", "invited_by", "expires_at"}
    assert (invite["group_name"], invite["invited_by"]) == ("Trip", "admin")
    accept = f"/v1/me/invites/{invite['id']}/accept"
    # Someone else's invite.
    assert await _mine(bystander) == []
    assert error(await bystander.post(accept)) == INVALID
    assert error(await bystander.post(f"/v1/me/invites/{invite['id']}/decline")) == INVALID
    r = await invitee.post(accept)
    assert r.status_code == 200
    assert (r.json()["id"], r.json()["my_role"]) == (group["id"], "member")
    assert await _mine(invitee) == []
    assert (await admin.get(f"/v1/groups/{group['id']}/invites")).json() == [
        i
        for i in (await admin.get(f"/v1/groups/{group['id']}/invites")).json()
        if i["kind"] == "code"
    ]
    # A repeated accept succeeds while a member; after leaving the invite is spent.
    assert (await invitee.post(accept)).json()["my_person_id"] == r.json()["my_person_id"]
    assert (await invitee.leave(group)).status_code == 204
    assert error(await invitee.post(accept)) == INVALID
    # A new invitation works again.
    assert (await admin.phone_invite(group, NEW_PHONE)).status_code == 202
    assert [i["id"] for i in await _mine(invitee)] == [invite["id"]]
    assert (await invitee.post(accept)).status_code == 200


async def test_accepting_while_already_a_member_clears_the_invite(users: Users) -> None:
    admin, guest, group = await _setup(users)
    assert (await admin.phone_invite(group, guest.phone)).status_code == 202
    (invite,) = await _mine(guest)
    await guest.join(admin, group)
    r = await guest.post(f"/v1/me/invites/{invite['id']}/accept")
    assert r.status_code == 200 and r.json()["member_count"] == 2
    assert await _mine(guest) == []


async def test_decline(users: Users) -> None:
    admin, guest, group = await _setup(users)
    assert (await admin.phone_invite(group, guest.phone)).status_code == 202
    (invite,) = await _mine(guest)
    base = f"/v1/me/invites/{invite['id']}"
    r = await guest.post(base + "/decline")
    assert r.status_code == 204 and r.content == b""
    assert await _mine(guest) == []
    assert error(await guest.post(base + "/accept")) == INVALID
    assert error(await guest.post(base + "/decline")) == INVALID
    # The admin cannot tell: the invite stays listed as before.
    listed = (await admin.get(f"/v1/groups/{group['id']}/invites")).json()
    assert [i["id"] for i in listed] == [invite["id"]]
    assert (await admin.phone_invite(group, guest.phone)).status_code == 202
    assert len(await _mine(guest)) == 1


@pytest.mark.parametrize("state", ["expired", "revoked", "unknown", "code_invite"])
async def test_dead_phone_invites(api: AuthApi, users: Users, state: str) -> None:
    admin, guest, group = await _setup(users)
    assert (await admin.phone_invite(group, guest.phone)).status_code == 202
    (invite,) = await _mine(guest)
    invite_id = invite["id"]
    if state == "expired":
        await api.sql("UPDATE group_invites SET expires_at = now() - interval '1 second'")
    elif state == "revoked":
        url = f"/v1/groups/{group['id']}/invites/{invite_id}"
        assert (await admin.delete(url)).status_code == 204
    elif state == "unknown":
        invite_id = UNKNOWN
    else:
        invite_id = (await admin.code(group))["id"]
    for action in ("accept", "decline"):
        assert error(await guest.post(f"/v1/me/invites/{invite_id}/{action}")) == INVALID
    assert (await guest.get("/v1/groups")).json() == []


async def test_my_invites_newest_first_and_gone_with_the_inviter(
    api: AuthApi, users: Users
) -> None:
    admin, guest, group = await _setup(users)
    second = await admin.create_group("Home")
    for g in (group, second):
        assert (await admin.phone_invite(g, guest.phone)).status_code == 202
    assert [i["group_name"] for i in await _mine(guest)] == ["Home", "Trip"]
    helper = await users.new("helper")
    await helper.join(admin, group)
    assert (await admin.delete_account()).status_code == 204
    # "Home" lost its only member; in "Trip" the deleted admin's invites were revoked.
    assert await _mine(guest) == []


async def test_a_phone_invite_is_spent_by_one_of_parallel_accepts(
    api: AuthApi, users: Users
) -> None:
    admin, guest, group = await _setup(users)
    assert (await admin.phone_invite(group, guest.phone)).status_code == 202
    (invite,) = await _mine(guest)
    url = f"/v1/me/invites/{invite['id']}/accept"
    results = await asyncio.gather(*[guest.post(url) for _ in range(4)])
    assert [r.status_code for r in results] == [200] * 4
    assert await api.sql("SELECT count(*) FROM group_people") == [(2,)]


# ---------------------------------------------------------------- PII in logs
async def test_group_operations_log_no_personal_data(
    api: AuthApi, users: Users, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    admin = await users.new("Zebulon Quixote", phone="+989127776655")
    guest = await users.new("Ophelia Marlowe", phone="+989126665544")
    caplog.clear()
    group = await admin.create_group("Secret Hideout")
    created = await admin.code(group)
    code = created["code"]
    await _preview(guest, code)
    await _accept(guest, code)
    await _accept(guest, "ZZZZZ-ZZZZZ")
    await _accept(guest, "my-bad-code!")
    assert (await admin.phone_invite(group, NEW_PHONE)).status_code == 202
    assert (await admin.phone_invite(group, "0000 invalid 4242")).status_code == 400
    invitee = await users.new("Late Larkin", phone=NEW_E164)
    (invite,) = await _mine(invitee)
    await invitee.post(f"/v1/me/invites/{invite['id']}/accept")
    await admin.dependent(group, "Tiny Tobias")
    await admin.post("/v1/invites/accept", {"code": [code]})

    logged = "\n".join(
        f"{r.getMessage()} {r.exc_text or ''}" for r in caplog.records if r.name != "httpx"
    )
    assert "invite code created" in logged and "phone invite stored" in logged  # capture works
    stored = await api.sql("SELECT encode(code_hash, 'hex') FROM group_invites WHERE kind='code'")
    for secret in (
        "Zebulon",
        "Ophelia",
        "Larkin",
        "Tobias",
        "Hideout",
        code,
        code.replace("-", ""),
        "ZZZZZ",
        "my-bad-code",
        "9127776655",
        "9126665544",
        "9359998877",
        "4242",
        INVITE_KEY,
        stored[0][0],
    ):
        assert secret not in logged, secret
