"""Startup check of the billing settings; fails fast without echoing values."""

import logging
import os

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.auth.setup import StartupConfigError
from app.billing.bazaar import check_api_token
from app.billing.skus import all_skus
from app.settings import ENV_PREFIX, Settings

logger = logging.getLogger("opendong.billing")

# The environment variable of the first version of the switch. It has no effect any more.
RETIRED_VARIABLE = f"{ENV_PREFIX}ENTITLEMENT_ENFORCED"

_ENFORCED = text("SELECT billing_enforced()")

# What the old variable could say "on" with (any other value counts as off).
_TRUE_VALUES = frozenset({"1", "true", "yes", "on", "t", "y"})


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


def skus_on_sale(settings: Settings) -> frozenset[str]:
    """The SKU ids that can be bought (OPENDONG_BILLING_SKUS); empty means all of them. An id
    that does not exist fails the start."""
    known = frozenset(info.sku for info in all_skus())
    parts = (part.strip() for part in (settings.billing_skus or "").split(","))
    named = frozenset(part for part in parts if part)
    if not named:
        return known
    if not named <= known:
        logger.error("OPENDONG_BILLING_SKUS names a SKU that does not exist")
        raise StartupConfigError(
            "OPENDONG_BILLING_SKUS must be a comma-separated list of: " + ", ".join(sorted(known))
        )
    return named


def check_billing(settings: Settings, enforced: bool) -> None:
    """Refuse to start when enforcement is on (``enforced``, from the database) but billing
    cannot work, when the token file or base URL is unusable, or when the list of products on
    sale names an unknown one. No token file and enforcement off is the normal state of a
    self-hosted server."""
    skus_on_sale(settings)
    retired = os.environ.get(RETIRED_VARIABLE)
    if retired is not None:
        logger.warning(
            "%s is set but no longer used: the switch is in the database "
            "(python -m app.billing.cli enforce on|off|status)",
            RETIRED_VARIABLE,
        )
        # An operator who still sets the old variable to true expects enforcement. The database
        # says off, so the server would run without it: refuse to start instead of failing open.
        if retired.strip().lower() in _TRUE_VALUES and not enforced:
            logger.error(
                "%s asks for enforcement but the database switch is off; refusing to start",
                RETIRED_VARIABLE,
            )
            raise StartupConfigError(
                f"{RETIRED_VARIABLE} is set to a true value but it has no effect any more and "
                "the database switch is off: run `python -m app.billing.cli enforce on` first "
                f"(then unset {RETIRED_VARIABLE}), or unset it to run without enforcement"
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
