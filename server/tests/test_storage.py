"""S3 backend (stubbed, no network), its settings validation and what it logs."""

import logging
import os
import re
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
from botocore.stub import Stubber

from app.settings import Settings
from app.storage import ObjectStoreError
from app.storage.s3 import S3ObjectStore
from app.storage.setup import StorageConfigError, build_store
from tests.conftest import S3_SETTINGS


def _store() -> S3ObjectStore:
    store = build_store(Settings(database_url="postgresql://u:p@127.0.0.1:1/db", **S3_SETTINGS))
    assert isinstance(store, S3ObjectStore)
    return store


async def test_put_and_delete_send_the_expected_requests() -> None:
    store = _store()
    with Stubber(store.client) as stub:
        stub.add_response(
            "put_object",
            {},
            {
                "Bucket": "opendong-test",
                "Key": "avatars/k.jpg",
                "Body": b"jpeg",
                "ContentType": "image/jpeg",
            },
        )
        stub.add_response("delete_object", {}, {"Bucket": "opendong-test", "Key": "avatars/k.jpg"})
        await store.put("avatars/k.jpg", b"jpeg", "image/jpeg")
        await store.delete("avatars/k.jpg")
        stub.assert_no_pending_responses()


async def test_a_disposition_is_stored_with_the_longer_timeout() -> None:
    store = _store()
    assert store.client.meta.config.read_timeout == 10
    assert store.upload_client.meta.config.read_timeout == 60
    disposition = "attachment; filename*=UTF-8''a.pdf"
    with Stubber(store.upload_client) as stub:
        stub.add_response(
            "put_object",
            {},
            {
                "Bucket": "opendong-test",
                "Key": "event-files/k.pdf",
                "Body": b"pdf",
                "ContentType": "application/pdf",
                "ContentDisposition": disposition,
            },
        )
        await store.put("event-files/k.pdf", b"pdf", "application/pdf", disposition)
        stub.assert_no_pending_responses()


async def test_failures_become_store_errors_without_details_in_logs(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    store = _store()
    with Stubber(store.client) as stub:
        stub.add_client_error("put_object", "AccessDenied", "secret detail", 403)
        with pytest.raises(ObjectStoreError) as info:
            await store.put("avatars/k.jpg", b"jpeg-bytes", "image/jpeg")
    assert "secret detail" not in str(info.value)
    for secret in ("secret detail", "avatars/k.jpg", "jpeg-bytes", "test-secret-key"):
        assert secret not in caplog.text


async def test_unreachable_store_is_a_store_error() -> None:
    with pytest.raises(ObjectStoreError):  # port 1: connection refused
        await _store().delete("avatars/k.jpg")


def test_presigned_url_is_sigv4_path_style_and_short_lived() -> None:
    url = urlsplit(_store().presigned_get_url("avatars/k.jpg", 300))
    query = parse_qs(url.query)
    assert (url.scheme, url.netloc, url.path) == (
        "http",
        "127.0.0.1:1",
        "/opendong-test/avatars/k.jpg",
    )
    assert query["X-Amz-Expires"] == ["300"]
    assert query["X-Amz-Algorithm"] == ["AWS4-HMAC-SHA256"]
    assert "test-secret-key" not in url.query


@pytest.mark.parametrize(
    "name", ["s3_endpoint_url", "s3_bucket", "s3_region", "s3_access_key", "s3_secret_key"]
)
@pytest.mark.parametrize("value", [None, "  "])
def test_every_setting_is_required(name: str, value: str | None) -> None:
    settings = Settings(
        database_url="postgresql://u:p@127.0.0.1:1/db", **(S3_SETTINGS | {name: value})
    )
    with pytest.raises(StorageConfigError, match=f"OPENDONG_{name.upper()} is required"):
        build_store(settings)


@pytest.mark.parametrize(
    "endpoint",
    [
        "garage:3900",
        "ftp://garage",
        "http://",
        "http://user:hunter2@garage",
        "http://garage:notaport",
        "http://[bad",
    ],
)
def test_bad_endpoint_is_refused_without_echoing_it(endpoint: str) -> None:
    settings = Settings(
        database_url="postgresql://u:p@127.0.0.1:1/db",
        **(S3_SETTINGS | {"s3_endpoint_url": endpoint}),
    )
    with pytest.raises(StorageConfigError) as info:
        build_store(settings)
    assert endpoint not in str(info.value) and "hunter2" not in str(info.value)


def _settings(endpoint: str, **extra: object) -> Settings:
    return Settings(
        database_url="postgresql://u:p@127.0.0.1:1/db",
        **(S3_SETTINGS | {"s3_endpoint_url": endpoint} | extra),
    )


@pytest.mark.parametrize(
    "endpoint",
    [
        "http://garage:3900",
        "HTTP://s3.example.org",
        "http://10.0.0.5:3900",
        "http://0.0.0.0:3900",
        "http://localhost.example.org",
        "http://127.0.0.1.example.org",
    ],
)
def test_plain_http_to_a_remote_host_is_refused_without_debug(
    endpoint: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("OPENDONG_DEBUG", raising=False)
    with pytest.raises(StorageConfigError, match="must use https") as info:
        build_store(_settings(endpoint))
    assert endpoint not in str(info.value)
    build_store(_settings(endpoint, debug=True))


@pytest.mark.parametrize(
    "endpoint",
    [
        "https://s3.example.org",
        "http://localhost:3900",
        "http://127.0.0.1:3900",
        "http://127.9.9.9",
        "http://[::1]:3900",
    ],
)
def test_https_and_loopback_http_are_accepted(
    endpoint: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("OPENDONG_DEBUG", raising=False)
    build_store(_settings(endpoint))


def test_keys_are_secret_in_settings_repr() -> None:
    settings = Settings(database_url="postgresql://u:p@127.0.0.1:1/db", **S3_SETTINGS)
    assert "test-secret-key" not in repr(settings) and "test-access-key" not in repr(settings)


async def test_the_example_env_file_is_enough_to_start(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Only the placeholders are replaced; no connection is made at startup (the read of the
    entitlement switch is stubbed, the database of the example file does not exist)."""
    from app.main import create_app
    from tests.conftest import SERVER_DIR, new_ed25519_pem

    example = (SERVER_DIR / ".env.dev.example").read_text(encoding="utf-8")
    filled = example.replace("REPLACE_ME_private_key_pem", new_ed25519_pem().strip())
    # `openssl rand -hex 32` gives 64 characters; the generic dummy below is too short.
    filled = filled.replace("REPLACE_ME_invite_code_key", "ab" * 32)
    env_file = tmp_path / ".env.dev"
    env_file.write_text(re.sub(r"REPLACE_ME\w*", "dummyvalue", filled), encoding="utf-8")
    for name in [n for n in os.environ if n.startswith("OPENDONG_")]:
        monkeypatch.delenv(name)
    monkeypatch.setenv("OPENDONG_ENV_FILE", str(env_file))

    async def enforced_off(_sessionmaker: object) -> bool:
        return False

    monkeypatch.setattr("app.main.read_enforced", enforced_off)

    app = create_app()
    async with app.router.lifespan_context(app):
        assert isinstance(app.state.auth.store, S3ObjectStore)
        assert app.state.settings.migration_database_url is not None


async def test_startup_fails_fast_without_object_store(db_env) -> None:
    from app.auth.setup import StartupConfigError
    from app.main import create_app
    from tests.conftest import new_ed25519_pem

    app = create_app(
        Settings(
            database_url=db_env.app_url,
            jwt_private_key=new_ed25519_pem(),
            redis_url="redis://localhost",
            mail_backend="console",
            debug=True,
        )
    )
    with pytest.raises(StartupConfigError, match="S3_ENDPOINT_URL is required"):
        async with app.router.lifespan_context(app):
            pass
