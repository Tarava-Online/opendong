"""Statement PDFs (ADR-0007, "Statements"): what a member and the custodian may download.

Nothing here reads more than the other ledger services already give the caller. A member's
statement is built from their own journal lines, transfers and debts. The custodian's statement
is built from the fund overview and the fund transfers recorded under their name: deposits,
refunds and payouts, never a balance, a debt or a payment between two other members. The
privacy of both rests on the services and row-level security they call; this module has no SQL
of its own except the group name and the members' names, which every member may read.
"""

import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import text
from starlette.concurrency import run_in_threadpool

from app.auth.service import AuthService
from app.db import tenant_session
from app.errors import ApiError
from app.groups.membership import not_found, read_roster
from app.groups.service import Membership
from app.ledger.debts import DebtService
from app.ledger.fund import FundService
from app.ledger.service import LedgerService
from app.ledger.statement import (
    MAX_ROWS,
    Column,
    Lang,
    Page,
    Section,
    day_text,
    digits,
    money,
    render_pdf,
)

PAGE = 100  # rows asked from a service at a time (its maximum)
STATEMENT_PER_USER = (5, 3600)  # like the data export; one counter for both statements
_GROUP_NAME = text("SELECT name FROM groups WHERE id = :g")
# A member's name is on their account, not on their group row. Active members only.
_MEMBER_NAMES = text("SELECT person_id, display_name FROM group_member_profiles()")

_TEXT: dict[Lang, dict[str, str]] = {
    "fa": {
        "me_title": "صورتحساب {name}",
        "fund_title": "صورتحساب صندوق",
        "fund_person": "صندوق: {name}",
        "footer": "ساخته‌شده در دونگینو · {day}",
        "group": "گروه",
        "made": "تاریخ صدور",
        "balance": "تراز در گروه (مثبت یعنی گروه به تو بدهکار است)",
        "deposit": "سپرده در صندوق",
        "cash": "موجودی صندوق",
        "free_cash": "بخش آزاد صندوق",
        "deposits": "سپردهٔ هر نفر",
        "total_in": "جمع سپرده‌های تأییدشده",
        "total_refund": "جمع بازپرداخت‌ها",
        "total_payout": "جمع پرداخت‌ها از صندوق",
        "entries": "ثبت‌های حساب",
        "transfers": "پرداخت‌ها و سپرده‌ها",
        "debts": "بدهی‌ها و طلب‌های شخصی",
        "fund_moves": "حرکت‌های صندوق",
        "nothing": "موردی نیست",
        "date": "تاریخ",
        "kind": "نوع",
        "event": "دورهمی",
        "amount": "مبلغ (تومان)",
        "from": "از",
        "to": "به",
        "status": "وضعیت",
        "note": "یادداشت",
        "person": "نفر",
        "debtor": "بدهکار",
        "creditor": "طلبکار",
        "fund": "صندوق",
        "deleted": "عضو سابق",
        "you": "تو",
        "(deposit)": "(سپرده)",
        "event_": "هزینهٔ دورهمی",
        "event_reversal": "برگشت دورهمی",
        "cover": "کسر بدهی از سپرده",
        "cover_reversal": "برگشت کسر از سپرده",
        "deposit_": "سپرده",
        "refund": "بازپرداخت سپرده",
        "payout": "پرداخت از صندوق",
        "payment": "پرداخت",
        "debt": "بدهی شخصی",
        "pending": "منتظر تأیید",
        "confirmed": "تأیید شد",
        "rejected": "رد شد",
        "cancelled": "لغو شد",
    },
    "en": {
        "me_title": "Statement of {name}",
        "fund_title": "Fund statement",
        "fund_person": "Fund: {name}",
        "footer": "Made in Dongino · {day}",
        "group": "Group",
        "made": "Issued",
        "balance": "Balance in the group (positive: the group owes you)",
        "deposit": "Deposit in the fund",
        "cash": "Fund cash",
        "free_cash": "Free part of the fund",
        "deposits": "Deposit of each person",
        "total_in": "Confirmed deposits",
        "total_refund": "Refunds",
        "total_payout": "Payouts from the fund",
        "entries": "Ledger entries",
        "transfers": "Payments and deposits",
        "debts": "Personal debts and credits",
        "fund_moves": "Fund movements",
        "nothing": "Nothing",
        "date": "Date",
        "kind": "Type",
        "event": "Event",
        "amount": "Amount (toman)",
        "from": "From",
        "to": "To",
        "status": "Status",
        "note": "Note",
        "person": "Person",
        "debtor": "Debtor",
        "creditor": "Creditor",
        "fund": "The fund",
        "deleted": "Former member",
        "you": "you",
        "(deposit)": "(deposit)",
        "event_": "Event expenses",
        "event_reversal": "Event reopened",
        "cover": "Debt paid from deposit",
        "cover_reversal": "Cover reversed",
        "deposit_": "Deposit",
        "refund": "Deposit refunded",
        "payout": "Paid from the fund",
        "payment": "Payment",
        "debt": "Personal debt",
        "pending": "Waiting",
        "confirmed": "Confirmed",
        "rejected": "Rejected",
        "cancelled": "Cancelled",
    },
}


async def _draw(title: str, footer: str, pages: list[Page], lang: Lang) -> bytes:
    """Drawing is CPU work: off the event loop. The row cap is also checked inside."""
    try:
        return await run_in_threadpool(render_pdf, title, footer, pages, lang)
    except ValueError:
        raise ApiError(409, "limit_reached") from None


class _Budget:
    """One row cap for the whole statement, so that too much is refused before any drawing."""

    def __init__(self) -> None:
        self.left = MAX_ROWS

    def take(self, rows: int) -> None:
        self.left -= rows
        if self.left < 0:
            raise ApiError(409, "limit_reached")


async def _all(
    fetch: Callable[[int, str | None], Awaitable[tuple[list[dict[str, Any]], str | None]]],
    budget: _Budget,
) -> list[dict[str, Any]]:
    """Every row of a paged service, within the cap of one statement."""
    rows: list[dict[str, Any]] = []
    cursor: str | None = None
    while True:
        page, cursor = await fetch(PAGE, cursor)
        budget.take(len(page))
        rows.extend(page)
        if cursor is None:
            return rows


class StatementService:
    def __init__(
        self, auth: AuthService, ledger: LedgerService, fund: FundService, debts: DebtService
    ) -> None:
        self.auth, self.ledger, self.fund, self.debts = auth, ledger, fund, debts

    async def _people(self, member: Membership) -> tuple[str, uuid.UUID, dict[uuid.UUID, str]]:
        """The group's name, the caller's person id and the names of the active members."""
        async with tenant_session(member.user_id, member.group_id, sessionmaker=self.auth.sm) as s:
            roster = await read_roster(s, member.group_id, member.user_id)
            group = (await s.execute(_GROUP_NAME, {"g": member.group_id})).scalar_one_or_none()
            profiles = {r.person_id: r.display_name for r in await s.execute(_MEMBER_NAMES)}
        if group is None:
            raise not_found()
        names = {p.id: profiles.get(p.id) or "" for p in roster.members()}
        return group, roster.me.id, names

    @staticmethod
    def _who(person: uuid.UUID | None, me: uuid.UUID | None, names: dict, t: dict) -> str:
        if person is None:
            return t["fund"]
        if person == me:
            return f"{names.get(person) or t['you']} ({t['you']})"
        return names.get(person) or t["deleted"]

    # ------------------------------------------------------------------ a member's own
    async def mine(self, member: Membership, lang: Lang) -> bytes:
        t = _TEXT[lang]
        await self.auth.limiter.hit("statement:usr", str(member.user_id), *STATEMENT_PER_USER)
        group, me, names = await self._people(member)
        balance = await self.ledger.my_balance(member)
        budget = _Budget()
        entries = await _all(lambda n, c: self.ledger.my_entries(member, n, c), budget)
        # The custodian reads every fund transfer of the group (row-level security), a former
        # custodian those recorded under their name: only the caller's own rows belong here.
        # The fund movements as custodian are in the fund statement.
        transfers = [
            r
            for r in await _all(lambda n, c: self.fund.transfers(member, None, n, c), budget)
            if me in (r["from_person_id"], r["to_person_id"])
        ]
        debts = await _all(lambda n, c: self.debts.debts(member, None, n, c), budget)
        now = datetime.now(UTC)

        def who(person: uuid.UUID | None) -> str:
            return self._who(person, me, names, t)

        kind_label = {
            "event": t["event_"],
            "event_reversal": t["event_reversal"],
            "cover": t["cover"],
            "cover_reversal": t["cover_reversal"],
            "deposit": t["deposit_"],
            "refund": t["refund"],
            "payout": t["payout"],
            "payment": t["payment"],
            "debt": t["debt"],
        }

        def entry_kind(row: dict[str, Any]) -> str:
            label = kind_label.get(row["kind"], row["kind"])
            return f"{label} {t['(deposit)']}" if row["account"] == "deposit" else label

        entry_columns = [
            Column(t["date"], 1.0),
            Column(t["kind"], 1.6),
            Column(t["event"], 1.5),
            Column(t["from"], 1.5),
            Column(t["to"], 1.5),
            Column(t["amount"], 1.2, "end"),
        ]
        transfer_columns = [
            Column(t["date"], 1.0),
            Column(t["kind"], 1.2),
            Column(t["from"], 1.3),
            Column(t["to"], 1.3),
            Column(t["amount"], 1.2, "end"),
            Column(t["status"], 1.0),
            Column(t["note"], 1.5),
        ]
        debt_columns = [
            Column(t["date"], 1.0),
            Column(t["debtor"], 1.4),
            Column(t["creditor"], 1.4),
            Column(t["amount"], 1.2, "end"),
            Column(t["status"], 1.0),
            Column(t["note"], 1.8),
        ]

        def entry_parties(row: dict[str, Any]) -> list[str]:
            parties = row["parties"]
            if parties is None:
                return ["", ""]
            sides = [who(parties["from_person_id"]), who(parties["to_person_id"])]
            if row["kind"] == "debt":  # nothing moved from one to the other: say who is who
                return [f"{t['debtor']}: {sides[0]}", f"{t['creditor']}: {sides[1]}"]
            return sides

        page = Page(
            t["me_title"].format(name=names.get(me) or ""),
            [
                (t["group"], group),
                (t["made"], day_text(now, lang)),
                (t["balance"], money(balance["balance"], lang)),
                (t["deposit"], money(balance["deposit"], lang)),
            ],
            [
                Section(
                    t["entries"],
                    entry_columns,
                    [
                        [
                            day_text(r["created_at"], lang),
                            entry_kind(r),
                            (r["event"] or {}).get("name") or "",
                            *entry_parties(r),
                            money(int(r["amount"]), lang),
                        ]
                        for r in entries
                    ],
                    t["nothing"],
                ),
                Section(
                    t["transfers"],
                    transfer_columns,
                    [
                        [
                            day_text(r["created_at"], lang),
                            kind_label[r["kind"]],
                            who(r["from_person_id"]),
                            who(r["to_person_id"]),
                            money(r["amount"], lang),
                            t.get(r["status"], r["status"]),
                            r["note"] or "",
                        ]
                        for r in transfers
                    ],
                    t["nothing"],
                ),
                Section(
                    t["debts"],
                    debt_columns,
                    [
                        [
                            day_text(r["created_at"], lang),
                            who(r["debtor_person_id"]),
                            who(r["creditor_person_id"]),
                            money(r["amount"], lang),
                            t.get(r["status"], r["status"]),
                            r["note"] or "",
                        ]
                        for r in debts
                    ],
                    t["nothing"],
                ),
            ],
        )
        footer = t["footer"].format(day=day_text(now, lang))
        return await _draw(page.heading, footer, [page], lang)

    # ------------------------------------------------------------------ the custodian's
    async def custodian(self, member: Membership, lang: Lang) -> bytes:
        t = _TEXT[lang]
        group, _, names = await self._people(member)
        fund = await self.fund.fund(member)
        overview = fund["overview"]
        if overview is None:
            raise ApiError(403, "not_custodian")
        await self.auth.limiter.hit("statement:usr", str(member.user_id), *STATEMENT_PER_USER)
        budget = _Budget()
        transfers = await _all(lambda n, c: self.fund.transfers(member, None, n, c), budget)
        now = datetime.now(UTC)
        # From jsonb, so the ids are text; the rows of the transfers carry UUIDs.
        deposits = {uuid.UUID(str(d["person_id"])): d["deposit"] for d in overview["deposits"]}

        def moved(row: dict[str, Any]) -> uuid.UUID | None:
            return row["from_person_id"] if row["kind"] == "deposit" else row["to_person_id"]

        fund_rows = [r for r in transfers if r["kind"] in ("deposit", "refund", "payout")]
        people: list[uuid.UUID] = list(names)
        for extra in [*deposits, *(moved(r) for r in fund_rows)]:
            if extra is not None and extra not in people:
                people.append(extra)

        kind_label = {
            "deposit": t["deposit_"],
            "refund": t["refund"],
            "payout": t["payout"],
        }
        columns = [
            Column(t["date"], 1.0),
            Column(t["kind"], 1.6),
            Column(t["amount"], 1.3, "end"),
            Column(t["status"], 1.1),
            Column(t["note"], 2.2),
        ]

        unknown: dict[uuid.UUID, int] = {}

        def label(person: uuid.UUID) -> str:
            if person in names:
                return names[person] or ""
            # Somebody who left: no name, so a number tells their sheets apart.
            number = unknown.setdefault(person, len(unknown) + 1)
            return f"{t['deleted']} {digits(str(number), lang)}"

        summary = Page(
            t["fund_title"],
            [
                (t["group"], group),
                (t["made"], day_text(now, lang)),
                (t["cash"], money(overview["cash"], lang)),
                (t["free_cash"], money(overview["free_cash"], lang)),
            ],
            [
                Section(
                    t["deposits"],
                    [Column(t["person"], 3.0), Column(t["deposit"], 1.6, "end")],
                    [[label(p), money(int(deposits.get(p, 0)), lang)] for p in people],
                    t["nothing"],
                )
            ],
        )
        pages = [summary]
        for person in people:
            mine = [r for r in fund_rows if moved(r) == person]
            confirmed = [r for r in mine if r["status"] == "confirmed"]

            def total(kind: str, rows: list[dict[str, Any]] = confirmed) -> int:
                return sum(r["amount"] for r in rows if r["kind"] == kind)

            pages.append(
                Page(
                    t["fund_person"].format(name=label(person)),
                    [
                        (t["deposit"], money(int(deposits.get(person, 0)), lang)),
                        (t["total_in"], money(total("deposit"), lang)),
                        (t["total_refund"], money(total("refund"), lang)),
                        (t["total_payout"], money(total("payout"), lang)),
                    ],
                    [
                        Section(
                            t["fund_moves"],
                            columns,
                            [
                                [
                                    day_text(r["created_at"], lang),
                                    kind_label[r["kind"]],
                                    money(r["amount"], lang),
                                    t.get(r["status"], r["status"]),
                                    r["note"] or "",
                                ]
                                for r in mine
                            ],
                            t["nothing"],
                        )
                    ],
                )
            )
        footer = t["footer"].format(day=day_text(now, lang))
        return await _draw(t["fund_title"], footer, pages, lang)
