"""The operator command ``python -m app.billing.cli`` (ADR-0011, "Grants", DONG-105).

It runs as ``opendong_owner`` against the test database. What a grant gives is read back through
``entitlement_active`` as the application role."""

import asyncio
import io
import os
import sys
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import text

from app.billing import cli
from app.db import user_session
from tests.conftest import DbEnv, admin_query, wipe
from tests.groups_helpers import User, Users

SERVER_DIR = Path(__file__).resolve().parent.parent


@pytest.fixture(autouse=True)
async def clean_billing(db_env: DbEnv):
    yield
    await wipe(
        db_env.admin_url,
        "TRUNCATE billing_intents, billing_purchase_tokens, billing_purchases, entitlement_grants",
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
