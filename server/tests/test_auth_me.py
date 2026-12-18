"""Password change, per-user lockout, sessions, profile payload."""

import uuid

from tests.conftest import PASSWORD, PHONE, AuthApi

NEW_PASSWORD = "another good passphrase"


async def _signup(api: AuthApi, phone: str = PHONE) -> dict:
    return (await api.signup(phone=phone)).json()


async def test_password_change_wrong_current_is_403(api: AuthApi) -> None:
    tokens = (await _signup(api))["tokens"]
    r = await api.client.post(
        "/v1/me/password",
        json={"current_password": "nope nope nope", "new_password": NEW_PASSWORD},
        headers=api.bearer(tokens),
    )
    assert r.status_code == 403 and r.json() == {"error": "wrong_password"}
    assert (await api.login()).status_code == 200  # password unchanged


async def test_password_change_revokes_others_keeps_current(api: AuthApi) -> None:
    current = (await _signup(api))["tokens"]
    other = (await api.login()).json()["tokens"]
    r = await api.client.post(
        "/v1/me/password",
        json={"current_password": PASSWORD, "new_password": NEW_PASSWORD},
        headers=api.bearer(current),
    )
    assert r.status_code == 204
    assert (await api.client.get("/v1/me", headers=api.bearer(current))).status_code == 200
    assert (await api.client.get("/v1/me", headers=api.bearer(other))).status_code == 401
    assert (await api.login(password=NEW_PASSWORD)).status_code == 200
    assert (await api.login(password=PASSWORD)).status_code == 401


async def test_password_change_weak_new_password(api: AuthApi) -> None:
    tokens = (await _signup(api))["tokens"]
    r = await api.client.post(
        "/v1/me/password",
        json={"current_password": PASSWORD, "new_password": PHONE},
        headers=api.bearer(tokens),
    )
    assert r.status_code == 400 and r.json() == {"error": "weak_password"}


async def test_password_change_is_503_when_redis_is_down(api: AuthApi) -> None:
    tokens = (await _signup(api))["tokens"]
    api.server.connected = False
    r = await api.client.post(
        "/v1/me/password",
        json={"current_password": PASSWORD, "new_password": NEW_PASSWORD},
        headers=api.bearer(tokens),
    )
    assert r.status_code == 503 and r.json() == {"error": "unavailable"}
    api.server.connected = True
    # Nothing changed while it was down.
    assert (await api.login()).status_code == 200


async def test_password_confirmation_shares_a_per_user_lockout(api: AuthApi) -> None:
    tokens, _ = await api.verified_account()
    headers = api.bearer(tokens)
    for _ in range(3):
        r = await api.client.post(
            "/v1/me/password",
            json={"current_password": "bad bad bad", "new_password": NEW_PASSWORD},
            headers=headers,
        )
        assert r.status_code == 403
    for _ in range(2):  # changing the verified email uses the same lockout
        r = await api.set_email(tokens, "new@example.org", current_password="bad bad bad")
        assert r.status_code == 403
    r = await api.client.post(
        "/v1/me/password",
        json={"current_password": PASSWORD, "new_password": NEW_PASSWORD},
        headers=headers,
    )
    assert r.status_code == 429 and int(r.headers["retry-after"]) > 0


async def test_sessions_list_marks_current(api: AuthApi) -> None:
    first = (await api.signup(device=api.device(name="Phone A"))).json()["tokens"]
    second = (await api.login(device=api.device(name="Phone B"))).json()["tokens"]
    r = await api.client.get("/v1/me/sessions", headers=api.bearer(second))
    assert r.status_code == 200
    sessions = r.json()
    assert {s["device_name"] for s in sessions} == {"Phone A", "Phone B"}
    assert {s["device_name"] for s in sessions if s["current"]} == {"Phone B"}
    assert all(s["platform"] == "android" for s in sessions)
    r = await api.client.get("/v1/me/sessions", headers=api.bearer(first))
    assert {s["device_name"] for s in r.json() if s["current"]} == {"Phone A"}


async def test_revoke_own_other_session(api: AuthApi) -> None:
    mine = (await _signup(api))["tokens"]
    other = (await api.login(device=api.device(name="Tablet"))).json()["tokens"]
    sessions = (await api.client.get("/v1/me/sessions", headers=api.bearer(mine))).json()
    target = next(s["id"] for s in sessions if s["device_name"] == "Tablet")
    r = await api.client.delete(f"/v1/me/sessions/{target}", headers=api.bearer(mine))
    assert r.status_code == 204
    assert (await api.client.get("/v1/me", headers=api.bearer(other))).status_code == 401
    assert (await api.client.get("/v1/me", headers=api.bearer(mine))).status_code == 200
    again = await api.client.delete(f"/v1/me/sessions/{target}", headers=api.bearer(mine))
    assert again.status_code == 404 and again.json() == {"error": "not_found"}


async def test_revoke_session_idor_returns_404_and_victim_stays_logged_in(api: AuthApi) -> None:
    a = (await _signup(api, "09121234567"))["tokens"]
    b = (await _signup(api, "09351234567"))["tokens"]
    b_sessions = (await api.client.get("/v1/me/sessions", headers=api.bearer(b))).json()
    b_session_id = b_sessions[0]["id"]
    r = await api.client.delete(f"/v1/me/sessions/{b_session_id}", headers=api.bearer(a))
    assert r.status_code == 404 and r.json() == {"error": "not_found"}
    assert (await api.client.get("/v1/me", headers=api.bearer(b))).status_code == 200
    # A's own list never shows B's session.
    a_sessions = (await api.client.get("/v1/me/sessions", headers=api.bearer(a))).json()
    assert b_session_id not in {s["id"] for s in a_sessions}
    # Random ids are 404 too, malformed ids are a validation error.
    r = await api.client.delete(f"/v1/me/sessions/{uuid.uuid4()}", headers=api.bearer(a))
    assert r.status_code == 404
    r = await api.client.delete("/v1/me/sessions/not-a-uuid", headers=api.bearer(a))
    assert r.status_code == 422


async def test_revoke_others(api: AuthApi) -> None:
    mine = (await _signup(api))["tokens"]
    others = [(await api.login()).json()["tokens"] for _ in range(2)]
    r = await api.client.post("/v1/me/sessions/revoke-others", headers=api.bearer(mine))
    assert r.status_code == 204
    assert (await api.client.get("/v1/me", headers=api.bearer(mine))).status_code == 200
    for tokens in others:
        assert (await api.client.get("/v1/me", headers=api.bearer(tokens))).status_code == 401
    listed = (await api.client.get("/v1/me/sessions", headers=api.bearer(mine))).json()
    assert len(listed) == 1 and listed[0]["current"] is True


async def test_me_and_logout_require_authentication(api: AuthApi) -> None:
    for method, path in [
        ("GET", "/v1/me"),
        ("GET", "/v1/me/sessions"),
        ("POST", "/v1/me/sessions/revoke-others"),
        ("POST", "/v1/auth/logout"),
    ]:
        r = await api.client.request(method, path)
        assert r.status_code == 401, path
        assert r.headers["www-authenticate"] == "Bearer"
    r = await api.client.post(
        "/v1/me/password", json={"current_password": "x", "new_password": "y"}
    )
    assert r.status_code == 401  # auth is checked before the body is processed
    r = await api.client.put("/v1/me/email", json={"email": "a@example.org"})
    assert r.status_code == 401
    r = await api.client.post("/v1/me/email/verify", json={"code": "123456"})
    assert r.status_code == 401


async def test_me_payload_shape(api: AuthApi) -> None:
    tokens = (await _signup(api))["tokens"]
    me = (await api.client.get("/v1/me", headers=api.bearer(tokens))).json()
    assert set(me) == {
        "id",
        "phone",
        "display_name",
        "email",
        "pending_email",
        "avatar_url",
        "payment_card",
        "iban",
        "created_at",
        "adult_confirmed",
    }
    assert me["adult_confirmed"] is False
    assert me["display_name"] == "Ali" and me["avatar_url"] is None
    assert me["email"] is None and me["pending_email"] is None
    assert me["payment_card"] is None and me["iban"] is None
    assert "password_hash" not in me and "recovery" not in str(me)
