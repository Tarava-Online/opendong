"""The operator command ``python -m app.billing.cli`` (ADR-0011, "Grants", DONG-105).

It runs as ``opendong_owner`` against the test database. What a grant gives is read back through
``entitlement_active`` as the application role."""

import asyncio
import io
import logging
import os
import sys
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import text

from app.billing import cli
from app.db import make_engine, user_session
from tests.billing_helpers import API_TOKEN, FakeBazaar, later
from tests.conftest import DbEnv, admin_query, wipe
from tests.groups_helpers import User, Users
from tests.test_billing_db import due_table, seed

SERVER_DIR = Path(__file__).resolve().parent.parent


@pytest.fixture(autouse=True)
async def clean_billing(db_env: DbEnv):
    yield
    await wipe(
        db_env.admin_url,
        "TRUNCATE event_chat_unlocks, billing_intents, billing_purchase_tokens, "
        "billing_purchases, entitlement_grants CASCADE",
    )


@pytest.fixture(autouse=True)
def operator(monkeypatch: pytest.MonkeyPatch) -> str:
    monkeypatch.setattr(cli.getpass, "getuser", lambda: "tester")
    return "cli:tester"


@pytest.fixture
async def users(make_api) -> Users:
    return Users(await make_api())


async def run(db_env: DbEnv, *argv: str, url: str | None = None) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    code = await cli.execute(list(argv), url or db_env.owner_url, out=out, err=err)
    return code, out.getvalue(), err.getvalue()


def local_form(user: User) -> str:
    """+989120000001 as people type it: 09120000001."""
    return "0" + user.phone.removeprefix("+98")


async def active(db_env: DbEnv, sessionmaker, user: User, kind: str = "chat") -> bool:
    async with user_session(uuid.UUID(user.id), sessionmaker=sessionmaker) as session:
        query = text("SELECT entitlement_active(:u, :k)")
        return bool((await session.execute(query, {"u": uuid.UUID(user.id), "k": kind})).scalar())


async def grants(db_env: DbEnv) -> list[tuple]:
    return await admin_query(
        db_env.admin_url,
        "SELECT id, kind, user_id, group_id, reason, granted_by, valid_until, revoked_at "
        "FROM entitlement_grants ORDER BY created_at, id",
    )


# ---------------------------------------------------------------- grant
async def test_grant_to_an_account_by_phone(
    users: Users, db_env: DbEnv, app_sessionmaker, operator: str
) -> None:
    alice, bob = await users.new(), await users.new()
    code, out, err = await run(
        db_env, "grant", "--kind", "chat", "--phone", local_form(alice), "--reason", "team member"
    )
    assert (code, err) == (0, "")
    ((grant_id, kind, user_id, group_id, reason, by, until, revoked),) = await grants(db_env)
    assert (kind, str(user_id), group_id, reason, by) == (
        "chat",
        alice.id,
        None,
        "team member",
        operator,
    )
    assert (until, revoked) == (None, None)
    assert str(grant_id) in out
    assert await active(db_env, app_sessionmaker, alice, "chat") is True
    assert await active(db_env, app_sessionmaker, alice, "media") is False
    assert await active(db_env, app_sessionmaker, bob, "chat") is False


@pytest.mark.parametrize("phone", ["+989120000001", "09120000001", "۰۹۱۲۰۰۰۰۰۰۱", "0912 000 0001"])
async def test_the_phone_is_normalised_like_signup(users: Users, db_env: DbEnv, phone: str) -> None:
    await users.new()
    code, _, err = await run(
        db_env, "grant", "--kind", "media", "--phone", phone, "--reason", "gift"
    )
    assert (code, err) == (0, "")
    assert len(await grants(db_env)) == 1


async def test_a_grant_can_end_on_a_date(users: Users, db_env: DbEnv) -> None:
    alice = await users.new()
    day = (datetime.now(UTC) + timedelta(days=10)).date()
    code, out, _ = await run(
        db_env, "grant", "--kind", "media", "--phone", local_form(alice), "--reason", "gift",
        "--until", day.isoformat(),
    )  # fmt: skip
    assert code == 0
    ((*_, until, _),) = await grants(db_env)
    # Valid through the whole of that day (UTC).
    assert until == datetime(day.year, day.month, day.day, tzinfo=UTC) + timedelta(days=1)
    assert until.isoformat() in out


@pytest.mark.parametrize(
    ("argv", "message"),
    [
        (["--phone", "+989129999999"], "no account has this phone number"),
        (["--phone", "not a number"], "not a valid phone number"),
        (["--group-id", "00000000-0000-4000-8000-000000000000"], "no such group"),
        (["--group-id", "nonsense"], "not a valid id"),
        (["--phone", "+989120000001", "--until", "2020-01-01"], "in the past"),
        (["--phone", "+989120000001", "--until", "next week"], "YYYY-MM-DD"),
    ],
)
async def test_a_grant_that_cannot_be_made_exits_2_with_a_message(
    users: Users, db_env: DbEnv, argv: list[str], message: str
) -> None:
    await users.new()
    code, out, err = await run(db_env, "grant", "--kind", "chat", "--reason", "x", *argv)
    assert code == 2
    assert message in err
    assert out == ""
    assert await grants(db_env) == []


async def test_a_deleted_account_is_unknown(users: Users, db_env: DbEnv) -> None:
    alice = await users.new()
    assert (await alice.delete_account()).status_code == 204
    code, _, err = await run(
        db_env, "grant", "--kind", "chat", "--phone", alice.phone, "--reason", "x"
    )
    assert (code, "no account" in err) == (2, True)


@pytest.mark.parametrize(
    "argv",
    [
        ["grant", "--kind", "chat", "--reason", "x"],  # no target
        ["grant", "--kind", "chat", "--phone", "+989120000001", "--group-id", "x", "--reason", "x"],
        ["grant", "--kind", "gold", "--phone", "+989120000001", "--reason", "x"],
        ["grant", "--kind", "chat", "--phone", "+989120000001"],  # no reason
        ["bogus"],
        [],
    ],
)
async def test_a_wrong_command_line_exits_2(users: Users, db_env: DbEnv, argv: list[str]) -> None:
    await users.new()
    code, _, _ = await run(db_env, *argv)
    assert code == 2
    assert await grants(db_env) == []


async def test_an_empty_or_blank_reason_is_refused(users: Users, db_env: DbEnv) -> None:
    alice = await users.new()
    for reason in ("", "   ", "x" * 501):
        code, _, err = await run(
            db_env, "grant", "--kind", "chat", "--phone", local_form(alice), "--reason", reason
        )
        assert (code, "--reason" in err) == (2, True)
    assert await grants(db_env) == []


# ---------------------------------------------------------------- a group grant
async def test_a_group_grant_covers_members_now_and_later(
    users: Users, db_env: DbEnv, app_sessionmaker
) -> None:
    alice, bob, carol = await users.new(), await users.new(), await users.new()
    group = await alice.create_group("Friends")
    await bob.join(alice, group)
    code, out, err = await run(
        db_env, "grant", "--kind", "chat", "--group-id", group["id"], "--reason", "pilot group"
    )
    assert (code, err) == (0, "")
    assert f"group {group['id']}" in out
    ((_, _, user_id, group_id, *_),) = await grants(db_env)
    assert (user_id, str(group_id)) == (None, group["id"])
    assert await active(db_env, app_sessionmaker, alice) is True
    assert await active(db_env, app_sessionmaker, bob) is True
    # Not a member yet: nothing. A member who joins later is covered at once.
    assert await active(db_env, app_sessionmaker, carol) is False
    await carol.join(alice, group)
    assert await active(db_env, app_sessionmaker, carol) is True
    assert await active(db_env, app_sessionmaker, carol, "media") is False
    # A member who leaves is not covered any more.
    assert (await carol.leave(group)).status_code in (200, 204)
    assert await active(db_env, app_sessionmaker, carol) is False


# ---------------------------------------------------------------- revoke and list
async def test_revoke_ends_the_grant_and_a_second_revoke_says_so(
    users: Users, db_env: DbEnv, app_sessionmaker
) -> None:
    alice = await users.new()
    await run(db_env, "grant", "--kind", "chat", "--phone", local_form(alice), "--reason", "x")
    ((grant_id, *_),) = await grants(db_env)
    assert await active(db_env, app_sessionmaker, alice) is True
    code, out, err = await run(db_env, "revoke", str(grant_id))
    assert (code, err) == (0, "")
    assert str(grant_id) in out
    assert await active(db_env, app_sessionmaker, alice) is False
    ((*_, revoked),) = await grants(db_env)
    assert revoked is not None
    code, _, err = await run(db_env, "revoke", str(grant_id))
    assert (code, "already revoked" in err) == (2, True)
    assert (await grants(db_env))[0][-1] == revoked  # the time is not moved


@pytest.mark.parametrize("grant_id", [str(uuid.uuid4()), "nonsense"])
async def test_revoking_what_does_not_exist_exits_2(db_env: DbEnv, grant_id: str) -> None:
    code, _, err = await run(db_env, "revoke", grant_id)
    assert code == 2
    assert err.startswith("error: ")


async def test_list_shows_what_is_in_force_and_all_shows_the_rest(
    users: Users, db_env: DbEnv, operator: str
) -> None:
    alice, bob = await users.new(), await users.new()
    await run(
        db_env, "grant", "--kind", "chat", "--phone", local_form(alice),
        "--reason", "line one\nline two\ttabbed",
    )  # fmt: skip
    await run(db_env, "grant", "--kind", "media", "--phone", local_form(bob), "--reason", "gone")
    gone = next(g[0] for g in await grants(db_env) if g[1] == "media")
    await run(db_env, "revoke", str(gone))
    await admin_query(
        db_env.admin_url,
        "INSERT INTO entitlement_grants (kind, user_id, reason, granted_by, valid_until) "
        "VALUES ('chat', :u, 'old', 'cli:x', now() - interval '1 day')",
        u=uuid.UUID(bob.id),
    )
    code, out, _ = await run(db_env, "list")
    assert code == 0
    lines = out.splitlines()
    assert lines[0].split("\t")[:3] == ["id", "kind", "target"]
    assert len(lines) == 2  # the header and the one grant in force
    cells = lines[1].split("\t")
    assert cells[1:3] == ["chat", f"user:{alice.id}"]
    assert cells[5] == operator
    assert cells[-1] == "line one line two tabbed"
    code, out, _ = await run(db_env, "list", "--all")
    assert code == 0
    assert len(out.splitlines()) == 4
    assert "gone" in out
    assert "old" in out


# ---------------------------------------------------------------- the connection
async def test_without_a_database_url_it_exits_2(
    db_env: DbEnv, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(cli.URL_VARIABLE, raising=False)
    out, err = io.StringIO(), io.StringIO()
    code = await cli.execute(["list"], None, out=out, err=err)
    assert code == 2
    assert cli.URL_VARIABLE in err.getvalue()


async def test_a_database_failure_exits_1_and_never_prints_the_url(db_env: DbEnv) -> None:
    url = "postgresql://opendong_owner:pw-very-secret@127.0.0.1:1/opendong"
    code, out, err = await run(db_env, "list", url=url)
    assert code == 1
    assert "pw-very-secret" not in out + err
    assert "127.0.0.1" not in out + err
    assert err.startswith("error: the database failed (")


@pytest.mark.parametrize(
    "url",
    [
        "not a url with pw-very-secret",
        "postgresql+asyncpg://opendong_owner:pw-very-secret@host:notaport/opendong",
        "nosuchdialect://opendong_owner:pw-very-secret@host/opendong",
    ],
)
async def test_a_url_that_cannot_be_parsed_exits_2_with_the_class_only(
    db_env: DbEnv, url: str
) -> None:
    code, out, err = await run(db_env, "list", url=url)
    assert code == 2
    assert "pw-very-secret" not in out + err
    assert err.startswith(f"error: {cli.URL_VARIABLE} is not a usable database URL (")
    assert err.count("\n") == 1  # one line, no traceback


async def test_the_application_role_cannot_use_the_command(db_env: DbEnv) -> None:
    """The command is the owner path: the application role has no access to the grants."""
    code, out, err = await run(db_env, "list", url=db_env.app_url)
    assert code == 1
    assert db_env.app_url not in out + err
    assert "entitlement_grants" not in out


async def test_it_runs_as_a_module_with_the_variable_of_alembic(
    users: Users, db_env: DbEnv
) -> None:
    alice = await users.new()
    env = {**os.environ, cli.URL_VARIABLE: db_env.owner_url}
    env.pop("OPENDONG_DATABASE_URL", None)

    async def module(*argv: str) -> tuple[int, str, str]:
        proc = await asyncio.create_subprocess_exec(
            sys.executable, "-m", "app.billing.cli", *argv,
            cwd=SERVER_DIR, env=env,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        )  # fmt: skip
        out, err = await proc.communicate()
        return proc.returncode or 0, out.decode(), err.decode()

    code, out, err = await module(
        "grant", "--kind", "chat", "--phone", local_form(alice), "--reason", "from the shell"
    )
    assert (code, err) == (0, "")
    assert "granted chat" in out
    code, out, err = await module("list")
    assert code == 0
    assert "from the shell" in out
    assert db_env.owner_url not in out + err
    code, _, err = await module(
        "grant", "--kind", "chat", "--phone", "+989129999999", "--reason", "x"
    )
    assert (code, "no account" in err) == (2, True)
    assert len(await grants(db_env)) == 1
    by = (await grants(db_env))[0][5]
    assert by.startswith("cli:") and len(by) > len("cli:")


# ---------------------------------------------------------------- sweep (the refund check)
OWNER_TRANSACTIONS = (
    "SELECT count(*) FROM pg_stat_activity WHERE usename = 'opendong_owner' "
    "AND datname = current_database() AND xact_start IS NOT NULL AND pid <> pg_backend_pid()"
)
SECRET = "SECRET-sweep-token-9d41"


@pytest.fixture(autouse=True)
def no_pause(monkeypatch: pytest.MonkeyPatch) -> None:
    """The pause of 0.2 s between two Bazaar calls is checked once, by its own test."""
    monkeypatch.setattr(cli, "SWEEP_PAUSE_SECONDS", 0)


@pytest.fixture
def bazaar() -> FakeBazaar:
    return FakeBazaar()


async def sweep(
    db_env: DbEnv, bazaar: FakeBazaar, *argv: str, url: str | None = None
) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    code = await cli.execute(
        ["sweep", *argv], url or db_env.owner_url, out=out, err=err, bazaar=bazaar.client()
    )
    return code, out.getvalue(), err.getvalue()


async def stored(db_env: DbEnv, token: str) -> tuple:
    """(state, valid_until, checked_at) of the row with this token."""
    (found,) = await admin_query(
        db_env.admin_url,
        "SELECT state, valid_until, checked_at FROM billing_purchases WHERE purchase_token = :t",
        t=token,
    )
    return found


def checked_now(checked: datetime) -> bool:
    return datetime.now(UTC) - checked < timedelta(minutes=1)


async def test_a_refunded_one_time_purchase_becomes_refunded(
    users: Users, db_env: DbEnv, app_sessionmaker, bazaar: FakeBazaar
) -> None:
    alice = await users.new()
    await seed(db_env, alice, "t1", checked=later(hours=-25))
    assert await active(db_env, app_sessionmaker, alice) is True
    bazaar.chat("t1", None, state=1)
    code, out, err = await sweep(db_env, bazaar)
    assert (code, err) == (0, "")
    assert out == "sweep: due=1 checked=1 refunded=1 failed=0\n"
    state, until, checked = await stored(db_env, "t1")
    assert (state, until) == ("refunded", None)
    assert checked_now(checked)
    assert await active(db_env, app_sessionmaker, alice) is False
    # Final: not asked about again, whatever Bazaar says later.
    bazaar.chat("t1", None, state=0)
    bazaar.calls.clear()
    code, out, _ = await sweep(db_env, bazaar)
    assert (code, out) == (0, "sweep: due=0 checked=0 refunded=0 failed=0\n")
    assert bazaar.calls == []
    assert (await stored(db_env, "t1"))[0] == "refunded"


async def test_a_normal_one_time_purchase_only_moves_its_check_time(
    users: Users, db_env: DbEnv, bazaar: FakeBazaar
) -> None:
    alice = await users.new()
    await seed(db_env, alice, "t1", checked=later(hours=-25))
    bazaar.chat("t1", None)
    code, out, _ = await sweep(db_env, bazaar)
    assert (code, out) == (0, "sweep: due=1 checked=1 refunded=0 failed=0\n")
    state, _, checked = await stored(db_env, "t1")
    assert state == "active"
    assert checked_now(checked)
    assert (await sweep(db_env, bazaar))[1] == "sweep: due=0 checked=0 refunded=0 failed=0\n"


async def test_a_subscription_end_is_what_bazaar_says_asked_with_the_first_token(
    users: Users, db_env: DbEnv, bazaar: FakeBazaar
) -> None:
    alice = await users.new()
    await seed(  # a renewal row, last checked 8 days ago, ends in 3 days
        db_env, alice, "renewal", kind="media", until=later(days=3), linked="first",
        checked=later(days=-8),
    )  # fmt: skip
    await seed(db_env, alice, "longer", kind="media", until=later(days=2), checked=later(days=-8))
    await seed(db_env, alice, "over", kind="media", until=later(hours=-1), checked=later(hours=-2))
    await seed(  # expired and renewed
        db_env, alice, "again", kind="media", state="expired", until=later(hours=-1),
        checked=later(hours=-2),
    )  # fmt: skip
    bazaar.sub("media_30d", "first", later(days=1))  # shortened
    bazaar.sub("media_30d", "longer", later(days=40))  # extended
    bazaar.sub("media_30d", "over", later(hours=-1))  # ended: nothing changes
    bazaar.sub("media_30d", "again", later(days=30))  # active again
    code, out, err = await sweep(db_env, bazaar)
    assert (code, err) == (0, "")
    assert out == "sweep: due=4 checked=4 refunded=0 failed=0\n"
    # Never the renewal token: Bazaar answers for the first one only.
    assert {token for _, token in bazaar.calls} == {"first", "longer", "over", "again"}
    state, until, _ = await stored(db_env, "renewal")
    assert state == "active"
    assert abs(until - later(days=1)) < timedelta(seconds=5)  # shorter than the stored end
    state, until, _ = await stored(db_env, "longer")
    assert abs(until - later(days=40)) < timedelta(seconds=5)
    state, until, _ = await stored(db_env, "over")
    assert (state, until < datetime.now(UTC)) == ("active", True)  # never "active" again by it
    state, until, _ = await stored(db_env, "again")
    assert state == "active"
    assert abs(until - later(days=30)) < timedelta(seconds=5)


async def test_an_ended_subscription_is_not_made_active_by_the_sweep(
    users: Users, db_env: DbEnv, bazaar: FakeBazaar
) -> None:
    alice = await users.new()
    await seed(
        db_env, alice, "gone", kind="media", state="expired", until=later(hours=-3),
        checked=later(hours=-5),
    )  # fmt: skip
    bazaar.sub("media_30d", "gone", later(hours=-2))
    code, out, _ = await sweep(db_env, bazaar)
    assert (code, out) == (0, "sweep: due=1 checked=1 refunded=0 failed=0\n")
    state, until, _ = await stored(db_env, "gone")
    assert state == "expired"  # the end is not in the future
    assert abs(until - later(hours=-2)) < timedelta(seconds=5)


async def test_what_is_due_is_what_the_apps_refresh_would_ask_and_the_horizon_is_30_days(
    users: Users, db_env: DbEnv, bazaar: FakeBazaar
) -> None:
    """The same table of cases as the database tests of ``billing_purchase_due``."""
    alice, bob = await users.new(), await users.new()
    table = due_table()
    first: dict[str, str] = {}
    for number, (name, (_, args)) in enumerate(table.items()):
        args = {"kind": "media"} | args
        await seed(db_env, alice if number % 2 else bob, name, **args)
        first[name] = args.get("linked") or name
        if args["kind"] == "chat":
            bazaar.chat(name, None)
        else:
            bazaar.sub("media_30d", first[name], later(days=30))
    wanted = {first[name] for name, (is_due, _) in table.items() if is_due}
    code, out, _ = await sweep(db_env, bazaar, "--limit", "1000")
    assert code == 0
    assert out == f"sweep: due={len(wanted)} checked={len(wanted)} refunded=0 failed=0\n"
    assert {token for _, token in bazaar.calls} == wanted
    # The horizon, spelled out: a purchase of 29 days is asked daily, one of 31 days monthly.
    assert "chat-d29-25h" in wanted
    assert "chat-d31-25h" not in wanted
    assert "chat-d31-31d" in wanted
    assert "chat-d400-31d" in wanted


async def test_limit_bounds_a_run_and_the_oldest_checks_come_first(
    users: Users, db_env: DbEnv, bazaar: FakeBazaar
) -> None:
    alice = await users.new()
    for number in range(5):
        await seed(db_env, alice, f"t{number}", checked=later(days=-5 - number))
        bazaar.chat(f"t{number}", None)
    code, out, _ = await sweep(db_env, bazaar, "--limit", "2")
    assert (code, out) == (0, "sweep: due=2 checked=2 refunded=0 failed=0\n")
    assert [token for _, token in bazaar.calls] == ["t4", "t3"]
    assert not checked_now((await stored(db_env, "t2"))[2])
    # The next run takes the next two (the default limit is 200).
    bazaar.calls.clear()
    assert (await sweep(db_env, bazaar, "--limit", "2"))[1].startswith("sweep: due=2 ")
    assert [token for _, token in bazaar.calls] == ["t2", "t1"]
    bazaar.calls.clear()
    assert (await sweep(db_env, bazaar))[1] == "sweep: due=1 checked=1 refunded=0 failed=0\n"


async def test_the_default_limit_is_200_rows(
    users: Users, db_env: DbEnv, bazaar: FakeBazaar
) -> None:
    alice = await users.new()
    await admin_query(
        db_env.admin_url,
        "INSERT INTO billing_purchases (user_id, sku, kind, purchase_token, checked_at) "
        "SELECT :u, 'chat_unlock', 'chat', 'bulk-' || n, now() - interval '3 days' "
        "FROM generate_series(1, 230) n",
        u=uuid.UUID(alice.id),
    )
    for n in range(1, 231):
        bazaar.chat(f"bulk-{n}", None)
    code, out, _ = await sweep(db_env, bazaar)
    assert (code, out) == (0, "sweep: due=200 checked=200 refunded=0 failed=0\n")
    assert bazaar.attempts == 200


@pytest.mark.parametrize("limit", ["0", "-3", "1001", "many", "1.5"])
async def test_a_bad_limit_exits_2_and_asks_nobody(
    users: Users, db_env: DbEnv, bazaar: FakeBazaar, limit: str
) -> None:
    alice = await users.new()
    await seed(db_env, alice, "t1", checked=later(hours=-25))
    bazaar.chat("t1", None)
    code, out, err = await sweep(db_env, bazaar, "--limit", limit)
    assert code == 2
    assert out == ""
    assert bazaar.attempts == 0
    assert not checked_now((await stored(db_env, "t1"))[2])


async def test_a_dry_run_asks_bazaar_and_writes_nothing(
    users: Users, db_env: DbEnv, app_sessionmaker, bazaar: FakeBazaar
) -> None:
    alice = await users.new()
    await seed(db_env, alice, "t1", checked=later(hours=-25))
    await seed(db_env, alice, "m1", kind="media", until=later(days=3), checked=later(days=-8))
    bazaar.chat("t1", None, state=1)
    bazaar.sub("media_30d", "m1", later(days=1))
    before = await admin_query(
        db_env.admin_url, "SELECT * FROM billing_purchases ORDER BY purchase_token"
    )
    code, out, err = await sweep(db_env, bazaar, "--dry-run")
    assert (code, err) == (0, "")
    assert out == "sweep (dry run): due=2 checked=2 refunded=1 failed=0\n"
    assert bazaar.attempts == 2
    assert (
        await admin_query(
            db_env.admin_url, "SELECT * FROM billing_purchases ORDER BY purchase_token"
        )
        == before
    )
    assert await active(db_env, app_sessionmaker, alice) is True


async def test_the_run_stops_at_the_first_outage_and_leaves_the_rest(
    users: Users, db_env: DbEnv, bazaar: FakeBazaar
) -> None:
    alice = await users.new()
    for number in range(3):
        await seed(db_env, alice, f"t{number}", checked=later(days=-5 - number))
        bazaar.chat(f"t{number}", None, state=1)
    bazaar.down = True
    code, out, err = await sweep(db_env, bazaar)
    assert code == 1
    assert out == "sweep: due=3 checked=0 refunded=0 failed=3 stopped=unavailable\n"
    assert err == ""
    assert bazaar.attempts == 1  # one timeout, not three
    for number in range(3):
        state, _, checked = await stored(db_env, f"t{number}")
        assert state == "active"
        assert not checked_now(checked)


@pytest.mark.parametrize("status", [500, 429, 408])
async def test_bazaar_errors_that_may_pass_stop_the_run_too(
    users: Users, db_env: DbEnv, bazaar: FakeBazaar, status: int
) -> None:
    alice = await users.new()
    for number in range(2):
        await seed(db_env, alice, f"t{number}", checked=later(days=-5 - number))
    bazaar.status = status
    code, out, _ = await sweep(db_env, bazaar)
    assert (code, out) == (1, "sweep: due=2 checked=0 refunded=0 failed=2 stopped=unavailable\n")
    assert bazaar.attempts == 1


async def test_an_outage_after_some_answers_keeps_what_was_written(
    users: Users, db_env: DbEnv, bazaar: FakeBazaar
) -> None:
    alice = await users.new()
    for number in range(3):
        await seed(db_env, alice, f"t{number}", checked=later(days=-5 - number))
        bazaar.chat(f"t{number}", None, state=1)

    async def down_after_the_first() -> None:
        if bazaar.attempts > 1:
            bazaar.down = True

    bazaar.before = down_after_the_first
    code, out, _ = await sweep(db_env, bazaar)
    assert (code, out) == (1, "sweep: due=3 checked=1 refunded=1 failed=2 stopped=unavailable\n")
    assert bazaar.attempts == 2
    # The oldest was written; the one that failed and the one after it are as they were.
    assert (await stored(db_env, "t2"))[0] == "refunded"
    assert (await stored(db_env, "t1"))[0] == "active"
    assert (await stored(db_env, "t0"))[0] == "active"


@pytest.mark.parametrize("status", [401, 403])
async def test_our_own_bad_api_token_stops_the_run_and_marks_nothing(
    users: Users,
    db_env: DbEnv,
    bazaar: FakeBazaar,
    caplog: pytest.LogCaptureFixture,
    status: int,
) -> None:
    alice = await users.new()
    for number in range(3):
        await seed(db_env, alice, f"t{number}", checked=later(days=-5 - number))
    before = await admin_query(
        db_env.admin_url, "SELECT id, state, checked_at FROM billing_purchases ORDER BY id"
    )
    bazaar.status = status
    with caplog.at_level(logging.DEBUG):
        code, out, err = await sweep(db_env, bazaar)
    assert code == 1
    assert out == "sweep: due=3 checked=0 refunded=0 failed=3 stopped=refused\n"
    assert err == ""
    assert bazaar.attempts == 1
    after = await admin_query(
        db_env.admin_url, "SELECT id, state, checked_at FROM billing_purchases ORDER BY id"
    )
    assert after == before  # not even the check time moved
    assert API_TOKEN not in caplog.text


async def test_rows_bazaar_does_not_know_or_that_are_retired_only_move_their_check_time(
    users: Users, db_env: DbEnv, app_sessionmaker, bazaar: FakeBazaar
) -> None:
    alice = await users.new()
    until = later(days=3)
    await seed(db_env, alice, "chat-unknown", checked=later(days=-5))
    await seed(db_env, alice, "sub-unknown", kind="media", until=until, checked=later(days=-9))
    await seed(db_env, alice, "chat-odd", checked=later(days=-4))
    await seed(db_env, alice, "retired", kind="media", until=until, checked=later(days=-8))
    await admin_query(
        db_env.admin_url,
        "UPDATE billing_purchases SET sku = 'media_gone' WHERE purchase_token = 'retired'",
    )
    await seed(db_env, alice, "chat-ok", checked=later(days=-3))
    bazaar.chat("chat-odd", None, state=7)  # neither normal nor refunded
    bazaar.chat("chat-ok", None, state=1)
    code, out, err = await sweep(db_env, bazaar)
    assert (code, err) == (0, "")
    assert out == "sweep: due=5 checked=5 refunded=1 failed=0\n"
    assert "retired" not in {token for _, token in bazaar.calls}  # no call for a retired sku
    for token in ("chat-unknown", "sub-unknown", "chat-odd", "retired"):
        state, valid_until, checked = await stored(db_env, token)
        assert state == "active", token
        assert checked_now(checked), token
        assert valid_until is None or abs(valid_until - until) < timedelta(seconds=5), token
    assert (await stored(db_env, "chat-ok"))[0] == "refunded"
    assert await active(db_env, app_sessionmaker, alice, "media") is True  # nothing was lost


async def test_a_token_of_the_greatest_length_is_asked_about_and_touched(
    users: Users, db_env: DbEnv, bazaar: FakeBazaar
) -> None:
    alice = await users.new()
    await admin_query(
        db_env.admin_url,
        "INSERT INTO billing_purchases (user_id, sku, kind, purchase_token, checked_at) "
        "VALUES (:u, 'chat_unlock', 'chat', repeat('x', 2048), now() - interval '2 days')",
        u=uuid.UUID(alice.id),
    )
    # The table allows no longer token; this one is at the limit and Bazaar does not know it.
    code, out, _ = await sweep(db_env, bazaar)
    assert (code, out) == (0, "sweep: due=1 checked=1 refunded=0 failed=0\n")


async def test_each_account_gets_its_own_answer(
    users: Users, db_env: DbEnv, app_sessionmaker, bazaar: FakeBazaar
) -> None:
    alice, bob = await users.new(), await users.new()
    await seed(db_env, alice, "a-chat", checked=later(hours=-30))
    await seed(db_env, bob, "b-chat", checked=later(hours=-30))
    bazaar.chat("a-chat", None, state=1)
    bazaar.chat("b-chat", None, state=0)
    code, out, _ = await sweep(db_env, bazaar)
    assert (code, out) == (0, "sweep: due=2 checked=2 refunded=1 failed=0\n")
    assert await active(db_env, app_sessionmaker, alice) is False
    assert await active(db_env, app_sessionmaker, bob) is True


async def test_no_transaction_is_open_while_bazaar_is_called(
    users: Users, db_env: DbEnv, bazaar: FakeBazaar
) -> None:
    alice = await users.new()
    for number in range(3):
        await seed(db_env, alice, f"t{number}", checked=later(days=-5 - number))
        bazaar.chat(f"t{number}", None)
    seen: list[int] = []

    async def probe() -> None:
        ((n,),) = await admin_query(db_env.admin_url, OWNER_TRANSACTIONS)
        seen.append(n)

    # The probe is not blind: an open owner transaction is counted.
    engine = make_engine(db_env.owner_url, pooled=False)
    try:
        async with engine.begin() as conn:
            await conn.execute(text("SELECT 1"))
            await probe()
    finally:
        await engine.dispose()
    assert seen == [1]
    seen.clear()
    bazaar.before = probe
    code, _, _ = await sweep(db_env, bazaar)
    assert code == 0
    assert seen == [0, 0, 0]


async def test_the_pause_between_calls_is_a_fifth_of_a_second(
    users: Users, db_env: DbEnv, bazaar: FakeBazaar, monkeypatch: pytest.MonkeyPatch
) -> None:
    alice = await users.new()
    for number in range(3):
        await seed(db_env, alice, f"t{number}", checked=later(days=-5 - number))
        bazaar.chat(f"t{number}", None)
    monkeypatch.setattr(cli, "SWEEP_PAUSE_SECONDS", 0.2)
    pauses: list[float] = []
    real_sleep = asyncio.sleep

    async def sleep(seconds: float, *args: object) -> None:
        pauses.append(seconds)
        await real_sleep(0)

    monkeypatch.setattr(cli.asyncio, "sleep", sleep)
    assert (await sweep(db_env, bazaar))[0] == 0
    assert pauses.count(0.2) == 2  # between three calls, not before the first or after the last


async def test_nothing_secret_is_printed_or_logged(
    users: Users, db_env: DbEnv, bazaar: FakeBazaar, caplog: pytest.LogCaptureFixture
) -> None:
    alice = await users.new()
    await seed(db_env, alice, SECRET, checked=later(days=-5))
    await seed(db_env, alice, SECRET + "-linked", kind="media", until=later(days=2),
               linked=SECRET + "-first", checked=later(days=-8))  # fmt: skip
    await seed(db_env, alice, SECRET + "-unknown", checked=later(days=-4))
    bazaar.chat(SECRET, None, state=1)
    bazaar.sub("media_30d", SECRET + "-first", later(days=9))
    seen = ""
    with caplog.at_level(logging.DEBUG):
        for mode in ("normal", "down", "denied"):
            bazaar.down = mode == "down"
            bazaar.status = 401 if mode == "denied" else None
            await admin_query(
                db_env.admin_url,
                "UPDATE billing_purchases SET checked_at = now() - interval '10 days' "
                "WHERE state <> 'refunded'",
            )
            _, out, err = await sweep(db_env, bazaar, *(["--dry-run"] if mode == "denied" else []))
            seen += out + err
        # The same in the other commands' error path: a wrong database URL.
        _, out, err = await sweep(db_env, bazaar, url=db_env.app_url)
        seen += out + err
    assert caplog.records
    for secret in (SECRET, API_TOKEN, db_env.owner_url, db_env.app_url):
        assert secret not in seen
        assert secret not in caplog.text
    assert "SECRET" not in seen + caplog.text


async def test_the_application_role_cannot_run_the_sweep(
    users: Users, db_env: DbEnv, bazaar: FakeBazaar
) -> None:
    """The sweep functions are for the owner alone: as the application role they are denied, so
    the command answers a database failure and asks Bazaar about nothing."""
    alice = await users.new()
    await seed(db_env, alice, "t1", checked=later(hours=-25))
    bazaar.chat("t1", None, state=1)
    code, out, err = await sweep(db_env, bazaar, url=db_env.app_url)
    assert code == 1
    assert out == ""
    assert err.startswith("error: the database failed (")
    assert db_env.app_url not in err
    assert bazaar.attempts == 0
    assert (await stored(db_env, "t1"))[0] == "active"


async def test_a_database_failure_while_writing_stops_the_run(
    users: Users, db_env: DbEnv, bazaar: FakeBazaar, monkeypatch: pytest.MonkeyPatch
) -> None:
    alice = await users.new()
    await seed(db_env, alice, "t1", checked=later(days=-5))
    await seed(db_env, alice, "t2", checked=later(days=-4))
    bazaar.chat("t1", None)
    bazaar.chat("t2", None)
    monkeypatch.setattr(
        cli,
        "_SWEEP_REFRESH",
        text("SELECT id FROM billing_sweep_refresh(:u, :id, 'nonsense', :state, NULL)"),
    )
    code, out, err = await sweep(db_env, bazaar)
    assert (code, err) == (1, "")
    assert out == "sweep: due=2 checked=0 refunded=0 failed=2 stopped=database\n"
    assert bazaar.attempts == 1


async def test_without_the_token_file_the_sweep_exits_2(
    users: Users, db_env: DbEnv, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    alice = await users.new()
    await seed(db_env, alice, "t1", checked=later(hours=-25))
    empty = tmp_path / "empty"
    empty.write_text("")
    for value in (None, str(tmp_path / "missing"), str(empty)):
        if value is None:
            monkeypatch.delenv("OPENDONG_BAZAAR_API_TOKEN_FILE", raising=False)
        else:
            monkeypatch.setenv("OPENDONG_BAZAAR_API_TOKEN_FILE", value)
        out, err = io.StringIO(), io.StringIO()
        code = await cli.execute(["sweep"], db_env.owner_url, out=out, err=err)
        assert code == 2, value
        assert out.getvalue() == ""
        assert err.getvalue() == (
            "error: billing is not configured: OPENDONG_BAZAAR_API_TOKEN_FILE must name a "
            "non-empty file\n"
        )
    assert not checked_now((await stored(db_env, "t1"))[2])


async def test_an_unusable_token_file_exits_2_without_echoing_it(
    db_env: DbEnv, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bad = tmp_path / "token"
    bad.write_text("tokén with spaces")
    monkeypatch.setenv("OPENDONG_BAZAAR_API_TOKEN_FILE", str(bad))
    out, err = io.StringIO(), io.StringIO()
    code = await cli.execute(["sweep"], db_env.owner_url, out=out, err=err)
    assert code == 2
    assert "spaces" not in out.getvalue() + err.getvalue()
    assert err.getvalue().startswith("error: ")


async def test_the_client_comes_from_the_settings_and_the_module_runs_with_secret_files(
    users: Users, db_env: DbEnv, tmp_path: Path
) -> None:
    """Both URL variables work the way the other settings do (a ``_FILE`` secret, as the compose
    file mounts it). Nothing is due, so no call leaves the machine."""
    token = tmp_path / "bazaar-token"
    token.write_text(API_TOKEN)
    url = tmp_path / "owner-url"
    url.write_text(db_env.owner_url + "\n")
    env = {k: v for k, v in os.environ.items() if not k.startswith("OPENDONG_")}
    redis = tmp_path / "redis-url"
    redis.write_text("redis://127.0.0.1:1/0\n")  # nothing listens: nothing is due, so never used
    env |= {
        f"{cli.URL_VARIABLE}_FILE": str(url),
        "OPENDONG_BAZAAR_API_TOKEN_FILE": str(token),
        "OPENDONG_REDIS_URL_FILE": str(redis),
    }

    async def run() -> tuple[int | None, str, str]:
        proc = await asyncio.create_subprocess_exec(
            sys.executable, "-m", "app.billing.cli", "sweep", "--limit", "5",
            cwd=SERVER_DIR, env=env,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        )  # fmt: skip
        out, err = await proc.communicate()
        return proc.returncode, out.decode(), err.decode()

    code, out, err = await run()
    assert (code, err) == (0, "")
    assert out == "sweep: due=0 checked=0 refunded=0 failed=0\n"
    assert API_TOKEN not in out
    # The cap is shared with the API through Redis: without its URL the sweep does not run.
    del env["OPENDONG_REDIS_URL_FILE"]
    code, out, err = await run()
    assert (code, out) == (2, "")
    assert (
        err == "error: the sweep shares the call cap with the API: OPENDONG_REDIS_URL is not set\n"
    )


async def test_the_sweep_stops_at_the_cap_it_shares_with_the_api(
    users: Users, db_env: DbEnv, bazaar: FakeBazaar
) -> None:
    import fakeredis

    from app.billing.cap import KEY, BazaarCallCap

    alice = await users.new()
    for number in range(4):
        await seed(db_env, alice, f"t{number}", checked=later(days=-5 - number))
        bazaar.chat(f"t{number}", None)
    redis = fakeredis.FakeAsyncRedis(decode_responses=True)
    await redis.set(KEY, 1, ex=3000)  # one call of this hour was used by the API
    out, err = io.StringIO(), io.StringIO()
    code = await cli.execute(
        ["sweep"], db_env.owner_url, out=out, err=err, bazaar=bazaar.client(),
        cap=BazaarCallCap(redis, 3),
    )  # fmt: skip
    assert out.getvalue() == "sweep: due=4 checked=2 refunded=0 failed=2 stopped=cap\n"
    assert code == 1
    assert [token for _, token in bazaar.calls] == ["t3", "t2"]  # the oldest checks first
    assert checked_now((await stored(db_env, "t2"))[2])
    assert not checked_now((await stored(db_env, "t1"))[2])  # left as it is
    # The cap stays full: the next run (same hour) asks nobody.
    bazaar.calls.clear()
    out = io.StringIO()
    code = await cli.execute(
        ["sweep"], db_env.owner_url, out=out, err=err, bazaar=bazaar.client(),
        cap=BazaarCallCap(redis, 3),
    )  # fmt: skip
    assert (code, bazaar.calls) == (1, [])
    assert out.getvalue().endswith("stopped=cap\n")
    await redis.aclose()


async def test_a_sweep_answer_that_is_stale_is_not_written(
    users: Users, db_env: DbEnv, bazaar: FakeBazaar
) -> None:
    """The row is renewed (a bind) while Bazaar is being asked: the old answer is skipped."""
    alice = await users.new()
    await seed(db_env, alice, "m1", kind="media", until=later(hours=12), checked=later(days=-2))
    bazaar.sub("media_30d", "m1", later(hours=6))  # what the stale answer says

    async def renew_meanwhile() -> None:
        bazaar.before = None
        await admin_query(
            db_env.admin_url,
            "UPDATE billing_purchases SET valid_until = now() + interval '30 days', "
            "checked_at = now()",
        )

    bazaar.before = renew_meanwhile
    code, out, _ = await sweep(db_env, bazaar)
    assert (code, out) == (0, "sweep: due=1 checked=1 refunded=0 failed=0\n")
    _, until, _ = await stored(db_env, "m1")
    assert until - datetime.now(UTC) > timedelta(days=29)


# ---------------------------------------------------------------- enforce (the switch, DONG-106)
async def switch(db_env: DbEnv) -> bool:
    ((value,),) = await admin_query(db_env.admin_url, "SELECT billing_enforced()")
    return value


@pytest.fixture
def token_file(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    path = tmp_path / "bazaar-token"
    path.write_text(API_TOKEN)
    monkeypatch.setenv("OPENDONG_BAZAAR_API_TOKEN_FILE", str(path))
    return path


@pytest.fixture(autouse=True)
async def switch_off(db_env: DbEnv):
    """The switch is a row of the shared database: every test of this file leaves it off."""
    yield
    await admin_query(
        db_env.admin_url, "UPDATE billing_config SET enforced = false, changed_by = 'migration'"
    )


async def test_enforce_is_off_by_default_and_status_says_so(
    db_env: DbEnv, token_file: Path, operator: str
) -> None:
    code, out, err = await run(db_env, "enforce", "status")
    assert (code, err) == (0, "")
    assert out.startswith("enforcement: off; billing configured here: yes; last change ")
    assert "by migration" in out
    assert await switch(db_env) is False


async def test_enforce_on_and_off_flip_the_row_and_say_what_they_did(
    db_env: DbEnv, token_file: Path, operator: str
) -> None:
    code, out, err = await run(db_env, "enforce", "on")
    assert (code, err) == (0, "")
    assert out.startswith("enforcement is now on (was off)")
    assert await switch(db_env) is True
    rows = await admin_query(db_env.admin_url, "SELECT changed_by FROM billing_config")
    assert rows == [(operator,)]
    code, out, _ = await run(db_env, "enforce", "status")
    assert out.startswith("enforcement: on; billing configured here: yes;")
    assert f"by {operator}" in out
    assert await run(db_env, "enforce", "on") == (
        0,
        "enforcement is already on; nothing changed\n",
        "",
    )
    code, out, err = await run(db_env, "enforce", "off")
    assert (code, err) == (0, "")
    assert out.startswith("enforcement is now off (was on)")
    assert await switch(db_env) is False


async def test_enforce_on_is_refused_without_billing_and_changes_nothing(
    db_env: DbEnv, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    for value in (None, str(tmp_path / "absent"), ""):
        if value is None:
            monkeypatch.delenv("OPENDONG_BAZAAR_API_TOKEN_FILE", raising=False)
        else:
            monkeypatch.setenv("OPENDONG_BAZAAR_API_TOKEN_FILE", value)
        code, out, err = await run(db_env, "enforce", "on")
        assert (code, out) == (2, "")
        assert "billing is not configured" in err and "enforcement was not changed" in err
        assert await switch(db_env) is False
    empty = tmp_path / "empty"
    empty.write_text("")
    monkeypatch.setenv("OPENDONG_BAZAAR_API_TOKEN_FILE", str(empty))
    assert (await run(db_env, "enforce", "on"))[0] == 2
    assert await switch(db_env) is False


async def test_enforce_off_and_status_need_no_token_file(
    db_env: DbEnv, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("OPENDONG_BAZAAR_API_TOKEN_FILE", raising=False)
    await admin_query(db_env.admin_url, "UPDATE billing_config SET enforced = true")
    code, out, _ = await run(db_env, "enforce", "status")
    assert (code, out.startswith("enforcement: on; billing configured here: no;")) == (0, True)
    assert (await run(db_env, "enforce", "off"))[0] == 0
    assert await switch(db_env) is False


async def test_enforce_never_prints_a_secret(db_env: DbEnv, token_file: Path) -> None:
    for action in ("on", "status", "off"):
        code, out, err = await run(db_env, "enforce", action)
        assert code == 0
        for secret in (API_TOKEN, str(token_file), db_env.owner_url):
            assert secret not in out + err
    assert (await run(db_env, "enforce", "maybe"))[0] == 2  # argparse refuses it


async def test_enforce_refuses_when_the_switch_row_is_missing(db_env: DbEnv) -> None:
    """The owner cannot delete the row (no DELETE policy); the superuser can. The command does
    not guess: no row is a wrong state, exit 2."""
    await admin_query(db_env.admin_url, "DELETE FROM billing_config")
    try:
        code, out, err = await run(db_env, "enforce", "status")
        assert (code, out) == (2, "")
        assert "billing_config has no row" in err
    finally:
        await admin_query(
            db_env.admin_url,
            "INSERT INTO billing_config (singleton, enforced) VALUES (true, false)",
        )
