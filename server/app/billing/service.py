"""Billing: purchase intents, purchase binding, refresh and entitlements (ADR-0011).

**Transactions.** Every database call goes through the SECURITY DEFINER functions of migration
0019 as the signed-in user (``app.auth._user``: role ``opendong_app``, ``app.user_id`` set). The
writing functions lock the account's ``users`` row ``FOR SHARE`` until the end of their
transaction, which would stall a token refresh or a profile edit. So **no database transaction
is ever open while Bazaar is called**: a route reads or writes in a short transaction, closes
it, calls Bazaar, and writes the answer in a new short transaction.

**Secrets.** A purchase token, a payload and the Bazaar API token never enter a log line, an
exception message or an error detail from this module. Logs carry fixed words and the
SQLSTATE or class name only. Error bodies are the machine codes of ``app.errors``.
"""

import hashlib
import hmac
import logging
import math
import secrets
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.service import AuthContext, AuthService
from app.billing.bazaar import (
    MAX_TOKEN_LENGTH,
    BazaarClient,
    BazaarFeatureDisabled,
    BazaarRejected,
    BazaarUnavailable,
    SubscriptionResult,
)
from app.billing.schemas import IntentIn, PurchaseIn
from app.billing.skus import EntitlementKind, SkuInfo, SkuType, UnknownSku, all_skus, sku_info
from app.errors import ApiError, unauthenticated
from app.settings import Settings

logger = logging.getLogger("opendong.billing")

INTENT_PER_USER = (10, 3600)
REFRESH_PER_USER = (6, 3600)
# One intent allows unlimited calls to Bazaar for the same payload, so the bind has its own limits.
PURCHASE_PER_USER = (20, 3600)
PURCHASE_PER_IP = (60, 3600)
# Bazaar is asked about at most this many due purchases per refresh call.
MAX_REFRESH_ROWS = 5
RETRY_AFTER_SECONDS = 60
_SECONDS_PER_DAY = 86400

# SQLSTATEs the billing functions raise (migration 0019).
_SQLSTATE_CONFLICT = "OD409"
_WRONG_CALLER = "42501"
_BAD_INPUT = "22023"

_INTENT_CREATE = text("SELECT expires_at FROM billing_intent_create(:u, :sku, CAST(:h AS bytea))")
_INTENT_CONSUME = text("SELECT billing_intent_consume(:u, :sku, CAST(:h AS bytea))")
_BIND = text(
    "SELECT id FROM billing_purchase_bind(:u, :sku, :kind, :token, "
    "CAST(:linked AS text), CAST(:valid_until AS timestamptz), "
    "CAST(:purchased_at AS timestamptz))"
)
_DUE = text("SELECT id, sku, kind, token FROM billing_purchase_due(:u)")
_REFRESH = text(
    "SELECT id FROM billing_purchase_refresh(:u, :id, CAST(:valid_until AS timestamptz), "
    "CAST(:state AS text), NULL)"
)
_NOW = text("SELECT now()")
_ACTIVE = text("SELECT entitlement_active(:u, :kind)")
_LIST = text("SELECT id, sku, kind, valid_until, state FROM billing_purchase_list(:u)")


def billing_unavailable(*, retry: bool = False) -> ApiError:
    """503 ``billing_unavailable``. Retry-After only when trying again can help."""
    return ApiError(
        503, "billing_unavailable", {"Retry-After": str(RETRY_AFTER_SECONDS)} if retry else None
    )


def payload_hash(payload: str) -> bytes:
    """What the database stores of an intent payload."""
    return hashlib.sha256(payload.encode()).digest()


def _translate(exc: DBAPIError) -> ApiError | None:
    """The API error of a billing SQLSTATE, or None for anything else (which stays a 500)."""
    state = getattr(exc.orig, "sqlstate", None)
    if state == _SQLSTATE_CONFLICT:
        return ApiError(409, "purchase_bound_to_another_account")
    if state == _WRONG_CALLER:  # the account was deleted while the request was running
        return unauthenticated()
    if state == _BAD_INPUT:
        return ApiError(422, "purchase_not_valid")
    return None


@contextmanager
def _translated() -> Iterator[None]:
    """A billing SQLSTATE becomes its API error; any other database error stays as it is."""
    try:
        yield
    except DBAPIError as exc:
        error = _translate(exc)
        if error is None:
            raise
        raise error from None


def _sku(sku: str) -> SkuInfo:
    try:
        return sku_info(sku)
    except UnknownSku:
        raise ApiError(422, "unknown_sku") from None


def _bazaar_failure(exc: Exception, *, not_found: str) -> ApiError:
    """The API error of a failed Bazaar call.

    A 401 or 403 means our own API token is wrong (the client already logged one error line for
    the operator): never reject a paid purchase because of it."""
    if isinstance(exc, BazaarRejected) and exc.status not in (401, 403):
        return ApiError(422, not_found)
    return billing_unavailable(retry=isinstance(exc, BazaarUnavailable))


class BillingService:
    def __init__(
        self, auth: AuthService, settings: Settings, client: BazaarClient | None = None
    ) -> None:
        self.auth = auth
        self.settings = settings
        # Created on first use when billing is configured. Tests set it to a client over a fake
        # transport.
        self.client = client

    # ------------------------------------------------------------------ setup
    @property
    def configured(self) -> bool:
        return self.settings.billing_configured

    def _bazaar(self) -> BazaarClient:
        if self.client is None:
            if not self.configured:
                raise billing_unavailable()
            try:
                self.client = BazaarClient.from_settings(self.settings)
            except ValueError:  # the message could name a setting; the cause is logged once
                logger.error("billing: the Bazaar client could not be created from the settings")
                raise billing_unavailable() from None
        return self.client

    async def aclose(self) -> None:
        if self.client is not None:
            await self.client.aclose()

    # ------------------------------------------------------------------ products
    def products(self) -> dict[str, Any]:
        return {
            "configured": self.configured,
            "enforced": self.settings.entitlement_enforced,
            "products": [
                {"sku": info.sku, "kind": info.kind.value, "period_days": info.days}
                for info in all_skus()
            ],
        }

    # ------------------------------------------------------------------ entitlements
    async def entitlements(self, ctx: AuthContext) -> dict[str, Any]:
        """The real state of the signed-in account, whether or not enforcement is on."""
        uid = ctx.user_id
        async with self.auth._user(uid) as s:
            now = (await s.execute(_NOW)).scalar_one()
            active = {
                kind: (await s.execute(_ACTIVE, {"u": uid, "kind": kind.value})).scalar_one()
                for kind in EntitlementKind
            }
            rows = (await s.execute(_LIST, {"u": uid})).mappings().all()
        chat = self._view(EntitlementKind.CHAT, active, rows, now)
        media = self._view(EntitlementKind.MEDIA, active, rows, now)
        return {
            "enforced": self.settings.entitlement_enforced,
            "chat": {"active": chat["active"], "source": chat["source"]},
            "media": media,
        }

    @staticmethod
    def _view(
        kind: EntitlementKind, active: dict[EntitlementKind, bool], rows: Any, now: datetime
    ) -> dict[str, Any]:
        mine = [r for r in rows if r["kind"] == kind.value and r["state"] != "refunded"]
        live = [
            r
            for r in mine
            if r["state"] == "active" and (r["valid_until"] is None or now < r["valid_until"])
        ]
        is_active = bool(active[kind])
        source = None
        if is_active:
            source = "purchase" if live else "grant"
        valid_until = None
        if source == "purchase":
            valid_until = max((r["valid_until"] for r in live if r["valid_until"]), default=None)
        elif source is None:  # ended: tell the app when
            valid_until = max((r["valid_until"] for r in mine if r["valid_until"]), default=None)
        ends_in = None
        if source == "purchase" and valid_until is not None:
            ends_in = max(0, math.ceil((valid_until - now).total_seconds() / _SECONDS_PER_DAY))
        return {
            "active": is_active,
            "source": source,
            "valid_until": valid_until,
            "ends_in_days": ends_in,
        }

    async def entitlement_active_for(
        self,
        session_or_user: AsyncSession | uuid.UUID,
        kind: EntitlementKind | str,
        subject: uuid.UUID | None = None,
    ) -> bool:
        """Whether ``subject`` holds an active ``kind`` entitlement, for the chat gating (B3).

        Returns True without touching the database when ``ENTITLEMENT_ENFORCED`` is off (a
        self-hosted fork never meets a paywall); otherwise the SQL function
        ``entitlement_active`` answers, which counts purchases and grants (a group grant also
        covers people who join the group later).

        ``session_or_user`` is either the caller's open session (its transaction is used, so the
        answer is consistent with the caller's other reads; ``subject`` defaults to the session's
        own user, and may name another account such as the event organizer), or a user id, in
        which case that user is the subject and a short transaction of its own is used.
        ``ValueError`` for an unknown ``kind``.
        """
        kind = EntitlementKind(kind)
        if not self.settings.entitlement_enforced:
            return True
        query = text("SELECT entitlement_active(COALESCE(:subject, app_current_user_id()), :kind)")
        if isinstance(session_or_user, AsyncSession):
            params = {"subject": subject, "kind": kind.value}
            return bool((await session_or_user.execute(query, params)).scalar_one())
        params = {"subject": subject or session_or_user, "kind": kind.value}
        async with self.auth.sm() as s, s.begin():
            return bool((await s.execute(query, params)).scalar_one())

    # ------------------------------------------------------------------ intents
    async def create_intent(self, ctx: AuthContext, body: IntentIn) -> dict[str, Any]:
        """A random single-use payload for the app to hand to Bazaar. Only its SHA-256 is
        stored. The only limit is the rate limit: there is no cap on open intents."""
        if not self.configured:
            raise billing_unavailable()
        info = _sku(body.sku)
        await self.auth.limiter.hit("billing:intent", str(ctx.user_id), *INTENT_PER_USER)
        payload = secrets.token_urlsafe(32)
        with _translated():
            async with self.auth._user(ctx.user_id) as s:
                expires_at = (
                    await s.execute(
                        _INTENT_CREATE,
                        {"u": ctx.user_id, "sku": info.sku, "h": payload_hash(payload)},
                    )
                ).scalar_one()
        return {"payload": payload, "expires_at": expires_at}

    # ------------------------------------------------------------------ purchases
    async def purchase(self, ctx: AuthContext, body: PurchaseIn, ip: str) -> dict[str, Any]:
        """Bind a Bazaar purchase to the signed-in account.

        Three steps, never inside one transaction: (1) the intent is consumed in its own short
        transaction, (2) Bazaar is asked with no transaction open, (3) the purchase is bound in
        a new short transaction. Nothing is stored when Bazaar fails. One intent allows any
        number of calls (a restore re-sends it), so the rate limits sit before every Bazaar call:
        ``PURCHASE_PER_USER`` and ``PURCHASE_PER_IP``.
        """
        info = _sku(body.sku)
        if not self.configured:
            raise billing_unavailable()
        uid = ctx.user_id
        # (1) Used or expired is fine (a restore after a reinstall sends an old payload); one
        # that this account did not issue for this sku is not.
        with _translated():
            async with self.auth._user(uid) as s:
                issued = (
                    await s.execute(
                        _INTENT_CONSUME,
                        {"u": uid, "sku": info.sku, "h": payload_hash(body.payload)},
                    )
                ).scalar_one()
        if not issued:
            raise ApiError(403, "unknown_intent")
        await self.auth.limiter.hit("billing:purchase", str(uid), *PURCHASE_PER_USER)
        await self.auth.limiter.hit("billing:purchase:ip", ip, *PURCHASE_PER_IP)
        # (2) No database transaction is open here.
        if info.type is SkuType.ONE_TIME:
            valid_until, linked, purchased_at = None, None, await self._check_one_time(info, body)
        else:
            sub = await self._check_subscription(info, body.purchase_token)
            valid_until, linked, purchased_at = sub.valid_until, sub.linked_token, sub.started_at
            if linked is not None and len(linked) > MAX_TOKEN_LENGTH:
                # A paid purchase must not turn into a 422: the first token alone is bound.
                logger.warning("billing: Bazaar sent a linked token that is too long, ignored")
                linked = None
        # (3)
        with _translated():
            async with self.auth._user(uid) as s:
                await s.execute(
                    _BIND,
                    {
                        "u": uid,
                        "sku": info.sku,
                        "kind": info.kind.value,
                        "token": body.purchase_token,
                        "linked": linked,
                        "valid_until": valid_until,
                        "purchased_at": purchased_at,
                    },
                )
        logger.info("billing: a %s purchase was bound", info.kind.value)
        return await self.entitlements(ctx)

    async def _check_one_time(self, info: SkuInfo, body: PurchaseIn) -> datetime:
        """The purchase time of a valid one-time purchase made with this account's payload."""
        try:
            result = await self._bazaar().validate_inapp(info.sku, body.purchase_token)
        except (BazaarUnavailable, BazaarRejected) as exc:
            raise _bazaar_failure(exc, not_found="purchase_not_valid") from None
        sent = result.developer_payload
        same = sent is not None and hmac.compare_digest(sent.encode(), body.payload.encode())
        if not result.is_valid or not same:
            raise ApiError(422, "purchase_not_valid")
        return result.purchased_at

    async def _check_subscription(self, info: SkuInfo, token: str) -> SubscriptionResult:
        """Bazaar answers only for the INITIAL token of a subscription. A rejection (also a
        restore that sends only a renewal token) is ``purchase_not_found``, unless the
        unverified active-subscriptions endpoint is enabled and knows the token."""
        client = self._bazaar()
        try:
            return await client.get_subscription(info.sku, token)
        except BazaarUnavailable as exc:
            raise _bazaar_failure(exc, not_found="purchase_not_found") from None
        except BazaarRejected as exc:
            error = _bazaar_failure(exc, not_found="purchase_not_found")
            if error.status != 422 or not self.settings.bazaar_use_active_subscriptions:
                raise error from None
        try:
            entries = await client.get_active_subscriptions(token)
        except (BazaarUnavailable, BazaarRejected) as exc:
            raise _bazaar_failure(exc, not_found="purchase_not_found") from None
        except BazaarFeatureDisabled:
            raise ApiError(422, "purchase_not_found") from None
        found = next((e for e in entries if e.sku == info.sku), None)
        if found is None:
            raise ApiError(422, "purchase_not_found")
        return found

    # ------------------------------------------------------------------ refresh
    async def refresh(self, ctx: AuthContext) -> dict[str, Any]:
        """Revalidate the purchases that are due (ADR-0011, "Keeping state fresh").

        Reads the due rows in one short transaction and closes it, asks Bazaar for each one
        (at most ``MAX_REFRESH_ROWS``, one after the other, no transaction open), then writes
        the answers in a second short transaction. A failing Bazaar call never removes an
        entitlement: the row keeps its last state, and the first outage ends the round (every
        row would wait for the same timeout). A subscription never extends past its
        ``valid_until``. A row that Bazaar refuses for good (or whose product is retired) only
        has its check time moved, so it cannot starve the others.
        """
        uid = ctx.user_id
        await self.auth.limiter.hit("billing:refresh", str(uid), *REFRESH_PER_USER)
        if self.configured:
            await self._refresh_due(uid)
        return await self.entitlements(ctx)

    async def _refresh_due(self, uid: uuid.UUID) -> None:
        with _translated():
            async with self.auth._user(uid) as s:
                due = list((await s.execute(_DUE, {"u": uid})).mappings().all())
        if not due:
            return
        client = self._bazaar()
        updates: list[dict[str, Any]] = []
        for row in due[:MAX_REFRESH_ROWS]:
            # A row Bazaar cannot answer for (a retired product, a token it refuses for good, a
            # token this client cannot send) only gets its check time moved, so it does not hold
            # the first places on every refresh: valid_until and state stay as they are.
            touch = {"id": row["id"], "valid_until": None, "state": None}
            try:
                info = sku_info(row["sku"])
                if info.type is SkuType.ONE_TIME:
                    update = await self._refresh_one_time(client, row)
                else:
                    update = await self._refresh_subscription(client, row)
            except (UnknownSku, ValueError):
                update = touch
            except BazaarUnavailable:
                break
            except BazaarRejected as exc:
                if exc.status in (401, 403):  # our token: every row would fail the same way
                    break
                update = touch  # Bazaar does not know the token: the row stays as it is
            updates.append(update or touch)
        if not updates:
            return
        with _translated():
            async with self.auth._user(uid) as s:
                for update in updates:
                    await s.execute(_REFRESH, {"u": uid, **update})

    @staticmethod
    async def _refresh_one_time(client: BazaarClient, row: Any) -> dict[str, Any] | None:
        """None when Bazaar answers with a state that is neither normal nor refunded."""
        result = await client.validate_inapp(row["sku"], row["token"])
        if result.is_refunded:
            return {"id": row["id"], "valid_until": None, "state": "refunded"}
        if result.is_valid:
            return {"id": row["id"], "valid_until": None, "state": "active"}
        return None

    @staticmethod
    async def _refresh_subscription(client: BazaarClient, row: Any) -> dict[str, Any]:
        sub = await client.get_subscription(row["sku"], row["token"])
        # The state ``expired`` is never written, and never needed: ``entitlement_active`` and the
        # entitlement view check ``valid_until``, so a row whose period ended gives nothing, and
        # a renewal that moves ``valid_until`` forward needs no state change. The day 15
        # deletion job must use ``valid_until`` too, never ``state``.
        state = "active" if sub.valid_until > datetime.now(UTC) else None
        return {"id": row["id"], "valid_until": sub.valid_until, "state": state}
