"""Gift codes (ADR-0011, "Gift codes"; migration 0024): reading the gift of a group and using a
code.

``gift_state`` and ``gift_redeem`` judge everything in the database for the caller of the session;
the application role has no right on the tables. A code is public, yet it is never logged."""

import logging
import unicodedata
from typing import Any

from sqlalchemy import text

from app.auth.service import AuthService
from app.billing.service import ip_key
from app.db import tenant_session
from app.errors import ApiError
from app.groups.membership import not_found
from app.groups.service import Membership

logger = logging.getLogger("opendong.gifts")

# Rate limits: (limit, window in seconds). The failure limits count unknown codes only.
GIFT_PER_USER = (20, 3600)
GIFT_FAILURES_PER_USER = (10, 3600)
GIFT_FAILURES_PER_IP = (60, 3600)
# The CHECK of migration 0024.
MIN_CODE, MAX_CODE = 4, 32

_PERSIAN = str.maketrans({"ي": "ی", "ى": "ی", "ك": "ک"})
_STATE = text(
    "SELECT can_redeem, active, valid_until, photos_max, photos_used, bytes_max, bytes_used "
    "FROM gift_state()"
)
_REDEEM = text("SELECT gift_redeem(:code)")
_REFUSALS = {
    "not_found": (404, "not_found"),
    "email_not_verified": (403, "email_not_verified"),
    "invalid": (404, "invalid_gift_code"),
    "account_used": (409, "gift_account_used"),
    "group_used": (409, "gift_group_used"),
    "active": (409, "gift_active"),
    "used_up": (409, "gift_used_up"),
}


def fold_code(raw: str) -> str | None:
    """The stored form of a code, or None when it cannot be one. The API and the operator command
    share it. Case, spaces, invisible characters, the Arabic forms of yeh and kaf, and Persian and
    Arabic digits make no difference."""
    folded = unicodedata.normalize("NFKC", unicodedata.normalize("NFKC", raw).casefold())
    kept = []
    for char in folded.translate(_PERSIAN):
        if unicodedata.category(char) in ("Zs", "Zl", "Zp", "Cc", "Cf"):
            continue
        digit = unicodedata.decimal(char, None)
        kept.append(char if digit is None else str(digit))
    code = "".join(kept)
    if not MIN_CODE <= len(code) <= MAX_CODE:
        return None
    return code if all(c.isalnum() or c in "-_" for c in code) else None


class GiftService:
    def __init__(self, auth: AuthService) -> None:
        self.auth = auth

    async def state(self, member: Membership) -> dict[str, Any]:
        async with tenant_session(member.user_id, member.group_id, sessionmaker=self.auth.sm) as s:
            row = (await s.execute(_STATE)).mappings().first()
        if row is None:  # no longer a member
            raise not_found()
        gift = {k: v for k, v in row.items() if k != "can_redeem"}
        return {
            "can_redeem": row["can_redeem"],
            "gift": None if row["valid_until"] is None else gift,
        }

    async def redeem(self, member: Membership, ip: str, raw: str) -> tuple[dict[str, Any], bool]:
        """The state after the call, and whether the gift started now."""
        user, address = str(member.user_id), ip_key(ip)
        await self.auth.limiter.hit("gift:usr", user, *GIFT_PER_USER)
        await self._reserve_failure(user, address)
        code = fold_code(raw)
        outcome = "invalid"
        if code is not None:
            async with tenant_session(
                member.user_id, member.group_id, sessionmaker=self.auth.sm
            ) as s:
                outcome = (await s.execute(_REDEEM, {"code": code})).scalar_one()
        if outcome != "invalid":
            await self._refund("gift-fail:usr", user)
            await self._refund("gift-fail:ip", address)
        if outcome not in ("created", "replay"):
            raise ApiError(*_REFUSALS[outcome])
        if outcome == "created":
            logger.info("gift started")
        return await self.state(member), outcome == "created"

    async def _reserve_failure(self, user: str, address: str) -> None:
        """Counted before the code is looked at, so parallel guesses cannot pass the limit."""
        await self.auth.limiter.hit("gift-fail:usr", user, *GIFT_FAILURES_PER_USER)
        try:
            await self.auth.limiter.hit("gift-fail:ip", address, *GIFT_FAILURES_PER_IP)
        except ApiError:
            await self._refund("gift-fail:usr", user)
            raise

    async def _refund(self, name: str, ident: str) -> None:
        try:
            await self.auth.limiter.refund(name, ident)
        except ApiError:  # the request already has its answer; the count expires by itself
            logger.warning("could not refund a rate-limit hit: store unavailable")
