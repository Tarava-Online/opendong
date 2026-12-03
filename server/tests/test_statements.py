"""Statement PDFs (ADR-0007, "Statements"): the renderer, and who may download what.

The renderer tests need no database. The API tests check the privacy limits: the custodian's
statement carries no balance, debt or payment between members, and only the custodian gets it.
"""

from datetime import date

import pytest

from app.ledger import statements
from app.ledger.statement import (
    MAX_ROWS,
    Column,
    Page,
    Section,
    day_text,
    money,
    render_pdf,
    to_jalali,
)
from tests.events_helpers import FixedClock, World, make_world
from tests.fund_helpers import set_custodian
from tests.groups_helpers import UNKNOWN, Users, error
from tests.ledger_helpers import new_id

COLUMNS = [Column("تاریخ", 1.0), Column("مبلغ", 1.0, "end"), Column("note", 2.0)]


def test_jalali_dates() -> None:
    assert to_jalali(date(2026, 12, 2)) == (1405, 9, 11)
    assert to_jalali(date(2026, 3, 21)) == (1405, 1, 1)
    assert to_jalali(date(2025, 3, 20)) == (1403, 12, 30)  # the last day of a leap year
    assert day_text(date(2026, 12, 2), "fa") == "۱۴۰۵/۰۹/۱۱"
    assert day_text(date(2026, 12, 2), "en") == "2026-12-02"


def test_money_text() -> None:
    assert money(1211131, "fa") == "۱,۲۱۱,۱۳۱"
    assert money(-5, "en") == "-5"


def _pages(count: int, rows: int) -> list[Page]:
    section = Section("پرداخت‌ها", COLUMNS, [["۱۴۰۵/۰۹/۱۱", "۱۲۰,۰۰۰", "Mahdi ← بهرنگ"]] * rows, "-")
    return [Page(f"صورتحساب {n}", [("تراز", "۱۰")], [section]) for n in range(count)]


@pytest.mark.parametrize("lang", ["fa", "en"])
def test_a_document_has_a_sheet_per_person_and_more_for_long_tables(lang: str) -> None:
    pdf = render_pdf("title", "footer", _pages(2, 120), lang)  # type: ignore[arg-type]
    assert pdf.startswith(b"%PDF")
    # 120 rows do not fit one sheet: two people take at least four.
    assert pdf.count(b"/Type /Page\n") >= 4 or pdf.count(b"/Type /Page") >= 4


def test_an_empty_statement_still_has_a_sheet() -> None:
    assert render_pdf("title", "footer", []).startswith(b"%PDF")


def test_too_many_rows_are_refused() -> None:
    with pytest.raises(ValueError, match="too many rows"):
        render_pdf("t", "f", _pages(1, MAX_ROWS + 1))


# ---------------------------------------------------------------- the API
@pytest.fixture
async def world(make_api) -> World:
    return await make_world(Users(await make_api(clock=FixedClock())))


def mine(world: World) -> str:
    return f"/v1/groups/{world.group['id']}/ledger/me/statement"


def fund(world: World) -> str:
    return f"/v1/groups/{world.group['id']}/fund/statement"


async def test_a_member_gets_their_statement(world: World) -> None:
    for lang in ("fa", "en"):
        r = await world.bob.get(f"{mine(world)}?lang={lang}")
        assert r.status_code == 200, r.text
        assert r.headers["content-type"] == "application/pdf"
        assert r.headers["cache-control"] == "no-store"
        assert r.content.startswith(b"%PDF")
    assert (await world.bob.get(f"{mine(world)}?lang=de")).status_code == 422


async def test_the_statements_refuse_outsiders_and_anonymous_callers(world: World) -> None:
    await set_custodian(world, "carol")
    for path in (mine(world), fund(world)):
        for user, group in ((world.eve, world.group["id"]), (world.alice, UNKNOWN)):
            target = path.replace(world.group["id"], group)
            r = await user.get(target)
            assert (r.status_code, r.content) == (404, b'{"error":"not_found"}')
        anonymous = await world.alice.api.client.get(path)
        assert error(anonymous) == (401, "unauthenticated")
    # Eve is the admin of her own group, with no fund: her own group answers 403, not group A's.
    other = fund(world).replace(world.group["id"], world.other["id"])
    assert error(await world.eve.get(other)) == (403, "not_custodian")


async def test_only_the_custodian_gets_the_fund_statement(world: World) -> None:
    assert error(await world.carol.get(fund(world))) == (403, "not_custodian")  # nobody holds it
    await set_custodian(world, "carol")
    for user in (world.alice, world.bob, world.dan):  # an admin gets nothing extra
        assert error(await user.get(fund(world))) == (403, "not_custodian")
    r = await world.carol.get(fund(world))
    assert r.status_code == 200, r.text
    assert r.headers["content-type"] == "application/pdf"
    assert r.content.startswith(b"%PDF")


async def test_the_fund_statement_leaves_out_balances_debts_and_payments(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    await set_custodian(world, "carol")
    group = f"/v1/groups/{world.group['id']}"
    # A deposit of Bob (the custodian sees it) and a personal debt Alice -> Bob (she does not).
    r = await world.carol.post(
        f"{group}/transfers",
        {"id": new_id(), "kind": "deposit", "from_person_id": world.pid["bob"], "amount": 5000},
    )
    assert r.status_code == 201, r.text
    r = await world.bob.post(
        f"{group}/debts",
        {
            "id": new_id(),
            "debtor_person_id": world.pid["bob"],
            "creditor_person_id": world.pid["alice"],
            "amount": 777_001,
            "note": "secret-debt-note",
        },
    )
    assert r.status_code == 201, r.text
    seen: list[Page] = []
    real = statements.render_pdf

    def spy(title, footer, pages, lang="fa"):  # noqa: ANN001, ANN202
        seen.extend(pages)
        return real(title, footer, pages, lang)

    monkeypatch.setattr(statements, "render_pdf", spy)
    r = await world.carol.get(f"{fund(world)}?lang=en")
    assert r.status_code == 200, r.text
    text = " ".join(
        cell
        for page in seen
        for part in [page.heading, *(v for _, v in page.lines)]
        for cell in [part]
    ) + " ".join(
        cell for page in seen for section in page.sections for row in section.rows for cell in row
    )
    assert "5,000" in text
    assert "777,001" not in text
    assert "secret-debt-note" not in text
    # One summary sheet and one sheet per active member (Alice, Bob, Carol, Dan and the child's
    # guardian are members; the child has no account).
    assert len(seen) >= 1 + 4


async def test_a_custodians_own_statement_has_only_their_own_rows(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    await set_custodian(world, "carol")
    group = f"/v1/groups/{world.group['id']}"
    # Carol records Bob's deposit: she can read it as custodian, but it is not hers.
    r = await world.carol.post(
        f"{group}/transfers",
        {"id": new_id(), "kind": "deposit", "from_person_id": world.pid["bob"], "amount": 5000},
    )
    assert r.status_code == 201, r.text
    seen: list[Page] = []
    real = statements.render_pdf

    def spy(title, footer, pages, lang="fa"):  # noqa: ANN001, ANN202
        seen.extend(pages)
        return real(title, footer, pages, lang)

    monkeypatch.setattr(statements, "render_pdf", spy)
    for user, expected in ((world.carol, False), (world.bob, True)):
        seen.clear()
        r = await user.get(f"{mine(world)}?lang=en")
        assert r.status_code == 200, r.text
        cells = [c for page in seen for s in page.sections for row in s.rows for c in row]
        assert ("5,000" in cells) is expected


async def test_the_statements_print_the_names_of_the_people(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A member's name is on their account, not on their group row."""
    await set_custodian(world, "carol")
    group = f"/v1/groups/{world.group['id']}"

    async def record(user, path: str, **body: object) -> None:  # noqa: ANN001
        r = await user.post(f"{group}/{path}", {"id": new_id(), **body})
        assert r.status_code == 201, r.text

    bob, alice = world.pid["bob"], world.pid["alice"]
    await record(world.carol, "transfers", kind="deposit", from_person_id=bob, amount=5000)
    # Recorded by the receiver: confirmed at once, so it is in the journal.
    await record(
        world.alice,
        "transfers",
        kind="payment",
        from_person_id=bob,
        to_person_id=alice,
        amount=70,
    )
    await record(world.bob, "debts", debtor_person_id=bob, creditor_person_id=alice, amount=30)
    seen: list[Page] = []
    real = statements.render_pdf

    def spy(title, footer, pages, lang="fa"):  # noqa: ANN001, ANN202
        seen.extend(pages)
        return real(title, footer, pages, lang)

    monkeypatch.setattr(statements, "render_pdf", spy)
    r = await world.bob.get(f"{mine(world)}?lang=en")
    assert r.status_code == 200, r.text
    (page,) = seen
    assert page.heading == "Statement of Bob"
    entries, transfers, debts = (section.rows for section in page.sections)
    # (type, from, to) of the journal lines that have a counterpart.
    sides = {(row[1], row[3], row[4]) for row in entries}
    assert ("Payment", "Bob (you)", "Alice") in sides
    assert ("Deposit (deposit)", "Bob (you)", "The fund") in sides
    assert {(row[1], row[2], row[3]) for row in transfers} == {
        ("Payment", "Bob (you)", "Alice"),
        ("Deposit", "Bob (you)", "The fund"),
    }
    assert [(row[1], row[2]) for row in debts] == [("Bob (you)", "Alice")]

    seen.clear()
    r = await world.carol.get(f"{fund(world)}?lang=en")
    assert r.status_code == 200, r.text
    summary, *sheets = seen
    people = {"Alice", "Bob", "Carol", "Dan"}
    assert {row[0] for row in summary.sections[0].rows} == people
    # Each deposit stands beside the name of its owner.
    held = dict(summary.sections[0].rows)
    assert held["Bob"] == statements.money(5000, "en")
    assert held["Alice"] == statements.money(0, "en")
    assert {sheet.heading for sheet in sheets} == {f"Fund: {name}" for name in people}


async def test_the_statements_are_rate_limited(world: World) -> None:
    for _ in range(5):
        assert (await world.bob.get(mine(world))).status_code == 200
    assert error(await world.bob.get(mine(world))) == (429, "rate_limited")
