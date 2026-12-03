"""Helpers of the fund tests (0011): the write door as the application role and what the fund
holds (read as the superuser). Carol holds the fund unless a test says otherwise: she is a
member who is not an admin, so what the custodian may see is not what an admin may see."""

import hashlib

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from tests.conftest import DbEnv, admin_query
from tests.events_helpers import World
from tests.expenses_helpers import Sm, constraint, tenant
from tests.ledger_helpers import new_id

CREATE = "SELECT ledger_create_transfer(:id, :kind, :from_, :to_, :amount, :note, :hash)"
CONFIRM = "SELECT ledger_confirm_transfer(:id)"
REJECT = "SELECT ledger_reject_transfer(:id)"
CANCEL = "SELECT ledger_cancel_transfer(:id)"
# The fund operations of the API: operationId -> (method, path below the group). Their IDOR
# cases are in test_fund_api.py.
FUND_ROUTES = {
    "fundGet": ("GET", "/fund"),
    "fundStatementGet": ("GET", "/fund/statement"),
    "custodianOfferPut": ("PUT", "/fund/custodian-offer"),
    "custodianOfferDelete": ("DELETE", "/fund/custodian-offer"),
    "custodianOfferAccept": ("POST", "/fund/custodian-offer/accept"),
    "transfersList": ("GET", "/transfers"),
    "transferCreate": ("POST", "/transfers"),
    "transferConfirm": ("POST", "/transfers/{transfer}/confirm"),
    "transferReject": ("POST", "/transfers/{transfer}/reject"),
    "transferCancel": ("POST", "/transfers/{transfer}/cancel"),
}
OFFER = "SELECT ledger_offer_custodian(:p)"
WITHDRAW = "SELECT ledger_withdraw_custodian_offer()"
ACCEPT = "SELECT ledger_accept_custodian_offer()"


async def set_custodian(world: World, name: str | None) -> None:
    """Through the group route, as an admin does it."""
    r = await world.alice.patch(
        f"/v1/groups/{world.group['id']}",
        {"custodian_person_id": None if name is None else world.pid[name]},
    )
    assert r.status_code == 200, r.text


def request(
    world: World,
    kind: str,
    member: str,
    amount: int,
    *,
    transfer_id: str | None = None,
    note: str | None = None,
) -> dict:
    """The arguments of a fund transfer that names ``member``; the fund side stays NULL."""
    transfer_id = transfer_id or new_id()
    person = world.pid[member]
    return {
        "id": transfer_id,
        "kind": kind,
        "from_": person if kind == "deposit" else None,
        "to_": None if kind == "deposit" else person,
        "amount": amount,
        "note": note,
        "hash": hashlib.sha256(f"{kind}:{member}:{amount}:{note}".encode()).digest(),
    }


async def run(world: World, sm: Sm, who: str, statement: str, params: dict | None = None):
    """One statement in its own transaction of the application role."""
    async with tenant(world, sm, who) as s:
        result = await s.execute(text(statement), params or {})
        return result.scalar_one_or_none() if result.returns_rows else None


async def create(
    world: World, sm: Sm, who: str, kind: str, member: str, amount: int, **fields: object
) -> str:
    params = request(world, kind, member, amount, **fields)
    assert await run(world, sm, who, CREATE, params) is True
    return params["id"]


async def decide(world: World, sm: Sm, who: str, statement: str, transfer_id: str) -> None:
    await run(world, sm, who, statement, {"id": transfer_id})


async def deposit(world: World, sm: Sm, member: str, amount: int, custodian: str = "carol") -> str:
    """A deposit the custodian records, so confirmed at once."""
    return await create(world, sm, custodian, "deposit", member, amount)


async def refused(
    world: World, sm: Sm, who: str, statement: str, params: dict | None, name: str
) -> None:
    with pytest.raises(DBAPIError) as excinfo:
        await run(world, sm, who, statement, params)
    assert constraint(excinfo) == name, str(excinfo.value.orig)


async def statuses(db_env: DbEnv) -> dict[str, str]:
    rows = await admin_query(db_env.admin_url, "SELECT id, status FROM ledger_transfers")
    return {str(i): status for i, status in rows}


async def cash(db_env: DbEnv, group_id: str) -> int:
    ((total,),) = await admin_query(
        db_env.admin_url,
        "SELECT COALESCE(sum(amount), 0) FROM ledger_lines "
        "WHERE group_id = :g AND account = 'fund'",
        g=group_id,
    )
    return int(total)


async def custodian_of(db_env: DbEnv, group_id: str) -> str | None:
    ((person,),) = await admin_query(
        db_env.admin_url, "SELECT custodian_person_id FROM groups WHERE id = :g", g=group_id
    )
    return None if person is None else str(person)


async def offered(db_env: DbEnv) -> list[str]:
    query = "SELECT offered_person_id FROM fund_custodian_offers"
    rows = await admin_query(db_env.admin_url, query)
    return [str(person) for (person,) in rows]


async def fund_state(db_env: DbEnv) -> list:
    """Every row of the fund and the journal, to show that nothing changed."""
    return [
        await admin_query(db_env.admin_url, f"SELECT t::text FROM {t} t ORDER BY 1")  # noqa: S608
        for t in ("ledger_transfers", "fund_custodian_offers", "ledger_entries", "ledger_lines")
    ]
