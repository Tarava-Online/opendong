"""Build the object store from settings; fail fast without echoing values."""

import ipaddress
from urllib.parse import urlsplit

from app.settings import Settings
from app.storage import ObjectStore
from app.storage.s3 import S3ObjectStore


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


def build_store(settings: Settings) -> ObjectStore:
    access = settings.s3_access_key.get_secret_value() if settings.s3_access_key else None
    secret = settings.s3_secret_key.get_secret_value() if settings.s3_secret_key else None
    endpoint = _required(settings.s3_endpoint_url, "OPENDONG_S3_ENDPOINT_URL")
    bucket = _required(settings.s3_bucket, "OPENDONG_S3_BUCKET")
    region = _required(settings.s3_region, "OPENDONG_S3_REGION")
    access = _required(access, "OPENDONG_S3_ACCESS_KEY")
    secret = _required(secret, "OPENDONG_S3_SECRET_KEY")
    invalid = StorageConfigError("OPENDONG_S3_ENDPOINT_URL must be an http(s) URL")
    try:
        parts = urlsplit(endpoint)
        _ = parts.port  # raises on a malformed port
    except ValueError:
        raise invalid from None
    # Credentials in the URL would end up in every presigned URL handed to clients.
    if parts.scheme not in ("http", "https") or not parts.hostname or "@" in parts.netloc:
        raise invalid
    # Photos travel over this URL, both from the server and through presigned URLs.
    if parts.scheme == "http" and not (settings.debug or _is_loopback(parts.hostname)):
        raise StorageConfigError(
            "OPENDONG_S3_ENDPOINT_URL must use https; plain http is allowed only for a "
            "loopback host or with OPENDONG_DEBUG=true"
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
