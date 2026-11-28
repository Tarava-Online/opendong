"""Build the auth service from settings; fail fast (without echoing values) when misconfigured."""

import ipaddress
import re

from argon2 import PasswordHasher
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.auth.clientip import ClientIpHeader
from app.auth.emailcode import EmailCodes
from app.auth.passwords import PasswordService
from app.auth.ratelimit import RateLimiter
from app.auth.service import AuthService
from app.auth.tokens import KeyConfigError, KeyRing
from app.mail import Mailer
from app.mail.setup import MailConfigError, build_mailer
from app.settings import Settings
from app.storage import ObjectStore
from app.storage.setup import StorageConfigError, build_store

REDIS_TIMEOUT_SECONDS = 2


class StartupConfigError(RuntimeError):
    """A required setting is missing or invalid. Never carries the value."""


def build_client_ip_header(settings: Settings) -> ClientIpHeader | None:
    name = (settings.client_ip_header or "").strip()
    sources = [s.strip() for s in (settings.client_ip_header_sources or "").split(",")]
    sources = [s for s in sources if s]
    if not name and not sources:
        return None
    if not name or not sources:
        raise StartupConfigError(
            "OPENDONG_CLIENT_IP_HEADER and OPENDONG_CLIENT_IP_HEADER_SOURCES must be set together"
        )
    if not re.fullmatch(r"[A-Za-z0-9-]+", name) or name.lower() == "x-forwarded-for":
        raise StartupConfigError("OPENDONG_CLIENT_IP_HEADER is not an accepted header name")
    try:
        networks = tuple(ipaddress.ip_network(s) for s in sources)
    except ValueError:
        raise StartupConfigError(
            "OPENDONG_CLIENT_IP_HEADER_SOURCES must be a comma-separated list of CIDRs"
        ) from None
    if any(n.prefixlen == 0 for n in networks):
        raise StartupConfigError("OPENDONG_CLIENT_IP_HEADER_SOURCES must not allow every address")
    return ClientIpHeader(name, networks)


def build_auth(
    settings: Settings,
    sessionmaker: async_sessionmaker[AsyncSession],
    *,
    redis_client: Redis | None = None,
    hasher: PasswordHasher | None = None,
    mailer: Mailer | None = None,
    store: ObjectStore | None = None,
) -> tuple[AuthService, Redis | None]:
    """Return the service and the Redis client this call created (None if one was injected).

    ``redis_client``, ``hasher``, ``mailer`` and ``store`` are test injection points."""
    if settings.jwt_private_key is None or not settings.jwt_private_key.get_secret_value().strip():
        raise StartupConfigError(
            "OPENDONG_JWT_PRIVATE_KEY (or OPENDONG_JWT_PRIVATE_KEY_FILE) is required"
        )
    if not settings.jwt_issuer.strip():
        raise StartupConfigError("OPENDONG_JWT_ISSUER must not be empty")
    try:
        keys = KeyRing(
            settings.jwt_private_key.get_secret_value(),
            settings.jwt_previous_public_keys,
            settings.jwt_issuer,
        )
    except KeyConfigError as exc:
        raise StartupConfigError(f"JWT key configuration is invalid: {exc}") from None
    ip_header = build_client_ip_header(settings)
    if mailer is None:
        try:
            mailer = build_mailer(settings)
        except MailConfigError as exc:
            raise StartupConfigError(str(exc)) from None
    if store is None:
        try:
            store = build_store(settings)
        except StorageConfigError as exc:
            raise StartupConfigError(str(exc)) from None
    created: Redis | None = None
    if redis_client is None:
        if settings.redis_url is None or not settings.redis_url.get_secret_value().strip():
            raise StartupConfigError("OPENDONG_REDIS_URL (or OPENDONG_REDIS_URL_FILE) is required")
        try:
            created = Redis.from_url(
                settings.redis_url.get_secret_value(),
                decode_responses=True,
                socket_timeout=REDIS_TIMEOUT_SECONDS,
                socket_connect_timeout=REDIS_TIMEOUT_SECONDS,
            )
        except ValueError:
            raise StartupConfigError("OPENDONG_REDIS_URL is not a valid Redis URL") from None
    client = redis_client or created
    if client is None:  # unreachable: one of the branches above set it
        raise StartupConfigError("no Redis client")
    service = AuthService(
        sessionmaker,
        keys,
        RateLimiter(client),
        PasswordService(hasher),
        EmailCodes(client),
        mailer,
        settings.trusted_proxy_hops,
        store,
        client_ip_header=ip_header,
    )
    return service, created
