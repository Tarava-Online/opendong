"""Helpers of the debt and payment tests (0012): the write door as the application role."""

import hashlib

from tests.conftest import DbEnv, admin_query
from tests.events_helpers import World
from tests.expenses_helpers import Sm
from tests.fund_helpers import CREATE, fund_state, run
from tests.ledger_helpers import new_id

CREATE_DEBT = "SELECT ledger_create_debt(:id, :debtor, :creditor, :amount, :note, :hash)"
ACCEPT_DEBT = "SELECT ledger_accept_debt(:id)"
REJECT_DEBT = "SELECT ledger_reject_debt(:id)"
CANCEL_DEBT = "SELECT ledger_cancel_debt(:id)"
# The debt operations of the API: operationId -> (method, path below the group). Their IDOR
# cases are in test_debts_api.py.
DEBT_ROUTES = {
    "debtsList": ("GET", "/debts"),
    "debtCreate": ("POST", "/debts"),
    "debtAccept": ("POST", "/debts/{debt}/accept"),
    "debtReject": ("POST", "/debts/{debt}/reject"),
    "debtCancel": ("POST", "/debts/{debt}/cancel"),
}


def debt_request(
    world: World,
    debtor: str,
    creditor: str,
    amount: int,
    *,
    debt_id: str | None = None,
    note: str | None = None,
) -> dict:
    return {
        "id": debt_id or new_id(),
        "debtor": world.pid[debtor],
        "creditor": world.pid[creditor],
        "amount": amount,
        "note": note,
        "hash": hashlib.sha256(f"{debtor}:{creditor}:{amount}:{note}".encode()).digest(),
    }


def payment_request(
    world: World,
    sender: str,
    receiver: str,
    amount: int,
    *,
    transfer_id: str | None = None,
    note: str | None = None,
) -> dict:
    return {
        "id": transfer_id or new_id(),
        "kind": "payment",
        "from_": world.pid[sender],
        "to_": world.pid[receiver],
        "amount": amount,
        "note": note,
        "hash": hashlib.sha256(f"p:{sender}:{receiver}:{amount}:{note}".encode()).digest(),
    }


async def debt(
    world: World, sm: Sm, who: str, debtor: str, creditor: str, amount: int, **fields: object
) -> str:
    params = debt_request(world, debtor, creditor, amount, **fields)
    assert await run(world, sm, who, CREATE_DEBT, params) is True
    return params["id"]


async def pay(
    world: World, sm: Sm, who: str, sender: str, receiver: str, amount: int, **fields: object
) -> str:
    params = payment_request(world, sender, receiver, amount, **fields)
    assert await run(world, sm, who, CREATE, params) is True
    return params["id"]


async def debt_statuses(db_env: DbEnv) -> dict[str, str]:
    rows = await admin_query(db_env.admin_url, "SELECT id, status FROM ledger_debts")
    return {str(i): status for i, status in rows}


async def money_state(db_env: DbEnv) -> list:
    """Every row of the fund, the debts and the journal, to show that nothing changed."""
    debts = await admin_query(db_env.admin_url, "SELECT t::text FROM ledger_debts t ORDER BY 1")
    return [*await fund_state(db_env), debts]
