"""Build the allowed push origins from settings; fail fast without echoing the value."""

from app.auth.setup import StartupConfigError
from app.push.endpoint import PushOrigins
from app.settings import Settings


def build_push_origins(settings: Settings) -> PushOrigins:
    try:
        PushOrigins.parse(settings.push_allowed_origins)
    except ValueError:
        raise StartupConfigError(
            "OPENDONG_PUSH_ALLOWED_ORIGINS must be a comma-separated list of https origins "
            "(https://host or https://host:port, lowercase, no path)"
        ) from None
    try:
        return PushOrigins.parse(settings.push_allowed_origins, settings.push_app_origin)
    except ValueError:
        raise StartupConfigError(
            "OPENDONG_PUSH_APP_ORIGIN must be one of the origins in OPENDONG_PUSH_ALLOWED_ORIGINS"
        ) from None
