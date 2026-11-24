"""Email verification and password reset by emailed code (ADR-0003)."""

import asyncio
import logging
import re

import httpx
import pytest

from app.errors import unavailable
from tests.conftest import EMAIL, PASSWORD, PHONE, AuthApi

NEW_PASSWORD = "another good passphrase"
WRONG_CODE = "000000"
INVALID_CODE = {"error": "invalid_code"}
INVALID_CREDENTIALS = {"error": "invalid_credentials"}


async def _code_keys(api: AuthApi) -> list[str]:
    return await api.redis.keys("od:code:*")


# ---------------------------------------------------------------- verify an email
async def test_email_set_then_verify_sets_email_and_clears_pending(api: AuthApi) -> None:
    tokens = (await api.signup()).json()["tokens"]
    r = await api.set_email(tokens, "  Ali@Example.ORG ")
    assert r.status_code == 202
    assert r.json()["email"] is None and r.json()["pending_email"] == "Ali@example.org"
    (mail,) = api.mailer.to("Ali@example.org")
    assert re.search(r"(?<!\d)\d{6}(?!\d)", mail.body)
    assert "http" not in mail.body.lower()  # no links
    ok = await api.verify_email_code(tokens, api.mailer.last_code("Ali@example.org"))
    assert ok.status_code == 200
    assert ok.json()["email"] == "Ali@example.org" and ok.json()["pending_email"] is None
    me = (await api.client.get("/v1/me", headers=api.bearer(tokens))).json()
    assert me["email"] == "Ali@example.org" and me["pending_email"] is None
    assert api.mailer.to("Ali@example.org") == [mail]  # a first email sends no change notice


async def test_email_code_is_stored_hashed_with_ten_minute_ttl(api: AuthApi) -> None:
    tokens = (await api.signup()).json()["tokens"]
    await api.set_email(tokens)
    code = api.mailer.last_code(EMAIL)
    (key,) = [k for k in await _code_keys(api) if k.endswith(":hash")]
    assert 590 < await api.redis.ttl(key) <= 600
    stored = await api.redis.get(key)
    assert re.fullmatch(r"[0-9a-f]{64}", stored) and code not in stored


async def test_verify_accepts_persian_digits_and_spaces(api: AuthApi) -> None:
    tokens = (await api.signup()).json()["tokens"]
    await api.set_email(tokens)
    code = api.mailer.last_code(EMAIL)
    persian = code.translate(str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹"))
    spaced = f"{persian[:3]} {persian[3:]}"
    assert (await api.verify_email_code(tokens, spaced)).status_code == 200


async def test_five_wrong_codes_void_the_code(api: AuthApi) -> None:
    tokens = (await api.signup()).json()["tokens"]
    await api.set_email(tokens)
    good = api.mailer.last_code(EMAIL)
    wrong = WRONG_CODE if good != WRONG_CODE else "111111"
    for _ in range(5):
        r = await api.verify_email_code(tokens, wrong)
        assert r.status_code == 400 and r.json() == INVALID_CODE
    assert await _code_keys(api) == []  # deleted after the 5th wrong try
    r = await api.verify_email_code(tokens, good)
    assert r.status_code == 400 and r.json() == INVALID_CODE
    me = (await api.client.get("/v1/me", headers=api.bearer(tokens))).json()
    assert me["email"] is None and me["pending_email"] == EMAIL


async def test_expired_code_is_invalid(api: AuthApi) -> None:
    tokens = (await api.signup()).json()["tokens"]
    await api.set_email(tokens)
    code = api.mailer.last_code(EMAIL)
    for key in await _code_keys(api):  # what the 600 s TTL would do
        await api.redis.delete(key)
    r = await api.verify_email_code(tokens, code)
    assert r.status_code == 400 and r.json() == INVALID_CODE


async def test_code_works_once(api: AuthApi) -> None:
    tokens = (await api.signup()).json()["tokens"]
    await api.set_email(tokens)
    code = api.mailer.last_code(EMAIL)
    assert (await api.verify_email_code(tokens, code)).status_code == 200
    assert (await api.verify_email_code(tokens, code)).status_code == 400  # no pending any more


async def test_new_code_replaces_the_old_one(api: AuthApi) -> None:
    tokens = (await api.signup()).json()["tokens"]
    await api.set_email(tokens)
    first = api.mailer.last_code(EMAIL)
    await api.set_email(tokens)
    second = api.mailer.last_code(EMAIL)
    if first != second:  # (1 in a million they match)
        assert (await api.verify_email_code(tokens, first)).status_code == 400
    assert (await api.verify_email_code(tokens, second)).status_code == 200


async def test_verify_without_pending_email_is_invalid_code(api: AuthApi) -> None:
    tokens = (await api.signup()).json()["tokens"]
    r = await api.verify_email_code(tokens, "123456")
    assert r.status_code == 400 and r.json() == INVALID_CODE


@pytest.mark.parametrize(
    "email",
    [
        "not-an-email",
        "a@b",
        "a b@example.org",
        "@example.org",
        "a@@example.org",
        "x" * 70 + "@example.org",
    ],
)
async def test_invalid_email_is_400(api: AuthApi, email: str) -> None:
    tokens = (await api.signup()).json()["tokens"]
    r = await api.set_email(tokens, email)
    assert r.status_code == 400 and r.json() == {"error": "invalid_email"}
    assert api.mailer.sent == []


async def test_email_set_limit_is_three_per_hour(api: AuthApi) -> None:
    tokens = (await api.signup()).json()["tokens"]
    for i in range(3):
        assert (await api.set_email(tokens, f"a{i}@example.org")).status_code == 202
    r = await api.set_email(tokens, "a3@example.org")
    assert r.status_code == 429 and int(r.headers["retry-after"]) > 0


async def test_email_verify_limit_is_ten_per_hour(api: AuthApi) -> None:
    tokens = (await api.signup()).json()["tokens"]
    for _ in range(10):
        assert (await api.verify_email_code(tokens, "123456")).status_code == 400
    r = await api.verify_email_code(tokens, "123456")
    assert r.status_code == 429


async def test_changing_verified_email_needs_current_password(api: AuthApi) -> None:
    tokens, _ = await api.verified_account()
    missing = await api.set_email(tokens, "new@example.org", current_password=None)
    assert missing.status_code == 403 and missing.json() == {"error": "wrong_password"}
    wrong = await api.set_email(tokens, "new@example.org", current_password="nope nope nope")
    assert wrong.status_code == 403 and wrong.json() == {"error": "wrong_password"}
    me = (await api.client.get("/v1/me", headers=api.bearer(tokens))).json()
    assert me["email"] == EMAIL and me["pending_email"] is None
    assert api.mailer.to("new@example.org") == []


async def test_changing_verified_email_sends_notice_to_old_address(api: AuthApi) -> None:
    tokens, _ = await api.verified_account()
    before = len(api.mailer.to(EMAIL))
    r = await api.set_email(tokens, "new@example.org", current_password=PASSWORD)
    assert r.status_code == 202
    assert r.json()["email"] == EMAIL  # the old one stays in use until verified
    assert r.json()["pending_email"] == "new@example.org"
    assert len(api.mailer.to(EMAIL)) == before  # no notice yet
    ok = await api.verify_email_code(tokens, api.mailer.last_code("new@example.org"))
    assert ok.status_code == 200 and ok.json()["email"] == "new@example.org"
    notices = api.mailer.to(EMAIL)[before:]
    assert len(notices) == 1 and "changed" in notices[0].subject
    assert not re.search(r"(?<!\d)\d{6}(?!\d)", notices[0].body)  # a notice carries no code


async def test_emails_are_not_unique_across_accounts(api: AuthApi) -> None:
    await api.verified_account(phone="09121234567")
    other = (await api.signup(phone="09351234567")).json()["tokens"]
    assert (await api.verify_email(other, EMAIL)).status_code == 200


async def test_pending_email_change_does_not_break_reset(api: AuthApi) -> None:
    tokens, _ = await api.verified_account()
    await api.set_email(tokens, "new@example.org", current_password=PASSWORD)
    before = len(api.mailer.to(EMAIL))
    assert (await api.recover_request()).status_code == 202
    # The reset code goes to the verified (old) address, never to the pending one.
    assert len(api.mailer.to(EMAIL)) == before + 1
    assert len(api.mailer.to("new@example.org")) == 1  # only its verification code


async def test_concurrent_email_sets_keep_the_code_bound_to_the_pending_address(
    api: AuthApi, monkeypatch: pytest.MonkeyPatch
) -> None:
    tokens = (await api.signup()).json()["tokens"]
    codes = api.app.state.auth.codes
    original = codes.issue
    calls = 0

    async def slow_first_issue(purpose, user_id):
        nonlocal calls
        calls += 1
        first = calls == 1
        code = await original(purpose, user_id)
        if first:  # the other request gets every chance to overtake this one
            await asyncio.sleep(0.5)
        return code

    monkeypatch.setattr(codes, "issue", slow_first_issue)
    first = asyncio.create_task(api.set_email(tokens, "a@example.org"))
    await asyncio.sleep(0.2)
    second = await api.set_email(tokens, "b@example.org")
    assert (await first).status_code == second.status_code == 202
    pending = (await api.client.get("/v1/me", headers=api.bearer(tokens))).json()["pending_email"]
    # The code that works is the one mailed to the address that is pending.
    r = await api.verify_email_code(tokens, api.mailer.last_code(pending))
    assert r.status_code == 200 and r.json()["email"] == pending


@pytest.mark.parametrize("password", [None, "nope nope nope"])
async def test_first_email_needs_current_password(api: AuthApi, password: str | None) -> None:
    tokens = (await api.signup()).json()["tokens"]
    r = await api.set_email(tokens, current_password=password)
    assert r.status_code == 403 and r.json() == {"error": "wrong_password"}
    me = (await api.client.get("/v1/me", headers=api.bearer(tokens))).json()
    assert me["email"] is None and me["pending_email"] is None
    assert api.mailer.sent == [] and await _code_keys(api) == []


async def test_first_email_wrong_passwords_lock_the_user(api: AuthApi) -> None:
    tokens = (await api.signup()).json()["tokens"]
    for _ in range(5):
        r = await api.set_email(tokens, current_password="nope nope nope")
        assert r.status_code == 403
    locked = await api.set_email(tokens)
    assert locked.status_code == 429 and int(locked.headers["retry-after"]) > 0
    assert api.mailer.sent == []


# ---------------------------------------------------------------- request a reset code
async def test_recover_request_is_identical_for_every_kind_of_number(api: AuthApi) -> None:
    await api.signup(phone="09121234567")  # account without an email
    await api.verified_account(phone="09351234567", email="v@example.org")
    deleted = (await api.signup(phone="09123334455")).json()
    await api.sql(
        "UPDATE users SET deleted_at = now(), phone_e164 = NULL, display_name = NULL WHERE id = :i",
        i=deleted["user"]["id"],
    )
    verified_before = len(api.mailer.to("v@example.org"))
    results = {
        "unknown": await api.recover_request("09129999999"),
        "no email": await api.recover_request("09121234567"),
        "deleted": await api.recover_request("09123334455"),
        "verified": await api.recover_request("09351234567"),
    }
    for kind, r in results.items():
        assert r.status_code == 202, kind
        assert r.content == b"", kind
    assert {k: dict(r.headers).get("content-length") for k, r in results.items()} == {
        k: "0" for k in results
    }
    # A mail went out for the verified account only.
    assert len(api.mailer.to("v@example.org")) == verified_before + 1
    assert api.mailer.to("v@example.org")[-1].subject.startswith("Open Dong")


async def test_recover_request_mails_only_the_verified_account(api: AuthApi) -> None:
    await api.signup(phone="09121234567")
    await api.verified_account(phone="09351234567", email="v@example.org")
    before = len(api.mailer.sent)
    for phone in ("09129999999", "09121234567"):
        assert (await api.recover_request(phone)).status_code == 202
    assert len(api.mailer.sent) == before
    assert (await api.recover_request("09351234567")).status_code == 202
    assert len(api.mailer.sent) == before + 1


async def test_recover_request_malformed_number_is_400(api: AuthApi) -> None:
    r = await api.recover_request("0912123")
    assert r.status_code == 400 and r.json() == {"error": "invalid_phone"}


async def test_recover_request_limit_per_number(api: AuthApi) -> None:
    await api.verified_account()
    for _ in range(3):
        assert (await api.recover_request()).status_code == 202
    r = await api.recover_request()
    assert r.status_code == 429 and int(r.headers["retry-after"]) > 0
    # Unknown numbers are limited the same way (no oracle).
    for _ in range(3):
        assert (await api.recover_request("09129999999")).status_code == 202
    assert (await api.recover_request("09129999999")).status_code == 429


async def test_recover_request_limit_per_ip(make_api) -> None:
    api = await make_api()
    for i in range(10):
        assert (await api.recover_request(f"0912555{i:04d}")).status_code == 202
    assert (await api.recover_request("09125550099")).status_code == 429


async def test_recover_request_survives_a_mail_outage(
    api: AuthApi, caplog: pytest.LogCaptureFixture
) -> None:
    await api.verified_account()
    api.mailer.fail = True
    with caplog.at_level(logging.DEBUG):
        r = await api.recover_request()
    assert r.status_code == 202
    assert any("mail send failed" in m for m in caplog.messages)
    assert EMAIL not in caplog.text and PHONE not in caplog.text


# ---------------------------------------------------------------- reset with the code
async def _request_code(api: AuthApi) -> str:
    before = len(api.mailer.to(EMAIL))
    assert (await api.recover_request()).status_code == 202
    assert len(api.mailer.to(EMAIL)) == before + 1
    return api.mailer.last_code(EMAIL)


async def test_recover_with_right_code(api: AuthApi) -> None:
    first, _ = await api.verified_account()
    other_device = (await api.login()).json()["tokens"]
    code = await _request_code(api)
    before = len(api.mailer.to(EMAIL))
    r = await api.recover(code, NEW_PASSWORD)
    assert r.status_code == 200
    body = r.json()
    assert set(body) == {"tokens", "user"} and body["user"]["email"] == EMAIL
    # Every earlier session is gone; the new device's session works.
    for tokens in (first, other_device):
        assert (await api.client.get("/v1/me", headers=api.bearer(tokens))).status_code == 401
    assert (await api.client.get("/v1/me", headers=api.bearer(body["tokens"]))).status_code == 200
    # New password works, old does not.
    assert (await api.login(password=NEW_PASSWORD)).status_code == 200
    assert (await api.login(password=PASSWORD)).status_code == 401
    # A notice (no code) went to the email.
    notices = api.mailer.to(EMAIL)[before:]
    assert len(notices) == 1 and "reset" in notices[0].subject
    assert not re.search(r"(?<!\d)\d{6}(?!\d)", notices[0].body)


async def test_recover_code_cannot_be_reused(api: AuthApi) -> None:
    await api.verified_account()
    code = await _request_code(api)
    assert (await api.recover(code, NEW_PASSWORD)).status_code == 200
    again = await api.recover(code, "a third good passphrase")
    assert again.status_code == 401 and again.json() == INVALID_CREDENTIALS


async def test_recover_wrong_code_is_401_and_counts_toward_lockout(api: AuthApi) -> None:
    await api.verified_account()
    code = await _request_code(api)
    wrong = WRONG_CODE if code != WRONG_CODE else "111111"
    for _ in range(5):
        r = await api.recover(wrong, NEW_PASSWORD)
        assert r.status_code == 401 and r.json() == INVALID_CREDENTIALS
    locked = await api.recover(code, NEW_PASSWORD)
    assert locked.status_code == 429 and int(locked.headers["retry-after"]) > 0
    # The lockout is shared with login for that number.
    assert (await api.login()).status_code == 429


async def test_recover_unknown_number_looks_like_a_wrong_code(api: AuthApi) -> None:
    await api.verified_account()
    await _request_code(api)
    wrong = await api.recover(WRONG_CODE, NEW_PASSWORD)
    unknown = await api.recover(WRONG_CODE, NEW_PASSWORD, phone="09129999999")
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json() == unknown.json() == INVALID_CREDENTIALS


async def test_recover_without_a_verified_email_is_401(api: AuthApi) -> None:
    await api.signup()
    await api.recover_request()
    r = await api.recover("123456", NEW_PASSWORD)
    assert r.status_code == 401 and r.json() == INVALID_CREDENTIALS


async def test_recover_expired_code_is_401(api: AuthApi) -> None:
    await api.verified_account()
    code = await _request_code(api)
    for key in await _code_keys(api):
        await api.redis.delete(key)
    r = await api.recover(code, NEW_PASSWORD)
    assert r.status_code == 401 and r.json() == INVALID_CREDENTIALS


async def test_recover_verify_and_reset_codes_are_separate(api: AuthApi) -> None:
    tokens, _ = await api.verified_account()
    await api.set_email(tokens, "n@example.org", current_password=PASSWORD)
    verify_code = api.mailer.last_code("n@example.org")
    # A verification code is not a reset code, even for the same user.
    r = await api.recover(verify_code, NEW_PASSWORD)
    assert r.status_code == 401


async def test_recover_rejects_weak_password_and_bad_phone(api: AuthApi) -> None:
    await api.verified_account()
    code = await _request_code(api)
    weak = await api.recover(code, "short")
    assert weak.status_code == 400 and weak.json() == {"error": "weak_password"}
    bad = await api.recover(code, NEW_PASSWORD, phone="0912123")
    assert bad.status_code == 400 and bad.json() == {"error": "invalid_phone"}
    assert (await api.recover(code, NEW_PASSWORD)).status_code == 200  # code not consumed


async def test_recover_accepts_persian_digits(api: AuthApi) -> None:
    await api.verified_account()
    code = await _request_code(api)
    persian = code.translate(str.maketrans("0123456789", "٠١٢٣٤٥٦٧٨٩"))  # Arabic-Indic
    assert (await api.recover(persian, NEW_PASSWORD)).status_code == 200


# ---------------------------------------------------------------- old reset codes are voided
async def _assert_reset_code_rejected(api: AuthApi, code: str) -> None:
    assert [k for k in await _code_keys(api) if ":reset_password:" in k] == []
    r = await api.recover(code, "a third good passphrase")
    assert r.status_code == 401 and r.json() == INVALID_CREDENTIALS


async def _change_password(api: AuthApi, tokens: dict) -> httpx.Response:
    return await api.client.post(
        "/v1/me/password",
        json={"current_password": PASSWORD, "new_password": NEW_PASSWORD},
        headers=api.bearer(tokens),
    )


async def test_password_change_voids_the_reset_code(api: AuthApi) -> None:
    tokens, _ = await api.verified_account()
    code = await _request_code(api)
    assert (await _change_password(api, tokens)).status_code == 204
    await _assert_reset_code_rejected(api, code)


async def test_verifying_a_new_email_voids_the_reset_code(api: AuthApi) -> None:
    tokens, _ = await api.verified_account()
    code = await _request_code(api)  # mailed to the old address
    assert (await api.verify_email(tokens, "new@example.org")).status_code == 200
    await _assert_reset_code_rejected(api, code)


async def test_successful_reset_voids_a_code_issued_while_it_ran(
    api: AuthApi, monkeypatch: pytest.MonkeyPatch
) -> None:
    await api.verified_account()
    code = await _request_code(api)
    codes = api.app.state.auth.codes
    original = codes.check
    later: list[str] = []

    async def check_then_issue(purpose, user_id, raw):
        ok = await original(purpose, user_id, raw)
        if ok and not later:  # a second code appears after the first one was accepted
            later.append(await codes.issue(purpose, user_id))
        return ok

    monkeypatch.setattr(codes, "check", check_then_issue)
    assert (await api.recover(code, NEW_PASSWORD)).status_code == 200
    await _assert_reset_code_rejected(api, later[0])


async def test_password_change_rolls_back_when_the_code_cannot_be_revoked(
    api: AuthApi, monkeypatch: pytest.MonkeyPatch
) -> None:
    tokens, _ = await api.verified_account()

    async def down(purpose, user_id):
        raise unavailable()

    monkeypatch.setattr(api.app.state.auth.codes, "revoke", down)
    assert (await _change_password(api, tokens)).status_code == 503
    assert (await api.login()).status_code == 200  # the old password still works


# ---------------------------------------------------------------- lockout abuse
async def test_recover_limit_per_ip(api: AuthApi) -> None:
    await api.signup()
    for i in range(20):
        r = await api.recover(WRONG_CODE, NEW_PASSWORD, phone=f"0912555{i:04d}")
        assert r.status_code == 401
    for _ in range(6):
        r = await api.recover(WRONG_CODE, NEW_PASSWORD)
        assert r.status_code == 429 and int(r.headers["retry-after"]) > 0
    # Blocked attempts never reached the lockout of the number.
    assert (await api.login()).status_code == 200


async def test_successful_reset_clears_the_login_lockout(api: AuthApi) -> None:
    await api.verified_account()
    code = await _request_code(api)
    for _ in range(4):
        assert (await api.login(password="nope nope nope")).status_code == 401
    # The reset is the 5th attempt, which arms the lock; success must clear it.
    assert (await api.recover(code, NEW_PASSWORD)).status_code == 200
    assert await api.redis.keys("od:lock:num:*") == []
    for _ in range(4):  # the counter starts again from zero
        assert (await api.login(password="nope nope nope")).status_code == 401
    assert (await api.login(password=NEW_PASSWORD)).status_code == 200


# ---------------------------------------------------------------- outages and logging
async def test_redis_down_is_503_on_recover_request_recover_and_email_set(api: AuthApi) -> None:
    tokens, _ = await api.verified_account()
    plain = (await api.signup(phone="09351234567")).json()["tokens"]
    api.server.connected = False
    responses = [
        await api.recover_request(),
        await api.recover(WRONG_CODE, NEW_PASSWORD),
        await api.set_email(plain, "x@example.org"),
        await api.set_email(tokens, "x@example.org", current_password=PASSWORD),
        await api.verify_email_code(tokens, "123456"),
    ]
    for r in responses:
        assert r.status_code == 503 and r.json() == {"error": "unavailable"}
    api.server.connected = True
    assert (await api.recover_request()).status_code == 202


async def test_codes_emails_phones_and_passwords_are_never_logged(
    api: AuthApi, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.DEBUG):
        tokens, _ = await api.verified_account()
        code = await _request_code(api)
        assert (await api.recover(code, NEW_PASSWORD)).status_code == 200
        assert (await api.recover(WRONG_CODE, NEW_PASSWORD)).status_code in (401, 429)
        api.mailer.fail = True
        await api.recover_request()
    text = caplog.text
    for secret in (
        EMAIL,
        PHONE,
        "+989121234567",
        PASSWORD,
        NEW_PASSWORD,
        code,
        tokens["refresh_token"],
    ):
        assert secret not in text
