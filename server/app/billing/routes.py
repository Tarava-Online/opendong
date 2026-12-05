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
    return svc.products()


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

    The payload must be one this account issued for this SKU (used or expired is fine: a restore
    after a reinstall sends an old one); otherwise 403 ``unknown_intent``. Consequence of that
    rule (ADR-0011, decided): an account that was deleted and created again has no intents, as
    the deletion removes them, so its restore of a chat purchase is refused with 403 and the
    operator gives the entitlement with ``python -m app.billing.cli grant``. That is true for
    chat only: a re-created account can restore media with a fresh intent, because a
    subscription answer carries no developerPayload and the token binding is the real
    protection. There is deliberately no path that binds a token only because Bazaar says it is
    paid and nobody holds it.

    No database transaction is open while Bazaar is called. The same token sent again by the
    same account answers 200 and changes nothing; a token of another account answers 409.
    20 per hour per account and 60 per hour per address (429).
    """
    return await svc.purchase(ctx, body, ip)


@router.post("/refresh", operation_id="billingRefresh", response_model=EntitlementsOut)
async def refresh(svc: Service, ctx: Auth) -> dict:
    """Revalidate the due purchases with Bazaar (at most 5 per call), then answer the
    entitlements. A Bazaar failure keeps the last known state. 6 per hour per account."""
    return await svc.refresh(ctx)
