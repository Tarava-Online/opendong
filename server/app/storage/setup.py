"""Build the object store from settings; fail fast without echoing values."""

import ipaddress
import logging
from urllib.parse import urlsplit

from app.settings import Settings
from app.storage import ObjectStore
from app.storage.encrypted import EncryptedObjectStore
from app.storage.s3 import S3ObjectStore
from app.storage.sealed import MediaKeyError, MediaKeys

logger = logging.getLogger("opendong.storage")


class StorageConfigError(RuntimeError):
    """A storage setting is missing or invalid. Never carries the value."""


def _required(value: str | None, name: str) -> str:
    cleaned = (value or "").strip()
    if not cleaned:
        raise StorageConfigError(f"{name} is required")
    return cleaned


def _is_loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:  # a name: what it resolves to is not checked
        return False


def _checked_url(value: str, name: str, *, plain_http: bool, rule: str) -> str:
    invalid = StorageConfigError(f"{name} must be an http(s) URL")
    try:
        parts = urlsplit(value)
        _ = parts.port  # raises on a malformed port
    except ValueError:
        raise invalid from None
    # Credentials in the URL would end up in every URL handed to clients.
    if parts.scheme not in ("http", "https") or not parts.hostname or "@" in parts.netloc:
        raise invalid
    if parts.scheme == "http" and not (plain_http or _is_loopback(parts.hostname)):
        raise StorageConfigError(f"{name} must use https; plain http is allowed only {rule}")
    return value


def build_media_keys(settings: Settings) -> MediaKeys | None:
    """The keys of ADR-0015, or None when stored objects are not encrypted."""
    text = settings.media_keys.get_secret_value().strip() if settings.media_keys else ""
    if not text:
        return None
    try:
        return MediaKeys(text)
    except MediaKeyError as exc:
        raise StorageConfigError(f"OPENDONG_MEDIA_KEYS is invalid: {exc}") from None


def build_s3_store(settings: Settings) -> S3ObjectStore:
    """The bucket as it is: with media keys its objects are encrypted."""
    access = settings.s3_access_key.get_secret_value() if settings.s3_access_key else None
    secret = settings.s3_secret_key.get_secret_value() if settings.s3_secret_key else None
    endpoint = _required(settings.s3_endpoint_url, "OPENDONG_S3_ENDPOINT_URL")
    bucket = _required(settings.s3_bucket, "OPENDONG_S3_BUCKET")
    region = _required(settings.s3_region, "OPENDONG_S3_REGION")
    access = _required(access, "OPENDONG_S3_ACCESS_KEY")
    secret = _required(secret, "OPENDONG_S3_SECRET_KEY")
    # Without media keys photos travel over this URL in plain form, from the server and through
    # presigned URLs. With them only encrypted objects do, and no client uses it.
    _checked_url(
        endpoint,
        "OPENDONG_S3_ENDPOINT_URL",
        plain_http=settings.debug or build_media_keys(settings) is not None,
        rule="for a loopback host, with OPENDONG_MEDIA_KEYS or with OPENDONG_DEBUG=true",
    )
    try:
        return S3ObjectStore(
            endpoint_url=endpoint,
            bucket=bucket,
            region=region,
            access_key=access,
            secret_key=secret,
        )
    except ValueError:
        raise StorageConfigError("the OPENDONG_S3_* settings are not valid") from None


def build_store(settings: Settings) -> ObjectStore:
    """The store the API uses."""
    store = build_s3_store(settings)
    keys = build_media_keys(settings)
    if keys is None:
        # Also what a lost or emptied key file looks like.
        logger.warning("no media key is set: photos and files are stored unencrypted")
        return store
    public_url = _checked_url(
        _required(settings.public_url, "OPENDONG_PUBLIC_URL"),
        "OPENDONG_PUBLIC_URL",
        plain_http=settings.debug,
        rule="for a loopback host or with OPENDONG_DEBUG=true",
    )
    return EncryptedObjectStore(store, keys, public_url)
