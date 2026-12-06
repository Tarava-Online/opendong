"""/v1/billing/* endpoints (ADR-0011). Every route needs the signed-in user; none returns a
purchase token or a payload hash."""

from typing import Annotated

from fastapi import APIRouter, Depends, Request

from app.auth.deps import current_auth, request_ip
from app.auth.service import AuthContext
from app.billing.schemas import (
    EntitlementsOut,
    IntentIn,
    IntentOut,
    ProductsOut,
    PurchaseIn,
)
from app.billing.service import BillingService

router = APIRouter(prefix="/v1/billing", tags=["billing"])


def billing_service(request: Request) -> BillingService:
    return request.app.state.billing


Service = Annotated[BillingService, Depends(billing_service)]
Auth = Annotated[AuthContext, Depends(current_auth)]
Ip = Annotated[str, Depends(request_ip)]


@router.get("/products", operation_id="billingProducts", response_model=ProductsOut)
async def products(svc: Service, ctx: Auth) -> dict:
    """The products this server sells, with no prices: the app reads them from Bazaar."""
    return await svc.products()


@router.get("/entitlements", operation_id="billingEntitlements", response_model=EntitlementsOut)
async def entitlements(svc: Service, ctx: Auth) -> dict:
    """The real state of the account. ``enforced`` says whether the server acts on it."""
    return await svc.entitlements(ctx)


@router.post(
    "/intents", operation_id="billingIntentCreate", status_code=201, response_model=IntentOut
)
async def intent_create(body: IntentIn, svc: Service, ctx: Auth) -> dict:
    """A single-use payload for the Bazaar purchase. It is shown once; the server keeps only its
    SHA-256. 10 per hour per account, and that is the only limit."""
    return await svc.create_intent(ctx, body)


@router.post("/purchases", operation_id="billingPurchaseBind", response_model=EntitlementsOut)
async def purchase_bind(body: PurchaseIn, svc: Service, ctx: Auth, ip: Ip) -> dict:
    """Bind a Bazaar purchase to the signed-in account and answer its entitlements.

    ``payload`` is optional. A payload this account issued for this SKU (used or expired is
    fine) is the normal path: a one-time purchase must carry it as its developer payload. With
    no payload, or one this account did not issue, this is an automatic restore (owner decision
    2026-12-05, ADR-0011): a paid purchase that is bound to no account is bound to the account
    that asks. Bazaar must confirm it is paid (a one-time purchase in a normal state, never a
    refunded one: 422 ``purchase_not_valid``; a subscription whose end is in the future), for
    this SKU, and no other account may hold the token (409). That is also how an account that
    was deleted and created again gets its purchase back. Two accounts that share one Bazaar
    account can claim each other's purchase while it is unbound; the operator's ``grant``
    command settles disputes.

    The rate limits (20 per hour per account, 60 per hour per address, 429; an IPv6 address
    counts as its /64 network) come first, before any Bazaar call, on both paths. Every call to
    Bazaar also counts against a server-wide cap (300 per hour): past it the answer is 503
    ``billing_unavailable`` with Retry-After 300. No database transaction is open while Bazaar
    is called. The same token sent again by the same account answers 200 and changes nothing.
    """
    return await svc.purchase(ctx, body, ip)


@router.post("/refresh", operation_id="billingRefresh", response_model=EntitlementsOut)
async def refresh(svc: Service, ctx: Auth) -> dict:
    """Revalidate the due purchases with Bazaar (at most 5 per call), then answer the
    entitlements. A Bazaar failure keeps the last known state. 6 per hour per account. When the
    server-wide cap on Bazaar calls is reached: 503 ``billing_unavailable``, Retry-After 300."""
    return await svc.refresh(ctx)
