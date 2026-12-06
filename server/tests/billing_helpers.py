"""Helpers of the billing API tests: a fake Bazaar behind an httpx transport (no network), and a
small shop around the API fixtures."""

import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from urllib.parse import unquote

import httpx

from app.billing.bazaar import AUTH_HEADER, BazaarClient
from tests.conftest import AuthApi
from tests.groups_helpers import User, Users

BASE_URL = "https://bazaar.test/devapi/v2/api"
PACKAGE = "io.github.opendong.test"
API_TOKEN = "test-api-token-0123456789abcdef"


def ms(value: datetime) -> int:
    return int(value.timestamp() * 1000)


def later(**delta: float) -> datetime:
    return datetime.now(UTC) + timedelta(**delta)


@dataclass
class FakeBazaar:
    """Answers the three Bazaar calls from tables the test fills. ``down`` makes every call fail
    like a network error, ``status`` forces an HTTP status. ``before`` runs at the start of every
    request (a test uses it to look at the database while Bazaar is being called)."""

    inapp: dict[tuple[str, str], dict] = field(default_factory=dict)
    subs: dict[tuple[str, str], dict] = field(default_factory=dict)
    active: dict[str, list[dict]] = field(default_factory=dict)
    calls: list[tuple[str, str]] = field(default_factory=list)  # (operation, token)
    down: bool = False
    status: int | None = None
    before: Callable[[], Awaitable[None]] | None = None
    api_tokens: set[str] = field(default_factory=set)
    attempts: int = 0  # every request, also the ones that fail

    def __post_init__(self) -> None:
        self.transport = httpx.MockTransport(self._handle)

    def client(self, *, use_active_subscriptions: bool = False) -> BazaarClient:
        return BazaarClient(
            BASE_URL,
            API_TOKEN,
            PACKAGE,
            use_active_subscriptions=use_active_subscriptions,
            transport=self.transport,
        )

    # ---- what the test says Bazaar knows
    def chat(self, token: str, payload: str | None, *, state: int = 0, sku: str = "chat_unlock"):
        self.inapp[(sku, token)] = {
            "purchaseState": state,
            "purchaseTime": ms(later(minutes=-5)),
            "developerPayload": payload,
        }

    def sub(self, sku: str, token: str, until: datetime, *, linked: str | None = None) -> None:
        """What ``get_subscription`` answers. Bazaar answers only for the INITIAL token of a
        subscription: never register a renewal token here, use ``active_for`` (the unverified
        active-subscriptions endpoint). ``linked`` is a linkedSubscriptionToken that the answer
        carries anyway; the server must not bind it (what it names is not verified)."""
        self.subs[(sku, token)] = self._sub_doc(until, linked)

    @staticmethod
    def _sub_doc(until: datetime, linked: str | None) -> dict:
        doc = {
            "autoRenewing": True,
            "validUntilTimestampMsec": ms(until),
            "initiationTimestampMsec": ms(until - timedelta(days=30)),
        }
        if linked:
            doc["linkedSubscriptionToken"] = linked
        return doc

    def active_for(self, token: str, sku: str, until: datetime, *, linked: str | None = None):
        self.active.setdefault(token, []).append({"sku": sku, **self._sub_doc(until, linked)})

    def count(self, operation: str) -> int:
        return sum(1 for op, _ in self.calls if op == operation)

    # ---- the transport
    async def _handle(self, request: httpx.Request) -> httpx.Response:
        self.attempts += 1
        if self.before is not None:
            await self.before()
        self.api_tokens.add(request.headers.get(AUTH_HEADER, ""))
        if self.down:
            raise httpx.ConnectError("down")
        parts = [
            unquote(p) for p in request.url.path.removeprefix("/devapi/v2/api").split("/") if p
        ]
        if self.status is not None:
            self.calls.append(("forced", parts[-1]))
            return httpx.Response(self.status, json={"error": "denied"})
        match parts:
            case ["validate", _, "inapp", sku, "purchases", token]:
                self.calls.append(("validate_inapp", token))
                doc = self.inapp.get((sku, token))
            case ["applications", _, "subscriptions", sku, "purchases", token]:
                self.calls.append(("get_subscription", token))
                doc = self.subs.get((sku, token))
            case ["applications", _, "active-subscriptions", token]:
                self.calls.append(("get_active_subscriptions", token))
                doc = {"subscriptions": self.active[token]} if token in self.active else None
            case _:
                return httpx.Response(404, content=json.dumps({"error": "not_found"}))
        if doc is None:
            return httpx.Response(404, json={"error": "not_found"})
        return httpx.Response(200, json=doc)


class Shop:
    def __init__(self, api: AuthApi, bazaar: FakeBazaar) -> None:
        self.api = api
        self.bazaar = bazaar
        self.users = Users(api)
        self.billing = api.app.state.billing
        self.created_lazily = False  # set by the fixture: no client existed at startup

    async def user(self, name: str | None = None) -> User:
        return await self.users.new(name)

    async def intent(self, user: User, sku: str = "chat_unlock") -> str:
        r = await user.post("/v1/billing/intents", {"sku": sku})
        assert r.status_code == 201, r.text
        return r.json()["payload"]

    async def buy(
        self, user: User, sku: str, token: str, payload: str | None = None
    ) -> httpx.Response:
        """``payload`` None leaves it out of the body: the restore path."""
        body = {"sku": sku, "purchase_token": token}
        if payload is not None:
            body["payload"] = payload
        return await user.post("/v1/billing/purchases", body)

    async def pay_chat(self, user: User, token: str | None = None) -> httpx.Response:
        token = token or "chat-token-1"
        payload = await self.intent(user, "chat_unlock")
        self.bazaar.chat(token, payload)
        return await self.buy(user, "chat_unlock", token, payload)

    async def pay_media(
        self,
        user: User,
        token: str | None = None,
        *,
        sku: str = "media_30d",
        until: datetime | None = None,
        linked: str | None = None,
    ) -> httpx.Response:
        """``linked`` makes ``token`` a renewal token of the subscription ``linked``: Bazaar's
        status API does not know it, only the active-subscriptions endpoint does, so the shop
        must be made with ``bazaar_use_active_subscriptions=True``."""
        token = token or "media-token-1"
        payload = await self.intent(user, sku)
        if linked is None:
            self.bazaar.sub(sku, token, until or later(days=30))
        else:
            self.bazaar.active_for(token, sku, until or later(days=30), linked=linked)
        return await self.buy(user, sku, token, payload)

    async def entitlements(self, user: User) -> dict:
        r = await user.get("/v1/billing/entitlements")
        assert r.status_code == 200, r.text
        return r.json()

    async def sql(self, sql: str, **params: object) -> list[tuple]:
        return await self.api.sql(sql, **params)
