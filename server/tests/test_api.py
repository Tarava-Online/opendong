import logging

import httpx
import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.settings import Settings
from tests.conftest import INVITE_KEY, S3_SETTINGS, DbEnv, new_ed25519_pem

CLOSED_PORT_URL = "postgresql://u:p@127.0.0.1:1/db"


async def _enforced_off(_sessionmaker: object) -> bool:
    return False


def client_for(database_url: str, **kwargs: object) -> httpx.AsyncClient:
    app = create_app(Settings(database_url=database_url, **kwargs))
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost")


async def test_healthz_headers_and_no_docs() -> None:
    async with client_for(CLOSED_PORT_URL) as client:
        response = await client.get("/healthz")
        assert response.status_code == 200
        assert response.json() == {"status": "ok"}
        assert response.headers["x-content-type-options"] == "nosniff"
        assert response.headers["referrer-policy"] == "no-referrer"
        assert response.headers["cache-control"] == "no-store"
        assert response.headers["x-frame-options"] == "DENY"
        assert (
            response.headers["content-security-policy"]
            == "default-src 'none'; frame-ancestors 'none'"
        )
        for path in ("/docs", "/redoc", "/openapi.json"):
            assert (await client.get(path)).status_code == 404


def test_security_headers_on_unhandled_500(monkeypatch: pytest.MonkeyPatch) -> None:
    # TestClient runs the lifespan, which validates the auth settings (the Redis client connects
    # lazily and is never used here). The database is a closed port: the switch read is stubbed.
    monkeypatch.setattr("app.main.read_enforced", _enforced_off)
    app = create_app(
        Settings(
            database_url=CLOSED_PORT_URL,
            jwt_private_key=new_ed25519_pem(),
            invite_code_key=INVITE_KEY,
            redis_url="redis://localhost:6379/0",
            mail_backend="smtp",  # console needs debug, which would drop the CSP checked here
            smtp_host="smtp.example.org",
            mail_from="noreply@example.org",
            **S3_SETTINGS,
        )
    )

    @app.get("/boom")
    async def boom() -> None:
        raise RuntimeError("boom")

    with TestClient(app, raise_server_exceptions=False) as client:
        response = client.get("/boom")
    assert response.status_code == 500
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["referrer-policy"] == "no-referrer"
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-frame-options"] == "DENY"
    assert "frame-ancestors 'none'" in response.headers["content-security-policy"]


async def test_docs_enabled_in_debug() -> None:
    async with client_for(CLOSED_PORT_URL, debug=True) as client:
        assert (await client.get("/docs")).status_code == 200


async def test_readyz_ok(db_env: DbEnv) -> None:
    async with client_for(db_env.app_url) as client:
        response = await client.get("/readyz")
    assert response.status_code == 200
    assert response.json() == {"status": "ready"}


async def test_readyz_503_when_db_down(caplog: pytest.LogCaptureFixture) -> None:
    url = "postgresql://secretuser:secretpw@127.0.0.1:1/db"
    with caplog.at_level(logging.WARNING, logger="opendong.readyz"):
        async with client_for(url) as client:
            response = await client.get("/readyz")
    assert response.status_code == 503
    assert response.json() == {"status": "unavailable"}
    records = [r for r in caplog.records if r.name == "opendong.readyz"]
    assert len(records) == 1
    assert records[0].levelno == logging.WARNING
    message = records[0].getMessage()
    assert "secretpw" not in message and "127.0.0.1" not in message
    assert "Error" in message  # exception class name only
