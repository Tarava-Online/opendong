"""What Bazaar says about one stored purchase, as the arguments of the SQL refresh functions.

Used by ``POST /v1/billing/refresh`` (``app.billing.service``) and by the owner's refund sweep
(``app.billing.cli sweep``), so the two read Bazaar the same way. The **rules** for what is
written (a refund is final, a subscription ends exactly when Bazaar says, ``active`` only while
that end is in the future) live once, in the SQL function ``billing_refresh_apply`` of migration
0019; this module only asks Bazaar and passes the answer on. It touches no database.

A purchase token never enters an exception message or a log line here.
"""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime

from app.billing.bazaar import BazaarClient, BazaarRejected, BazaarUnavailable
from app.billing.skus import SkuType, UnknownSku, sku_info


class RefreshHalted(Exception):  # noqa: N818 - a signal for the caller's loop, not an error
    """Bazaar cannot be asked now: the network failed or answered 5xx/408/429/garbage
    (``unavailable``), it refused our own API token with 401 or 403 (``refused``), or the hourly
    cap on calls is reached (``cap``). Every other row would fail the same way, so the caller ends
    its round and writes nothing for this row."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class Answer:
    """The arguments of the SQL refresh function for one row. ``None`` leaves a value as it is,
    so ``Answer(None, None)`` only moves the check time."""

    valid_until: datetime | None
    state: str | None
    refunded: bool = False


TOUCH = Answer(None, None)

# Called before the Bazaar call; False means the call must not be made (the cap is reached).
Gate = Callable[[], Awaitable[bool]]


async def ask_bazaar(
    client: BazaarClient, sku: str, token: str, gate: Gate | None = None
) -> Answer:
    """One Bazaar call for a stored purchase (``token`` is the first token of a subscription).

    A row Bazaar cannot answer for (a retired product, a token it refuses for good, a token this
    client cannot send, an answer that is neither normal nor refunded) is a ``TOUCH``: only its
    check time moves, so it does not hold the first places in every round. ``RefreshHalted`` when
    Bazaar is unavailable or refuses our API token, or when ``gate`` (the server-wide cap on calls,
    ``app.billing.cap``) says no (reason ``cap``); the row is then left as it is."""
    try:
        info = sku_info(sku)
        if gate is not None and not await gate():
            raise RefreshHalted("cap")
        if info.type is SkuType.ONE_TIME:
            result = await client.validate_inapp(sku, token)
            if result.is_refunded:
                return Answer(None, "refunded", refunded=True)
            return Answer(None, "active") if result.is_valid else TOUCH
        sub = await client.get_subscription(sku, token)
        # The SQL function writes ``active`` only while this end is in the future.
        return Answer(sub.valid_until, "active")
    except (UnknownSku, ValueError):
        return TOUCH
    except BazaarUnavailable:
        raise RefreshHalted("unavailable") from None
    except BazaarRejected as exc:
        if exc.status in (401, 403):  # our token: every row would fail the same way
            raise RefreshHalted("refused") from None
        return TOUCH  # Bazaar does not know the token: the row stays as it is
