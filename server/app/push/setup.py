"""Build the allowed push origins from settings; fail fast without echoing the value."""

from app.auth.setup import StartupConfigError
from app.push.endpoint import PushOrigins
from app.settings import Settings


def build_push_origins(settings: Settings) -> PushOrigins:
    try:
        return PushOrigins.parse(settings.push_allowed_origins)
    except ValueError:
        raise StartupConfigError(
            "OPENDONG_PUSH_ALLOWED_ORIGINS must be a comma-separated list of https origins "
            "(https://host or https://host:port, lowercase, no path)"
        ) from None
