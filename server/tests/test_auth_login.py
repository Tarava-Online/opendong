"""Sign-up, login, lockout, per-IP limits, client address, Redis outage."""

import asyncio
import ipaddress
import uuid

import pytest

from app.auth import clientip, passwords
from app.auth.passwords import PasswordService
from app.auth.setup import StartupConfigError, build_client_ip_header
from app.settings import Settings
from tests.conftest import PASSWORD, PHONE, AuthApi

INVALID_CREDENTIALS = {"error": "invalid_credentials"}


async def test_signup_happy_path(api: AuthApi) -> None:
    r = await api.signup()
    assert r.status_code == 201
    body = r.json()
    assert set(body) == {"tokens", "user"}
    tokens = body["tokens"]
    assert tokens["token_type"] == "Bearer" and tokens["expires_in"] == 600
    assert tokens["refresh_token"].startswith("odr1_")
    assert tokens["refresh_expires_in"] == 30 * 24 * 3600
    assert body["user"]["phone"] == "+989121234567"
    assert body["user"]["avatar_url"] is None
    me = await api.client.get("/v1/me", headers=api.bearer(tokens))
    assert me.status_code == 200 and me.json()["id"] == body["user"]["id"]


async def test_signup_returns_only_tokens_and_user_with_no_email(api: AuthApi) -> None:
    r = await api.signup()
    assert r.status_code == 201
    assert "recovery" not in r.text.lower()
    user = r.json()["user"]
    assert user["email"] is None and user["pending_email"] is None
    assert api.mailer.sent == []  # nothing is mailed at sign-up


async def test_signup_taken_number_is_409(api: AuthApi) -> None:
    assert (await api.signup()).status_code == 201
    r = await api.signup(phone="+98 912 123 4567")
    assert r.status_code == 409
    assert r.json() == {"error": "phone_unavailable"}


@pytest.mark.parametrize("phone", ["12", "abcdefgh", "0912123", "09121234567;ext=1", "CALL-ME-NOW"])
async def test_signup_invalid_phone(api: AuthApi, phone: str) -> None:
    r = await api.signup(phone=phone)
    assert r.status_code in (400, 422)
    if r.status_code == 400:
        assert r.json() == {"error": "invalid_phone"}


async def test_signup_invalid_phone_is_400(api: AuthApi) -> None:
    r = await api.signup(phone="0912123")
    assert r.status_code == 400
    assert r.json() == {"error": "invalid_phone"}


@pytest.mark.parametrize(
    "password",
    ["short7!", "09121234567", "989121234567", "+989121234567"[1:], "۰۹۱۲۱۲۳۴۵۶۷", "x" * 129],
)
async def test_signup_weak_password(api: AuthApi, password: str) -> None:
    r = await api.signup(password=password)
    assert r.status_code == 400
    assert r.json() == {"error": "weak_password"}


async def test_signup_persian_digits_normalise_to_e164(api: AuthApi) -> None:
    r = await api.signup(phone="۰۹۱۲۱۲۳۴۵۶۷")
    assert r.status_code == 201
    assert r.json()["user"]["phone"] == "+989121234567"
    # Arabic-Indic digits reach the same account.
    assert (await api.login(phone="٠٩١٢١٢٣٤٥٦٧")).status_code == 200


async def test_signup_validation_error_does_not_echo_password(api: AuthApi) -> None:
    r = await api.client.post(
        "/v1/auth/signup", json={"phone": PHONE, "password": "secret-pass-1", "bogus": 1}
    )
    assert r.status_code == 422
    assert "secret-pass-1" not in r.text


async def test_signup_hash_uses_rfc9106_low_memory_profile() -> None:
    service = PasswordService()
    assert "$argon2id$" in service.dummy_hash
    assert "m=65536,t=3,p=4" in service.dummy_hash
    assert not service.needs_rehash(service.dummy_hash)
    assert passwords.MAX_LENGTH == 128


async def test_login_ok(api: AuthApi) -> None:
    await api.signup()
    r = await api.login(phone="+989121234567")
    assert r.status_code == 200
    assert r.json()["user"]["phone"] == "+989121234567"
    assert r.json()["tokens"]["refresh_token"].startswith("odr1_")


async def test_login_failures_are_indistinguishable(api: AuthApi) -> None:
    await api.signup()
    wrong = await api.login(password="wrong password")
    unknown = await api.login(phone="09129999999")
    invalid_number = await api.login(phone="not a number")
    for r in (wrong, unknown, invalid_number):
        assert r.status_code == 401
        assert r.json() == INVALID_CREDENTIALS
    assert wrong.text == unknown.text == invalid_number.text


async def test_login_unknown_number_verifies_against_dummy_hash(
    api: AuthApi, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = api.app.state.auth.passwords
    seen: list[str] = []
    original = service.verify

    async def spy(stored_hash: str, secret: str) -> bool:
        seen.append(stored_hash)
        return await original(stored_hash, secret)

    monkeypatch.setattr(service, "verify", spy)
    r = await api.login(phone="09129999999")
    assert r.status_code == 401
    assert seen == [service.dummy_hash]


async def test_login_rehashes_outdated_parameters(api: AuthApi) -> None:
    await api.signup()
    old = passwords.PasswordHasher(time_cost=1, memory_cost=8, parallelism=1, hash_len=16)
    stale = old.hash(PASSWORD)
    await api.sql("UPDATE users SET password_hash = :h", h=stale)
    assert (await api.login()).status_code == 200
    (current,) = (await api.sql("SELECT password_hash FROM users"))[0]
    assert current != stale and not api.app.state.auth.passwords.needs_rehash(current)


async def _fail(api: AuthApi, phone: str, times: int) -> None:
    for _ in range(times):
        r = await api.login(phone=phone, password="wrong password")
        assert r.status_code == 401


async def test_lockout_after_five_failures(api: AuthApi) -> None:
    await api.signup()
    await _fail(api, PHONE, 5)
    r = await api.login(password="wrong password")
    assert r.status_code == 429
    assert r.json() == {"error": "rate_limited"}
    assert 0 < int(r.headers["retry-after"]) <= 60
    # Even the right password is refused while locked.
    assert (await api.login()).status_code == 429


async def test_lockout_applies_to_unknown_numbers(api: AuthApi) -> None:
    await _fail(api, "09129999999", 5)
    r = await api.login(phone="09129999999")
    assert r.status_code == 429
    assert int(r.headers["retry-after"]) > 0


async def test_lockout_doubles_then_success_resets(api: AuthApi) -> None:
    await api.signup()
    await _fail(api, PHONE, 5)
    first = await api.login()
    assert first.status_code == 429 and int(first.headers["retry-after"]) <= 60
    # Simulate the 60 s passing, then fail once more: the lock doubles.
    keys = await api.redis.keys("od:lock:num:*:until")
    assert len(keys) == 1
    await api.redis.delete(keys[0])
    await _fail(api, PHONE, 1)
    second = await api.login()
    assert second.status_code == 429
    assert 60 < int(second.headers["retry-after"]) <= 120
    # After the lock ends a correct login succeeds and clears the counters.
    await api.redis.delete(keys[0])
    assert (await api.login()).status_code == 200
    assert await api.redis.keys("od:lock:num:*") == []
    await _fail(api, PHONE, 4)
    assert (await api.login()).status_code == 200


async def test_login_per_ip_limit(make_api) -> None:
    api = await make_api()
    for i in range(20):
        r = await api.login(phone=f"0912999{i:04d}")
        assert r.status_code == 401
    r = await api.login(phone="09129990099")
    assert r.status_code == 429
    assert int(r.headers["retry-after"]) > 0
    # Another client address has its own budget.
    other = await make_api(client_addr=("203.0.113.77", 1))
    assert (await other.login(phone="09129990099")).status_code == 401


async def test_signup_per_ip_limit(api: AuthApi) -> None:
    for i in range(5):
        assert (await api.signup(phone=f"0912888{i:04d}")).status_code == 201
    r = await api.signup(phone="09128880099")
    assert r.status_code == 429 and int(r.headers["retry-after"]) > 0


async def test_xff_spoof_ignored_with_zero_hops(make_api) -> None:
    api = await make_api(trusted_proxy_hops=0)
    for i in range(20):
        r = await api.login(phone=f"0912777{i:04d}", headers={"X-Forwarded-For": f"198.51.100.{i}"})
        assert r.status_code == 401
    r = await api.login(phone="09127770099", headers={"X-Forwarded-For": "198.51.100.200"})
    assert r.status_code == 429


async def test_xff_counted_from_the_right_with_one_hop(make_api) -> None:
    api = await make_api(trusted_proxy_hops=1)
    # Left-most entry varies (client spoofing), the proxy-appended entry is constant: limited.
    for i in range(20):
        r = await api.login(
            phone=f"0912666{i:04d}", headers={"X-Forwarded-For": f"198.51.100.{i}, 192.0.2.10"}
        )
        assert r.status_code == 401
    r = await api.login(
        phone="09126660099", headers={"X-Forwarded-For": "198.51.100.250, 192.0.2.10"}
    )
    assert r.status_code == 429
    # A different proxy-appended address is a different client.
    r = await api.login(
        phone="09126660099", headers={"X-Forwarded-For": "198.51.100.1, 192.0.2.11"}
    )
    assert r.status_code == 401


class _Req:
    def __init__(self, peer: str | None, xff: list[str]) -> None:
        self.client = type("C", (), {"host": peer})() if peer else None
        self.headers = type("H", (), {"getlist": lambda _s, _n: xff})()


@pytest.mark.parametrize(
    ("hops", "xff", "expected"),
    [
        (0, ["1.1.1.1, 2.2.2.2"], "10.0.0.1"),
        (1, ["1.1.1.1, 2.2.2.2"], "2.2.2.2"),
        (2, ["1.1.1.1, 2.2.2.2"], "1.1.1.1"),
        (3, ["1.1.1.1, 2.2.2.2"], "10.0.0.1"),  # fewer entries than hops: header untrusted
        (1, ["1.1.1.1", "3.3.3.3"], "3.3.3.3"),  # repeated header lines are joined
        (1, ["not-an-ip"], "10.0.0.1"),
        (1, [], "10.0.0.1"),
    ],
)
def test_client_ip(hops: int, xff: list[str], expected: str) -> None:
    assert clientip.client_ip(_Req("10.0.0.1", xff), hops) == expected  # type: ignore[arg-type]


_CDN = clientip.ClientIpHeader("x-client-addr", (ipaddress.ip_network("192.0.2.0/24"),))


class _HeaderReq:
    def __init__(self, xff: list[str], values: list[str]) -> None:
        self.client = type("C", (), {"host": "10.0.0.1"})()
        table = {"x-forwarded-for": xff, "x-client-addr": values}
        self.headers = type("H", (), {"getlist": lambda _s, n: table.get(n, [])})()


@pytest.mark.parametrize(
    ("xff", "values", "expected"),
    [
        (["192.0.2.10"], ["198.51.100.7"], "198.51.100.7"),  # from the CDN: header wins
        (["192.0.2.10"], [" 2001:db8::1 "], "2001:db8::1"),
        (["203.0.113.50"], ["198.51.100.7"], "203.0.113.50"),  # not from the CDN: ignored
        (["192.0.2.10, 203.0.113.50"], ["198.51.100.7"], "203.0.113.50"),  # spoofed left entry
        ([], ["198.51.100.7"], "10.0.0.1"),  # no proxy entry and peer is not the CDN
        (["192.0.2.10"], [], "192.0.2.10"),
        (["192.0.2.10"], ["198.51.100.7", "198.51.100.8"], "192.0.2.10"),  # sent twice
        (["192.0.2.10"], ["198.51.100.7, 198.51.100.8"], "192.0.2.10"),
        (["192.0.2.10"], ["not-an-ip"], "192.0.2.10"),
    ],
)
def test_client_ip_header(xff: list[str], values: list[str], expected: str) -> None:
    got = clientip.client_ip(_HeaderReq(xff, values), 1, _CDN)  # type: ignore[arg-type]
    assert got == expected


async def test_login_limit_follows_the_cdn_header(make_api) -> None:
    api = await make_api(
        trusted_proxy_hops=1,
        client_ip_header="X-Client-Addr",
        client_ip_header_sources="192.0.2.0/24",
    )
    one = {"X-Forwarded-For": "192.0.2.10", "X-Client-Addr": "198.51.100.7"}
    for i in range(20):
        r = await api.login(phone=f"0912555{i:04d}", headers=one)
        assert r.status_code == 401
    assert (await api.login(phone="09125550099", headers=one)).status_code == 429
    # Another client behind the same CDN address has its own budget.
    two = one | {"X-Client-Addr": "198.51.100.8"}
    assert (await api.login(phone="09125550099", headers=two)).status_code == 401


@pytest.mark.parametrize(
    ("name", "sources"),
    [
        ("X-Client-Addr", None),
        (None, "192.0.2.0/24"),
        ("bad header", "192.0.2.0/24"),
        ("X-Forwarded-For", "192.0.2.0/24"),
        ("X-Client-Addr", "not-a-range"),
        ("X-Client-Addr", "0.0.0.0/0"),
    ],
)
def test_client_ip_header_settings_are_validated(name: str | None, sources: str | None) -> None:
    settings = Settings(
        database_url="postgresql://u:p@localhost/db",
        client_ip_header=name,
        client_ip_header_sources=sources,
    )
    with pytest.raises(StartupConfigError):
        build_client_ip_header(settings)


async def test_redis_down_is_503_on_login_and_signup(api: AuthApi) -> None:
    await api.signup()
    api.server.connected = False
    login = await api.login()
    signup = await api.signup(phone="09128000000")
    for r in (login, signup):
        assert r.status_code == 503
        assert r.json() == {"error": "unavailable"}
    api.server.connected = True
    assert (await api.login()).status_code == 200


async def test_second_login_on_same_device_revokes_earlier_session(api: AuthApi) -> None:
    device = api.device()
    first = (await api.signup(device=device)).json()["tokens"]
    second = (await api.login(device=device)).json()["tokens"]
    assert (await api.client.get("/v1/me", headers=api.bearer(first))).status_code == 401
    assert (await api.client.get("/v1/me", headers=api.bearer(second))).status_code == 200
    other_device = (await api.login()).json()["tokens"]
    assert (await api.client.get("/v1/me", headers=api.bearer(second))).status_code == 200
    assert (await api.client.get("/v1/me", headers=api.bearer(other_device))).status_code == 200
    assert uuid.UUID(device["device_id"])


async def test_concurrent_logins_on_one_device_do_not_500(api: AuthApi) -> None:
    device = api.device()
    await api.signup(device=api.device())  # the account
    results = await asyncio.gather(*(api.login(device=device) for _ in range(4)))
    assert [r.status_code for r in results] == [200, 200, 200, 200]
    active = await api.sql(
        "SELECT count(*) FROM sessions WHERE device_id = :d AND revoked_at IS NULL",
        d=device["device_id"],
    )
    assert active == [(1,)]
    # Exactly one of the four token pairs still works.
    statuses = await asyncio.gather(
        *(api.client.get("/v1/me", headers=api.bearer(r.json()["tokens"])) for r in results)
    )
    assert sorted(s.status_code for s in statuses) == [200, 401, 401, 401]


async def test_parallel_wrong_passwords_reach_the_verifier_at_most_five_times(
    api: AuthApi, monkeypatch: pytest.MonkeyPatch
) -> None:
    await api.signup()
    service = api.app.state.auth.passwords
    calls: list[str] = []
    original = service.verify

    async def spy(stored_hash: str, secret: str) -> bool:
        calls.append(stored_hash)
        return await original(stored_hash, secret)

    monkeypatch.setattr(service, "verify", spy)
    results = await asyncio.gather(*(api.login(password=f"wrong password {i}") for i in range(20)))
    codes = sorted(r.status_code for r in results)
    assert len(calls) <= 5
    assert codes.count(401) == len(calls) and codes.count(429) == 20 - len(calls)
    assert all("retry-after" in r.headers for r in results if r.status_code == 429)
