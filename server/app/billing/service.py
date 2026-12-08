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
import ipaddress
import logging
import math
import secrets
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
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
from app.billing.cap import RETRY_AFTER_SECONDS as CAP_RETRY_AFTER_SECONDS
from app.billing.cap import BazaarCallCap
from app.billing.refresh import RefreshHalted, ask_bazaar
from app.billing.schemas import IntentIn, PurchaseIn
from app.billing.setup import skus_on_sale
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
# How long a process keeps the answer of billing_enforced() for the flag the billing routes
# report (/billing/products, /billing/entitlements). The SQL gate of the chat does not use this
# cache: it reads the row on every call, so a flip counts there at once.
ENFORCED_TTL_SECONDS = 5.0
_SECONDS_PER_DAY = 86400

# SQLSTATEs the billing functions raise (migration 0019).
_SQLSTATE_CONFLICT = "OD409"
_WRONG_CALLER = "42501"
_BAD_INPUT = "22023"
# billing_assert_caller raises 42501 with a message that starts with this; any other 42501 (a
# privilege or row-level security error) is a bug and stays a 500.
_CALLER_MESSAGE = "billing:"

_INTENT_CREATE = text("SELECT expires_at FROM billing_intent_create(:u, :sku, CAST(:h AS bytea))")
_INTENT_CONSUME = text("SELECT billing_intent_consume(:u, :sku, CAST(:h AS bytea))")
_BIND = text(
    "SELECT id FROM billing_purchase_bind(:u, :sku, :kind, :token, "
    "CAST(:linked AS text), CAST(:valid_until AS timestamptz), "
    "CAST(:purchased_at AS timestamptz))"
)
_DUE = text("SELECT id, sku, kind, token, checked_at FROM billing_purchase_due(:u)")
# ``seen`` is the checked_at that _DUE returned: the row is written only if it is unchanged.
_REFRESH = text(
    "SELECT id FROM billing_purchase_refresh(:u, :id, CAST(:valid_until AS timestamptz), "
    "CAST(:state AS text), NULL, CAST(:seen AS timestamptz))"
)
_NOW = text("SELECT now()")
_ENFORCED = text("SELECT billing_enforced()")
_ACTIVE = text("SELECT entitlement_active(:u, :kind)")
_LIST = text("SELECT id, sku, kind, valid_until, state FROM billing_purchase_list(:u)")


def billing_unavailable(*, retry: bool = False, retry_after: int = RETRY_AFTER_SECONDS) -> ApiError:
    """503 ``billing_unavailable``. Retry-After only when trying again can help."""
    return ApiError(
        503, "billing_unavailable", {"Retry-After": str(retry_after)} if retry else None
    )


def cap_reached() -> ApiError:
    """503 ``billing_unavailable``: the server-wide hourly cap on Bazaar calls is used up."""
    return billing_unavailable(retry=True, retry_after=CAP_RETRY_AFTER_SECONDS)


def ip_key(ip: str) -> str:
    """The key of the per-address limit: an IPv4 address as it is, an IPv6 address as its /64
    network (one subscriber holds a whole /64, so single addresses would be no limit at all).
    An IPv4-mapped IPv6 address counts as its IPv4 address; anything unparsable as it is."""
    try:
        address = ipaddress.ip_address(ip)
    except ValueError:
        return ip
    if isinstance(address, ipaddress.IPv6Address):
        if address.ipv4_mapped is not None:
            return str(address.ipv4_mapped)
        return str(ipaddress.IPv6Network((address, 64), strict=False))
    return str(address)


def payload_hash(payload: str) -> bytes:
    """What the database stores of an intent payload."""
    return hashlib.sha256(payload.encode()).digest()


def _translate(exc: DBAPIError) -> ApiError | None:
    """The API error of a billing SQLSTATE, or None for anything else (which stays a 500)."""
    state = getattr(exc.orig, "sqlstate", None)
    if state == _SQLSTATE_CONFLICT:
        return ApiError(409, "purchase_bound_to_another_account")
    if state == _WRONG_CALLER:
        # The account was deleted while the request was running (billing_assert_caller). Another
        # 42501 (a missing privilege, row-level security) is not that: it stays a 500.
        if str(exc.orig).startswith(
            _CALLER_MESSAGE
        ):  # asyncpg: the text of the error is the message
            return unauthenticated()
        return None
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
        # What can be bought now. Binding, refresh and restore do not look at it.
        self.on_sale = skus_on_sale(settings)
        # The server-wide hourly cap on calls to Bazaar, in the Redis of the rate limiter.
        self.cap = BazaarCallCap(auth.limiter.redis, settings.bazaar_calls_per_hour)
        # The switch (billing_enforced(), migration 0020) as last read, and when. It saves a query
        # per request for the flag the routes report: a flip with the owner CLI shows there within
        # ENFORCED_TTL_SECONDS (the SQL gate does not use it). Tests set the TTL to 0.
        self.enforced_ttl = ENFORCED_TTL_SECONDS
        self._enforced: bool | None = None
        self._enforced_at = 0.0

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

    async def _gate(self) -> bool:
        """Take one unit of the hourly cap before a Bazaar call; False: do not call."""
        return await self.cap.take()

    async def aclose(self) -> None:
        if self.client is not None:
            await self.client.aclose()

    async def enforced(self, session: AsyncSession | None = None) -> bool:
        """Whether the server acts on entitlements: the row of ``billing_config`` through
        ``billing_enforced()``, never a setting. ``session`` (the caller's open session) is used
        for the query when given, else a short transaction of its own."""
        now = time.monotonic()
        if self._enforced is not None and now - self._enforced_at < self.enforced_ttl:
            return self._enforced
        if session is not None:
            value = (await session.execute(_ENFORCED)).scalar_one()
        else:
            async with self.auth.sm() as s, s.begin():
                value = (await s.execute(_ENFORCED)).scalar_one()
        self._enforced, self._enforced_at = bool(value), now
        return self._enforced

    # ------------------------------------------------------------------ products
    async def products(self) -> dict[str, Any]:
        return {
            "configured": self.configured,
            "enforced": await self.enforced(),
            "products": [
                {"sku": info.sku, "kind": info.kind.value, "period_days": info.days}
                for info in all_skus()
                if info.sku in self.on_sale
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
            enforced = await self.enforced(s)
        chat = self._view(EntitlementKind.CHAT, active, rows, now)
        media = self._view(EntitlementKind.MEDIA, active, rows, now)
        return {
            "enforced": enforced,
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
        """Whether ``subject`` holds an active ``kind`` entitlement (any group grant counts).

        The chat gating itself is in SQL (``chat_gate_reason``, migration 0020) and does not call
        this; it is for other callers that need the plain answer. Returns True when enforcement
        is off in the database (``billing_enforced()``: a self-hosted fork never meets a
        paywall); otherwise the SQL function ``entitlement_active`` answers, which counts
        purchases and grants (a group grant also covers people who join the group later).

        ``session_or_user`` is either the caller's open session (its transaction is used, so the
        answer is consistent with the caller's other reads; ``subject`` defaults to the session's
        own user, and may name another account such as the event organizer), or a user id, in
        which case that user is the subject and a short transaction of its own is used.
        ``ValueError`` for an unknown ``kind``.
        """
        kind = EntitlementKind(kind)
        session = session_or_user if isinstance(session_or_user, AsyncSession) else None
        if not await self.enforced(session):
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
        if info.sku not in self.on_sale:
            raise ApiError(422, "unknown_sku")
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

        The rate limits come first, before the intent and before any Bazaar call, on both paths
        (``PURCHASE_PER_USER``, ``PURCHASE_PER_IP``): a missing intent costs a Bazaar call too.

        Then three steps, never inside one transaction: (1) the payload, if there is one, is
        looked up in its own short transaction, (2) Bazaar is asked with no transaction open,
        (3) the purchase is bound in a new short transaction. Nothing is stored when Bazaar
        fails.

        * A payload this account issued for this sku (used or expired is fine): the normal path.
          A one-time purchase must carry it as Bazaar's developer payload.
        * No payload, or one this account did not issue (a new device, or an account that was
          deleted and created again, whose intents the deletion removed): the **restore path**
          (owner decision 2026-12-05). The token is bound to the account that asks when Bazaar
          confirms it is paid (state normal, never refunded; a subscription ending in the future)
          for this sku and no other account holds it (SQLSTATE OD409, 409).
        """
        info = _sku(body.sku)
        if not self.configured:
            raise billing_unavailable()
        uid = ctx.user_id
        await self.auth.limiter.hit("billing:purchase", str(uid), *PURCHASE_PER_USER)
        await self.auth.limiter.hit("billing:purchase:ip", ip_key(ip), *PURCHASE_PER_IP)
        # (1) Used or expired is fine (a restore after a reinstall sends an old payload).
        issued = False
        if body.payload is not None:
            with _translated():
                async with self.auth._user(uid) as s:
                    issued = bool(
                        (
                            await s.execute(
                                _INTENT_CONSUME,
                                {"u": uid, "sku": info.sku, "h": payload_hash(body.payload)},
                            )
                        ).scalar_one()
                    )
        # (2) No database transaction is open here.
        if info.type is SkuType.ONE_TIME:
            valid_until, linked = None, None
            purchased_at = await self._check_one_time(info, body, issued=issued)
        else:
            sub = await self._check_subscription(info, body.purchase_token)
            if not issued and sub.valid_until <= datetime.now(UTC):
                raise ApiError(422, "purchase_not_valid")  # nobody holds a subscription that ended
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

    async def _check_one_time(self, info: SkuInfo, body: PurchaseIn, *, issued: bool) -> datetime:
        """The purchase time of a paid one-time purchase.

        ``issued``: the payload is one this account issued, and Bazaar's developer payload must be
        that payload (a constant-time compare). Otherwise (the restore path) the state alone
        decides: only a normal purchase passes, a refunded one never does. Bazaar's answer is the
        only protection there, the refund record having been erased with the old account."""
        client = self._bazaar()
        if not await self._gate():
            raise cap_reached()
        try:
            result = await client.validate_inapp(info.sku, body.purchase_token)
        except (BazaarUnavailable, BazaarRejected) as exc:
            raise _bazaar_failure(exc, not_found="purchase_not_valid") from None
        if not result.is_valid:
            raise ApiError(422, "purchase_not_valid")
        if issued:
            sent, mine = result.developer_payload, body.payload
            if (
                sent is None
                or mine is None
                or not hmac.compare_digest(sent.encode(), mine.encode())
            ):
                raise ApiError(422, "purchase_not_valid")
        return result.purchased_at

    async def _check_subscription(self, info: SkuInfo, token: str) -> SubscriptionResult:
        """Bazaar answers only for the INITIAL token of a subscription. A rejection (also a
        restore that sends only a renewal token) is ``purchase_not_found``, unless the
        unverified active-subscriptions endpoint is enabled and knows the token.

        **The linked token.** What Bazaar's ``linkedSubscriptionToken`` names (the first token of
        the subscription, or the previous one) is not verified: still to be verified with real
        calls (ADR-0011). So the answer of ``get_subscription`` (the initial token, by the docs)
        is returned **without** a linked token: the token that was sent is the first token, and
        ``billing_purchase_due`` asks Bazaar about it. Only the answer of the active-subscriptions
        fallback (a token that is not the initial one) keeps its linked token, and then that
        token is what the refresh asks Bazaar about."""
        client = self._bazaar()
        if not await self._gate():
            raise cap_reached()
        try:
            return replace(await client.get_subscription(info.sku, token), linked_token=None)
        except BazaarUnavailable as exc:
            raise _bazaar_failure(exc, not_found="purchase_not_found") from None
        except BazaarRejected as exc:
            error = _bazaar_failure(exc, not_found="purchase_not_found")
            if error.status != 422 or not self.settings.bazaar_use_active_subscriptions:
                raise error from None
        if not await self._gate():
            raise cap_reached()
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
        has its check time moved, so it cannot starve the others. An answer is written only if
        the row's ``checked_at`` is still the one that was read (a bind or refresh in between
        made it stale). Every call counts against the server-wide hourly cap
        (``BAZAAR_CALLS_PER_HOUR``): when it is reached the answers already got are written, and
        the route answers 503 ``billing_unavailable`` with Retry-After 300.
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
        capped = False
        for row in due[:MAX_REFRESH_ROWS]:
            # What Bazaar says, and what a row it cannot answer for gets (only its check time
            # moves), is in app.billing.refresh; the rules for what is written are in SQL
            # (billing_refresh_apply), shared with the owner's sweep. The state ``expired`` is
            # never written, and never needed: ``entitlement_active`` and the entitlement view
            # check ``valid_until``. The day 15 deletion job must use ``valid_until`` too.
            try:
                answer = await ask_bazaar(client, row["sku"], row["token"], self._gate)
            except RefreshHalted as halt:  # Bazaar is down or refuses our token: end the round
                capped = halt.reason == "cap"
                break
            updates.append(
                {
                    "id": row["id"],
                    "valid_until": answer.valid_until,
                    "state": answer.state,
                    # What _DUE read: a bind or refresh that happened while Bazaar was asked
                    # makes this answer stale, and the database skips it.
                    "seen": row["checked_at"],
                }
            )
        if updates:
            with _translated():
                async with self.auth._user(uid) as s:
                    for update in updates:
                        await s.execute(_REFRESH, {"u": uid, **update})
        if capped:
            raise cap_reached()
