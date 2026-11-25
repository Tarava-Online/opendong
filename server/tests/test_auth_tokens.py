"""Refresh-token rotation and access-token (JWT) verification."""

import base64
import hashlib
import hmac
import json
import time
import uuid

import jwt
import pytest
from cryptography.hazmat.primitives import serialization

from app.auth.tokens import AUDIENCE, KeyConfigError, KeyRing, key_id
from tests.conftest import AuthApi, new_ed25519_pem

INVALID_TOKEN = {"error": "invalid_token"}


async def _session(api: AuthApi, device_id: str | None = None) -> tuple[dict, str]:
    device = api.device(device_id)
    body = (await api.signup(device=device)).json()
    return body["tokens"], device["device_id"]


# ---------------------------------------------------------------- refresh rotation
async def test_refresh_rotation(api: AuthApi) -> None:
    tokens, device = await _session(api)
    r = await api.refresh(tokens["refresh_token"], device)
    assert r.status_code == 200
    new = r.json()["tokens"]
    assert new["refresh_token"] != tokens["refresh_token"]
    assert (await api.client.get("/v1/me", headers=api.bearer(new))).status_code == 200
    # Only the SHA-256 of a refresh token is stored.
    digest = hashlib.sha256(new["refresh_token"].encode()).digest()
    assert (await api.sql("SELECT count(*) FROM refresh_tokens WHERE token_hash = :h", h=digest))[
        0
    ][0] == 1


async def test_refresh_reuse_outside_grace_revokes_session(api: AuthApi) -> None:
    tokens, device = await _session(api)
    new = (await api.refresh(tokens["refresh_token"], device)).json()["tokens"]
    # The first rotation happened more than 30 s ago.
    await api.sql(
        "UPDATE refresh_tokens SET used_at = now() - interval '2 minutes' WHERE used_at IS NOT NULL"
    )
    replay = await api.refresh(tokens["refresh_token"], device)
    assert replay.status_code == 401 and replay.json() == INVALID_TOKEN
    # The whole family is dead: the newest refresh token and both access tokens.
    assert (await api.refresh(new["refresh_token"], device)).status_code == 401
    assert (await api.client.get("/v1/me", headers=api.bearer(new))).status_code == 401
    assert (await api.client.get("/v1/me", headers=api.bearer(tokens))).status_code == 401


async def test_refresh_grace_retry_rotates_again_and_invalidates_in_between(api: AuthApi) -> None:
    tokens, device = await _session(api)
    lost = (await api.refresh(tokens["refresh_token"], device)).json()["tokens"]  # response lost
    retry = await api.refresh(tokens["refresh_token"], device)  # same token, same device, < 30 s
    assert retry.status_code == 200
    third = retry.json()["tokens"]
    assert third["refresh_token"] not in (tokens["refresh_token"], lost["refresh_token"])
    # The in-between token was invalidated; presenting it is reuse and revokes the session.
    assert (await api.refresh(lost["refresh_token"], device)).status_code == 401
    assert (await api.refresh(third["refresh_token"], device)).status_code == 401
    assert (await api.client.get("/v1/me", headers=api.bearer(third))).status_code == 401


async def test_refresh_grace_retry_keeps_session_usable(api: AuthApi) -> None:
    tokens, device = await _session(api)
    await api.refresh(tokens["refresh_token"], device)
    third = (await api.refresh(tokens["refresh_token"], device)).json()["tokens"]
    ok = await api.refresh(third["refresh_token"], device)
    assert ok.status_code == 200
    assert (
        await api.client.get("/v1/me", headers=api.bearer(ok.json()["tokens"]))
    ).status_code == 200


async def test_refresh_wrong_device_revokes_session(api: AuthApi) -> None:
    tokens, device = await _session(api)
    r = await api.refresh(tokens["refresh_token"], str(uuid.uuid4()))
    assert r.status_code == 401 and r.json() == INVALID_TOKEN
    assert (await api.refresh(tokens["refresh_token"], device)).status_code == 401
    assert (await api.client.get("/v1/me", headers=api.bearer(tokens))).status_code == 401


async def test_refresh_expired_token(api: AuthApi) -> None:
    tokens, device = await _session(api)
    await api.sql("UPDATE refresh_tokens SET expires_at = now() - interval '1 second'")
    r = await api.refresh(tokens["refresh_token"], device)
    assert r.status_code == 401 and r.json() == INVALID_TOKEN


async def test_refresh_unknown_token(api: AuthApi) -> None:
    r = await api.refresh("odr1_" + "A" * 43, str(uuid.uuid4()))
    assert r.status_code == 401 and r.json() == INVALID_TOKEN


async def test_refresh_after_logout_is_refused(api: AuthApi) -> None:
    tokens, device = await _session(api)
    assert (await api.client.post("/v1/auth/logout", headers=api.bearer(tokens))).status_code == 204
    assert (await api.refresh(tokens["refresh_token"], device)).status_code == 401
    assert (await api.client.get("/v1/me", headers=api.bearer(tokens))).status_code == 401


async def test_refresh_per_ip_limit(api: AuthApi) -> None:
    device = str(uuid.uuid4())
    for _ in range(60):
        assert (await api.refresh("odr1_x", device)).status_code == 401
    r = await api.refresh("odr1_x", device)
    assert r.status_code == 429 and int(r.headers["retry-after"]) > 0


# ---------------------------------------------------------------- access tokens
def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _claims(user: str, session: str, **over) -> dict:
    now = int(time.time())
    base = {
        "iss": "opendong",
        "aud": AUDIENCE,
        "sub": user,
        "sid": session,
        "iat": now,
        "exp": now + 600,
    }
    return base | over


async def _identity(api: AuthApi) -> tuple[str, str, dict]:
    tokens, _ = await _session(api)
    claims = jwt.decode(tokens["access_token"], options={"verify_signature": False})
    return claims["sub"], claims["sid"], tokens


def _signing_key(pem: str):
    return serialization.load_pem_private_key(pem.encode(), password=None)


async def _me(api: AuthApi, token: str):
    return await api.client.get("/v1/me", headers={"Authorization": f"Bearer {token}"})


async def test_jwt_header_and_claims(api: AuthApi) -> None:
    user, session, tokens = await _identity(api)
    header = jwt.get_unverified_header(tokens["access_token"])
    public = _signing_key(api.pem).public_key()
    assert header["alg"] == "EdDSA" and header["kid"] == key_id(public)
    claims = jwt.decode(tokens["access_token"], options={"verify_signature": False})
    assert claims["iss"] == "opendong" and claims["aud"] == AUDIENCE
    assert claims["exp"] - claims["iat"] == 600
    assert (user, session) == (claims["sub"], claims["sid"])


async def test_jwt_alg_none_refused(api: AuthApi) -> None:
    user, session, tokens = await _identity(api)
    kid = jwt.get_unverified_header(tokens["access_token"])["kid"]
    token = jwt.encode(_claims(user, session), None, algorithm="none", headers={"kid": kid})
    r = await _me(api, token)
    assert r.status_code == 401 and r.json() == {"error": "unauthenticated"}
    assert r.headers["www-authenticate"] == "Bearer"


async def test_jwt_hs256_signed_with_public_key_refused(api: AuthApi) -> None:
    user, session, tokens = await _identity(api)
    kid = jwt.get_unverified_header(tokens["access_token"])["kid"]
    public = _signing_key(api.pem).public_key()
    raw = public.public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    # Hand-built, because PyJWT itself refuses to HMAC-sign with PEM material.
    signing_input = ".".join(
        [
            _b64(json.dumps({"alg": "HS256", "typ": "JWT", "kid": kid}).encode()),
            _b64(json.dumps(_claims(user, session)).encode()),
        ]
    )
    for secret in (
        raw,
        public.public_bytes(
            serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
        ),
    ):
        sig = hmac.new(secret, signing_input.encode(), hashlib.sha256).digest()
        r = await _me(api, f"{signing_input}.{_b64(sig)}")
        assert r.status_code == 401


@pytest.mark.parametrize(
    "override",
    [{"aud": "someone-else"}, {"iss": "other"}, {"exp": int(time.time()) - 3600}],
    ids=["wrong-aud", "wrong-iss", "expired"],
)
async def test_jwt_bad_claims_refused(api: AuthApi, override: dict) -> None:
    user, session, tokens = await _identity(api)
    kid = jwt.get_unverified_header(tokens["access_token"])["kid"]
    token = jwt.encode(
        _claims(user, session, **override),
        _signing_key(api.pem),
        algorithm="EdDSA",
        headers={"kid": kid},
    )
    assert (await _me(api, token)).status_code == 401
    # Control: the same construction with good claims is accepted.
    good = jwt.encode(
        _claims(user, session), _signing_key(api.pem), algorithm="EdDSA", headers={"kid": kid}
    )
    assert (await _me(api, good)).status_code == 200


async def test_jwt_unknown_kid_refused(api: AuthApi) -> None:
    user, session, _ = await _identity(api)
    other = _signing_key(new_ed25519_pem())
    token = jwt.encode(
        _claims(user, session),
        other,
        algorithm="EdDSA",
        headers={"kid": key_id(other.public_key())},
    )
    assert (await _me(api, token)).status_code == 401
    # A token with a known kid but signed by another key is refused too.
    kid = jwt.get_unverified_header((await _identity_tokens(api))["access_token"])["kid"]
    forged = jwt.encode(_claims(user, session), other, algorithm="EdDSA", headers={"kid": kid})
    assert (await _me(api, forged)).status_code == 401


async def _identity_tokens(api: AuthApi) -> dict:
    return (await api.login()).json()["tokens"]


async def test_jwt_previous_key_still_verifies(make_api, jwt_pem: str) -> None:
    old_pem = new_ed25519_pem()
    old_key = _signing_key(old_pem)
    old_public = old_key.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    api = await make_api(jwt_previous_public_keys=old_public.decode())
    user, session, _ = await _identity(api)
    token = jwt.encode(
        _claims(user, session),
        old_key,
        algorithm="EdDSA",
        headers={"kid": key_id(old_key.public_key())},
    )
    assert (await _me(api, token)).status_code == 200
    # Without the previous key configured the same token is refused.
    api2 = await make_api()
    assert (await _me(api2, token)).status_code == 401


async def test_missing_or_malformed_bearer(api: AuthApi) -> None:
    for headers in ({}, {"Authorization": "Basic abc"}, {"Authorization": "Bearer "}):
        r = await api.client.get("/v1/me", headers=headers)
        assert r.status_code == 401 and r.json() == {"error": "unauthenticated"}
    assert (await _me(api, "not.a.jwt")).status_code == 401


async def test_revoked_session_token_refused_at_once(api: AuthApi) -> None:
    tokens, _ = await _session(api)
    assert (await api.client.get("/v1/me", headers=api.bearer(tokens))).status_code == 200
    await api.sql("UPDATE sessions SET revoked_at = now()")
    assert (await api.client.get("/v1/me", headers=api.bearer(tokens))).status_code == 401


async def test_deleted_user_token_refused(api: AuthApi) -> None:
    tokens, _ = await _session(api)
    await api.sql("UPDATE users SET deleted_at = now()")
    assert (await api.client.get("/v1/me", headers=api.bearer(tokens))).status_code == 401


# ---------------------------------------------------------------- startup configuration
def test_key_ring_rejects_bad_material_without_echoing_it() -> None:
    with pytest.raises(KeyConfigError) as info:
        KeyRing("-----BEGIN PRIVATE KEY-----\nsecretsecret\n-----END PRIVATE KEY-----", None, "x")
    assert "secretsecret" not in str(info.value)
    rsa_free = new_ed25519_pem()
    with pytest.raises(KeyConfigError):
        KeyRing(rsa_free, "no pem here", "x")


async def test_startup_fails_fast_without_key_or_redis(db_env) -> None:
    from app.auth.setup import StartupConfigError
    from app.main import create_app
    from app.settings import Settings
    from tests.conftest import S3_SETTINGS

    base = {"database_url": db_env.app_url, "mail_backend": "console", "debug": True} | S3_SETTINGS
    app = create_app(Settings(**base, redis_url="redis://localhost"))
    with pytest.raises(StartupConfigError, match="JWT_PRIVATE_KEY"):
        async with app.router.lifespan_context(app):
            pass
    app = create_app(Settings(**base, jwt_private_key=new_ed25519_pem()))
    with pytest.raises(StartupConfigError, match="REDIS_URL"):
        async with app.router.lifespan_context(app):
            pass


async def _start(db_env, **settings) -> None:
    from app.main import create_app
    from app.settings import Settings
    from tests.conftest import INVITE_KEY, S3_SETTINGS

    app = create_app(
        Settings(
            database_url=db_env.app_url,
            jwt_private_key=new_ed25519_pem(),
            invite_code_key=INVITE_KEY,
            redis_url="redis://localhost",
            **(S3_SETTINGS | settings),
        )
    )
    async with app.router.lifespan_context(app):
        pass


async def test_startup_requires_a_mail_backend(db_env) -> None:
    from app.auth.setup import StartupConfigError

    with pytest.raises(StartupConfigError, match="MAIL_BACKEND is required"):
        await _start(db_env)
    with pytest.raises(StartupConfigError, match="MAIL_BACKEND must be"):
        await _start(db_env, mail_backend="sendmail")


async def test_startup_smtp_needs_host_and_sender_and_never_echoes_secrets(db_env) -> None:
    from app.auth.setup import StartupConfigError

    with pytest.raises(StartupConfigError, match="SMTP_HOST is required"):
        await _start(db_env, mail_backend="smtp", mail_from="noreply@example.org")
    with pytest.raises(StartupConfigError, match="MAIL_FROM is required"):
        await _start(db_env, mail_backend="smtp", smtp_host="smtp.example.org")
    with pytest.raises(StartupConfigError) as info:
        await _start(
            db_env,
            mail_backend="smtp",
            smtp_host="smtp.example.org",
            mail_from="not an address",
            smtp_password="hunter2-secret",
        )
    assert "hunter2-secret" not in str(info.value) and "not an address" not in str(info.value)
    with pytest.raises(StartupConfigError, match="SMTP_TLS"):
        await _start(
            db_env,
            mail_backend="smtp",
            smtp_host="smtp.example.org",
            mail_from="noreply@example.org",
            smtp_tls="plain",
        )
    # A complete smtp configuration starts (no connection is made at startup).
    await _start(
        db_env,
        mail_backend="smtp",
        smtp_host="smtp.example.org",
        mail_from="noreply@example.org",
        smtp_username="user",
        smtp_password="pw",
        smtp_tls="tls",
    )


@pytest.mark.parametrize("extra", [{}, {"debug": False}])
async def test_console_backend_is_refused_outside_development(
    db_env, extra: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.auth.setup import StartupConfigError

    monkeypatch.delenv("OPENDONG_DEBUG", raising=False)
    with pytest.raises(StartupConfigError, match="development only"):
        await _start(db_env, mail_backend="console", **extra)


async def test_console_backend_warns_at_startup(db_env, caplog: pytest.LogCaptureFixture) -> None:
    import logging

    with caplog.at_level(logging.WARNING, logger="opendong.mail"):
        await _start(db_env, mail_backend="console", debug=True)
    assert any("PRINTED" in m for m in caplog.messages)
