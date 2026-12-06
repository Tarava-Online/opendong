"""Startup check of the billing settings; fails fast without echoing values."""

import logging
import os

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.auth.setup import StartupConfigError
from app.billing.bazaar import check_api_token
from app.settings import ENV_PREFIX, Settings

logger = logging.getLogger("opendong.billing")

# The environment variable of the first version of the switch. It has no effect any more.
RETIRED_VARIABLE = f"{ENV_PREFIX}ENTITLEMENT_ENFORCED"

_ENFORCED = text("SELECT billing_enforced()")


async def read_enforced(sessionmaker: async_sessionmaker[AsyncSession]) -> bool:
    """The switch as the database has it (``billing_enforced()``, migration 0020). Fails the
    start, with fixed words, when the database cannot answer (no connection, migration not
    applied): a server that cannot tell whether it must enforce does not guess."""
    try:
        async with sessionmaker() as session, session.begin():
            return bool((await session.execute(_ENFORCED)).scalar_one())
    except Exception as exc:  # any driver or network error; its message can quote the URL
        logger.error(
            "could not read billing_enforced() (%s); refusing to start", type(exc).__name__
        )
        raise StartupConfigError(
            "the entitlement switch (billing_enforced()) could not be read from the database; "
            "are the migrations applied?"
        ) from None


def check_billing(settings: Settings, enforced: bool) -> None:
    """Refuse to start when enforcement is on (``enforced``, from the database) but billing
    cannot work, or when the token file or base URL is unusable. No token file and enforcement
    off is the normal state of a self-hosted server."""
    if os.environ.get(RETIRED_VARIABLE) is not None:
        logger.warning(
            "%s is set but no longer used: the switch is in the database "
            "(python -m app.billing.cli enforce on|off|status)",
            RETIRED_VARIABLE,
        )
    if not settings.billing_configured:
        if enforced:
            logger.error(
                "enforcement is on in the database but billing is not configured "
                "(OPENDONG_BAZAAR_API_TOKEN_FILE unset, missing or empty); refusing to start"
            )
            raise StartupConfigError(
                "enforcement is on (python -m app.billing.cli enforce status) and needs "
                "OPENDONG_BAZAAR_API_TOKEN_FILE to name an existing, non-empty file"
            )
        return
    try:
        token = settings.read_bazaar_token()
        if token is None:
            raise ValueError("no token")
        check_api_token(token.get_secret_value())
    except (OSError, ValueError):  # never echo: the file content is the secret
        logger.error("the Bazaar API token file is unreadable or not a valid token")
        raise StartupConfigError(
            "OPENDONG_BAZAAR_API_TOKEN_FILE must contain one printable ASCII token"
        ) from None
    if not (settings.debug or settings.bazaar_base_url.startswith("https://")):
        logger.error("OPENDONG_BAZAAR_BASE_URL must be https")
        raise StartupConfigError("OPENDONG_BAZAAR_BASE_URL must be an https URL")
