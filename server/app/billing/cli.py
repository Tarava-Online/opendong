"""Operator command for entitlement grants (ADR-0011, "Grants"): ``python -m app.billing.cli``.

    grant --kind chat|media (--phone <number> | --group-id <uuid>) --reason <text> [--until DATE]
    revoke <grant-id>
    list [--all]

It connects as ``opendong_owner`` with ``OPENDONG_MIGRATION_DATABASE_URL`` (the variable that
Alembic uses), never over HTTP: there is no remote admin surface. The owner passes the policy of
``entitlement_grants`` and reads ``users`` and ``groups`` directly. A group grant covers every
active member of the group, those who join later too (the rule is in ``entitlement_active``).

Exit codes: 0 done, 2 the input or the configuration is wrong (unknown phone or group, bad date,
no such grant, no database URL or one that cannot be parsed), 1 the database failed. The output
holds ids, kinds and the reason text; the connection URL is never printed, and there is no token
to print.
"""

import argparse
import asyncio
import getpass
import os
import sys
import uuid
from datetime import UTC, date, datetime, timedelta
from typing import TextIO

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncConnection

from app.auth.phone import normalise_phone
from app.billing.skus import EntitlementKind
from app.db import make_engine

URL_VARIABLE = "OPENDONG_MIGRATION_DATABASE_URL"
MAX_REASON = 500
EXIT_OK, EXIT_FAILED, EXIT_INPUT = 0, 1, 2


class CliError(Exception):
    """A wrong input; the message is for the operator and holds no secret."""


_LIST_COLUMNS = (
    "SELECT id, kind, user_id, group_id, reason, granted_by, valid_until, revoked_at, created_at "
    "FROM entitlement_grants "
)
_LIST_ALL = text(_LIST_COLUMNS + "ORDER BY created_at, id")  # noqa: S608
_LIST_IN_FORCE = text(  # noqa: S608
    _LIST_COLUMNS
    + "WHERE revoked_at IS NULL AND (valid_until IS NULL OR valid_until > now()) "
    + "ORDER BY created_at, id"
)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m app.billing.cli", description="Entitlement grants (ADR-0011)."
    )
    commands = parser.add_subparsers(dest="command", required=True)
    grant = commands.add_parser("grant", help="give chat or media to an account or a group")
    grant.add_argument("--kind", required=True, choices=[k.value for k in EntitlementKind])
    target = grant.add_mutually_exclusive_group(required=True)
    target.add_argument("--phone", help="the account's phone number (as at sign-up)")
    target.add_argument("--group-id", help="a group: all its members, now and later")
    grant.add_argument("--reason", required=True, help="why (team, gift, Bazaar reviewer ...)")
    grant.add_argument("--until", help="YYYY-MM-DD: valid through the end of that day (UTC)")
    revoke = commands.add_parser("revoke", help="end a grant now")
    revoke.add_argument("grant_id")
    show = commands.add_parser("list", help="show the grants that are in force")
    show.add_argument("--all", action="store_true", help="also revoked and expired ones")
    return parser


def _uuid(value: str, what: str) -> uuid.UUID:
    try:
        return uuid.UUID(value)
    except ValueError:
        raise CliError(f"{what} is not a valid id") from None


def _until(value: str | None) -> datetime | None:
    if value is None:
        return None
    try:
        day = date.fromisoformat(value)
    except ValueError:
        raise CliError("--until must be a date as YYYY-MM-DD") from None
    end = datetime(day.year, day.month, day.day, tzinfo=UTC) + timedelta(days=1)
    if end <= datetime.now(UTC):
        raise CliError("--until is in the past")
    return end


def _line(value: object) -> str:
    """One printable cell: no newline or control character from a free-text reason."""
    return " ".join(str(value).split()) if value is not None else "-"


def _operator() -> str:
    try:
        name = getpass.getuser()
    except (KeyError, OSError):
        name = f"uid{os.getuid()}"
    return f"cli:{name}"


async def _grant(conn: AsyncConnection, args: argparse.Namespace, out: TextIO) -> None:
    reason = " ".join(args.reason.split())
    if not reason or len(reason) > MAX_REASON:
        raise CliError(f"--reason must be 1 to {MAX_REASON} characters")
    valid_until = _until(args.until)
    user_id = group_id = None
    if args.phone is not None:
        phone = normalise_phone(args.phone)
        if phone is None:
            raise CliError("--phone is not a valid phone number")
        found = (
            await conn.execute(
                text("SELECT id FROM users WHERE phone_e164 = :p AND deleted_at IS NULL"),
                {"p": phone},
            )
        ).scalar_one_or_none()
        if found is None:
            raise CliError("no account has this phone number")
        user_id, target = found, f"user {found}"
    else:
        group_id = _uuid(args.group_id, "--group-id")
        if (
            await conn.execute(text("SELECT 1 FROM groups WHERE id = :g"), {"g": group_id})
        ).first() is None:
            raise CliError("no such group")
        target = f"group {group_id}"
    grant_id = (
        await conn.execute(
            text(
                "INSERT INTO entitlement_grants "
                "(kind, user_id, group_id, reason, granted_by, valid_until) "
                "VALUES (:kind, :u, :g, :reason, :by, :until) RETURNING id"
            ),
            {
                "kind": args.kind,
                "u": user_id,
                "g": group_id,
                "reason": reason,
                "by": _operator(),
                "until": valid_until,
            },
        )
    ).scalar_one()
    until = valid_until.isoformat() if valid_until else "no end"
    print(f"granted {args.kind} to {target}; id {grant_id}; until {until}", file=out)


async def _revoke(conn: AsyncConnection, args: argparse.Namespace, out: TextIO) -> None:
    grant_id = _uuid(args.grant_id, "the grant id")
    done = (
        await conn.execute(
            text(
                "UPDATE entitlement_grants SET revoked_at = now() "
                "WHERE id = :id AND revoked_at IS NULL RETURNING id"
            ),
            {"id": grant_id},
        )
    ).first()
    if done is not None:
        print(f"revoked {grant_id}", file=out)
        return
    known = (
        await conn.execute(
            text("SELECT 1 FROM entitlement_grants WHERE id = :id"), {"id": grant_id}
        )
    ).first()
    raise CliError("the grant is already revoked" if known else "no such grant")


async def _list(conn: AsyncConnection, args: argparse.Namespace, out: TextIO) -> None:
    rows = (await conn.execute(_LIST_ALL if args.all else _LIST_IN_FORCE)).mappings()
    print("id\tkind\ttarget\tuntil\trevoked\tgranted_by\tcreated\treason", file=out)
    for r in rows:
        target = f"user:{r['user_id']}" if r["user_id"] else f"group:{r['group_id']}"
        cells = (
            r["id"],
            r["kind"],
            target,
            r["valid_until"].isoformat() if r["valid_until"] else None,
            r["revoked_at"].isoformat() if r["revoked_at"] else None,
            r["granted_by"],
            r["created_at"].isoformat(),
            r["reason"],
        )
        print("\t".join(_line(c) for c in cells), file=out)


_COMMANDS = {"grant": _grant, "revoke": _revoke, "list": _list}


async def execute(
    argv: list[str], database_url: str | None, *, out: TextIO = sys.stdout, err: TextIO = sys.stderr
) -> int:
    """Run one command; returns the exit code. ``database_url`` None reads the environment."""
    try:
        args = _parser().parse_args(argv)
    except SystemExit as exc:  # argparse printed its message to stderr
        return int(exc.code or 0)
    url = database_url or os.environ.get(URL_VARIABLE)
    if not url:
        print(f"error: {URL_VARIABLE} is not set", file=err)
        return EXIT_INPUT
    try:
        engine = make_engine(url, pooled=False)
    except (SQLAlchemyError, ValueError, ImportError) as exc:
        # A wrong URL is a wrong configuration (exit 2). The class only: the message of the
        # parser can quote the URL, and with it the password.
        print(
            f"error: {URL_VARIABLE} is not a usable database URL ({type(exc).__name__})", file=err
        )
        return EXIT_INPUT
    try:
        # One transaction per command: it commits on a clean end and rolls back on an error.
        async with engine.begin() as conn:
            await _COMMANDS[args.command](conn, args, out)
    except CliError as exc:
        print(f"error: {exc}", file=err)
        return EXIT_INPUT
    except (SQLAlchemyError, OSError) as exc:
        # The class only: a driver message can carry the connection URL.
        print(f"error: the database failed ({type(exc).__name__})", file=err)
        return EXIT_FAILED
    finally:
        await engine.dispose()
    return EXIT_OK


def main(argv: list[str] | None = None) -> int:
    return asyncio.run(execute(sys.argv[1:] if argv is None else argv, None))


if __name__ == "__main__":
    sys.exit(main())
