"""Operator command for entitlement grants (ADR-0011, "Grants"): ``python -m app.billing.cli``.

    grant --kind chat|media (--phone <number> | --group-id <uuid>) --reason <text> [--until DATE]
    revoke <grant-id>
    list [--all]
    sweep [--limit N] [--dry-run]
    enforce status|on|off
    gift-create CODE --days N --max-groups N --photos N --mib N --redeem-until DATE
    gift-stop CODE
    gift-list

**gift-…** manages the gift codes (ADR-0011, "Gift codes"). A code is folded as the API folds it
and the folded form is printed. ``gift-stop`` ends new uses only: running gifts go on, and
``revoke`` of both grants ends one of them. The numbers of a code never change.

**enforce** shows or flips the switch that makes the server act on entitlements (ADR-0011, "Chat
rules"). The switch is the one row of the table ``billing_config`` (default off), which the
server reads through ``billing_enforced()``: the SQL gate reads the row on every call, so a flip
counts at once and with no restart (only the ``enforced`` flag that ``/billing/products`` and
``/billing/entitlements`` report is cached for five seconds in each process), and no setting or
environment variable can override it.
``enforce on`` is refused (exit 2, nothing changed) unless billing is configured in this
environment (``OPENDONG_BAZAAR_API_TOKEN_FILE`` names a non-empty file): a server whose database
says "on" and has no token file refuses to start. It prints what it did (the new and the old
state), never a token, a path or the connection URL. ``enforce status`` prints the state, the
time of the last change and who made it.

It connects as ``opendong_owner`` with ``OPENDONG_MIGRATION_DATABASE_URL`` (the variable that
Alembic uses; ``OPENDONG_MIGRATION_DATABASE_URL_FILE`` names a secret file with it), never over
HTTP: there is no remote admin surface. The owner passes the policy of ``entitlement_grants`` and
reads ``users`` and ``groups`` directly. A group grant covers every active member of the group,
those who join later too (the rule is in ``entitlement_active``).

**sweep** is the server-side refund check (ADR-0011, "Keeping state fresh"): run it hourly from
cron. It is a bounded scheduled check, not continuous polling. It reads the purchases that are
due, of every account, in one short transaction (``billing_sweep_due``: a one-time purchase daily
for its first 30 days and then every 30 days, a subscription by the rules of ``/refresh``; at
most ``--limit`` rows, default 200), closes it, asks Bazaar about each one in turn with a pause
of 0.2 s between calls, and writes each answer in a new short transaction
(``billing_sweep_refresh``, which holds the same rules as ``/refresh``). **No transaction is open
while Bazaar is called.** The run stops at the first Bazaar outage (network, 5xx, 408, 429) or
refusal of our own API token (401, 403), and when the server-wide cap on Bazaar calls
(``OPENDONG_BAZAAR_CALLS_PER_HOUR``, default 300 per hour, one Redis counter shared with the API's
purchase and refresh routes) is reached, ``stopped=cap``; a row that was not asked is left as it
is. A row is written only if its ``checked_at`` is still the one that was read (a bind or refresh
in between made the answer stale). ``--dry-run`` asks Bazaar but writes nothing. It needs the
Bazaar token file (``OPENDONG_BAZAAR_API_TOKEN_FILE``) and the Redis URL (``OPENDONG_REDIS_URL``).
The output is one summary line, ``sweep: due=N checked=N refunded=N failed=N``, plus
``stopped=<reason>`` when the run ended early; ``checked`` counts the rows whose answer was
written (a row Bazaar does not know, or whose product is retired, is only touched and counts too),
``failed`` is ``due - checked``.

Exit codes: 0 done, 2 the input or the configuration is wrong (unknown phone or group, bad date,
no such grant, a bad ``--limit``, no database URL or one that cannot be parsed, no Bazaar token
file or Redis URL for ``sweep``), 1 the database failed or, for ``sweep``, Bazaar was unavailable,
refused our token or the call cap was reached. The output holds ids, kinds, counts and the
reason text; the connection URL is never printed, and no purchase token or API token is ever
printed or logged.
"""

import argparse
import asyncio
import getpass
import os
import sys
import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import TextIO

from pydantic import SecretStr
from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app.auth.phone import normalise_phone
from app.billing.bazaar import BazaarClient
from app.billing.cap import BazaarCallCap
from app.billing.gifts import MAX_CODE, MIN_CODE, fold_code
from app.billing.refresh import RefreshHalted, ask_bazaar
from app.billing.skus import EntitlementKind
from app.db import make_engine
from app.settings import Settings

URL_VARIABLE = "OPENDONG_MIGRATION_DATABASE_URL"
MAX_REASON = 500
EXIT_OK, EXIT_FAILED, EXIT_INPUT = 0, 1, 2
SWEEP_DEFAULT_LIMIT = 200
SWEEP_MAX_LIMIT = 1000
# The pause between two Bazaar calls of one sweep run (read when the run starts).
SWEEP_PAUSE_SECONDS = 0.2


class CliError(Exception):
    """A wrong input; the message is for the operator and holds no secret."""


_LIST_COLUMNS = (
    "SELECT id, kind, user_id, group_id, reason, granted_by, valid_until, revoked_at, created_at, "
    "max_photos, max_bytes "
    "FROM entitlement_grants "
)
_LIST_ALL = text(_LIST_COLUMNS + "ORDER BY created_at, id")  # noqa: S608  # nosemgrep: avoid-sqlalchemy-text
_LIST_IN_FORCE = text(  # noqa: S608  # nosemgrep: avoid-sqlalchemy-text
    _LIST_COLUMNS
    + "WHERE revoked_at IS NULL AND (valid_until IS NULL OR valid_until > now()) "
    + "ORDER BY created_at, id"
)


# option: (name of the argument, most, meaning)
_GIFT_NUMBERS = {
    "--days": ("days", 366, "length of the gift, from its use"),
    "--max-groups": ("max_groups", 100_000, "most groups that can use the code"),
    "--photos": ("photos", 500, "most photos per group"),
    "--mib": ("mib", 1024, "most MiB of photos per group"),
}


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
    sweep = commands.add_parser(
        "sweep", help="ask Bazaar about the purchases that are due (refund check, run hourly)"
    )
    sweep.add_argument(
        "--limit", type=int, default=SWEEP_DEFAULT_LIMIT, help="most rows per run (default 200)"
    )
    sweep.add_argument(
        "--dry-run", action="store_true", help="ask Bazaar but write nothing to the database"
    )
    enforce = commands.add_parser(
        "enforce", help="show or flip the entitlement switch of the database (default off)"
    )
    enforce.add_argument("action", choices=["status", "on", "off"])
    create = commands.add_parser("gift-create", help="make a gift code (chat and a few photos)")
    create.add_argument("code")
    for option, (_, _, meaning) in _GIFT_NUMBERS.items():
        create.add_argument(option, type=int, required=True, help=meaning)
    create.add_argument(
        "--redeem-until", required=True, help="YYYY-MM-DD: usable through the end of that day (UTC)"
    )
    stop = commands.add_parser("gift-stop", help="no new uses of a code; running gifts go on")
    stop.add_argument("code")
    commands.add_parser("gift-list", help="show every gift code and its uses")
    return parser


def _uuid(value: str, what: str) -> uuid.UUID:
    try:
        return uuid.UUID(value)
    except ValueError:
        raise CliError(f"{what} is not a valid id") from None


def _until(value: str | None, option: str = "--until") -> datetime | None:
    if value is None:
        return None
    try:
        day = date.fromisoformat(value)
    except ValueError:
        raise CliError(f"{option} must be a date as YYYY-MM-DD") from None
    end = datetime(day.year, day.month, day.day, tzinfo=UTC) + timedelta(days=1)
    if end <= datetime.now(UTC):
        raise CliError(f"{option} is in the past")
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
    print("id\tkind\ttarget\tuntil\trevoked\tgranted_by\tcreated\tlimits\treason", file=out)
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
            f"{r['max_photos']} photos, {r['max_bytes']} bytes" if r["max_photos"] else None,
            r["reason"],
        )
        print("\t".join(_line(c) for c in cells), file=out)


def _gift_code(raw: str) -> str:
    code = fold_code(raw)
    if code is None:
        raise CliError(f"the code must have {MIN_CODE} to {MAX_CODE} letters, digits, - or _")
    return code


async def _gift_create(conn: AsyncConnection, args: argparse.Namespace, out: TextIO) -> None:
    code = _gift_code(args.code)
    for option, (name, most, _) in _GIFT_NUMBERS.items():
        if not 1 <= getattr(args, name) <= most:
            raise CliError(f"{option} must be 1 to {most}")
    redeem_until = _until(args.redeem_until, "--redeem-until")
    made = await conn.execute(
        text(
            "INSERT INTO gift_codes (code, valid_days, max_groups, max_photos, max_bytes, "
            "redeem_until, created_by) VALUES (:code, :days, :groups, :photos, :bytes, :until, "
            ":by) ON CONFLICT (code) DO NOTHING RETURNING id"
        ),
        {
            "code": code,
            "days": args.days,
            "groups": args.max_groups,
            "photos": args.photos,
            "bytes": args.mib * 1024 * 1024,
            "until": redeem_until,
            "by": _operator(),
        },
    )
    if made.first() is None:
        raise CliError("this code exists already (also when it is stopped)")
    print(
        f"gift code {code}: {args.days} days, {args.max_groups} groups, {args.photos} photos and "
        f"{args.mib} MiB per group; usable until {redeem_until}",
        file=out,
    )


async def _gift_stop(conn: AsyncConnection, args: argparse.Namespace, out: TextIO) -> None:
    code = _gift_code(args.code)
    stopped = await conn.execute(
        text(
            "UPDATE gift_codes SET stopped_at = now() "
            "WHERE code = :code AND stopped_at IS NULL RETURNING id"
        ),
        {"code": code},
    )
    if stopped.first() is not None:
        print(f"stopped {code}; running gifts go on", file=out)
        return
    known = await conn.execute(text("SELECT 1 FROM gift_codes WHERE code = :c"), {"c": code})
    raise CliError("the code is already stopped" if known.first() else "no such code")


async def _gift_list(conn: AsyncConnection, args: argparse.Namespace, out: TextIO) -> None:
    rows = await conn.execute(
        text(
            "SELECT c.code, c.max_groups, c.valid_days, c.max_photos, c.max_bytes, "
            "c.redeem_until, c.stopped_at, c.created_by, "
            "(SELECT count(*) FROM gift_redemptions r WHERE r.code_id = c.id) AS used "
            "FROM gift_codes c ORDER BY c.created_at, c.id"
        )
    )
    print("code\tused\tdays\tphotos\tbytes\tredeem_until\tstopped\tcreated_by", file=out)
    for r in rows.mappings():
        cells = (
            r["code"],
            f"{r['used']}/{r['max_groups']}",
            r["valid_days"],
            r["max_photos"],
            r["max_bytes"],
            r["redeem_until"].isoformat(),
            r["stopped_at"].isoformat() if r["stopped_at"] else None,
            r["created_by"],
        )
        print("\t".join(_line(c) for c in cells), file=out)


def _billing_settings(url: str) -> Settings:
    """The server settings as the environment has them. The database URL is only there because
    ``Settings`` needs one; it is not used. ``CliError`` when they are not valid."""
    try:
        return Settings(database_url=SecretStr(url))
    except ValueError:  # pydantic's message can quote a value
        raise CliError("the server settings are not valid (OPENDONG_* variables)") from None


_ENFORCE_ROW = text(
    "SELECT enforced, changed_at, changed_by FROM billing_config WHERE singleton FOR UPDATE"
)
_ENFORCE_SET = text(
    "UPDATE billing_config SET enforced = :on, changed_at = now(), changed_by = :by WHERE singleton"
)


async def _enforce(conn: AsyncConnection, args: argparse.Namespace, out: TextIO) -> None:
    """``enforce status|on|off``: the switch of ADR-0011 is a row of ``billing_config`` (the
    server reads it through ``billing_enforced()``; the SQL gate sees a flip at once, no restart;
    only the flag the billing routes report is cached for a few seconds). ``on`` is refused
    unless billing is configured here (the token file named by
    ``OPENDONG_BAZAAR_API_TOKEN_FILE``): the server refuses to start in that state. Prints what
    it did; never a token, a path or the database URL."""
    row = (await conn.execute(_ENFORCE_ROW)).mappings().first()
    if row is None:
        raise CliError("billing_config has no row: is migration 0020_chat_gating applied?")
    before = bool(row["enforced"])
    if args.action == "status":
        configured = _billing_settings(args.database_url).billing_configured
        print(
            f"enforcement: {'on' if before else 'off'}; billing configured here: "
            f"{'yes' if configured else 'no'}; last change {row['changed_at'].isoformat()} "
            f"by {_line(row['changed_by'])}",
            file=out,
        )
        return
    wanted = args.action == "on"
    if wanted and not _billing_settings(args.database_url).billing_configured:
        raise CliError(
            "billing is not configured: OPENDONG_BAZAAR_API_TOKEN_FILE must name a non-empty "
            "file, or the server would refuse to start; enforcement was not changed"
        )
    if wanted == before:
        print(f"enforcement is already {'on' if before else 'off'}; nothing changed", file=out)
        return
    await conn.execute(_ENFORCE_SET, {"on": wanted, "by": _operator()})
    print(
        f"enforcement is now {'on' if wanted else 'off'} (was {'on' if before else 'off'}); "
        "the database gate follows at once; the billing routes report it within a few seconds",
        file=out,
    )


_COMMANDS = {
    "grant": _grant,
    "revoke": _revoke,
    "list": _list,
    "enforce": _enforce,
    "gift-create": _gift_create,
    "gift-stop": _gift_stop,
    "gift-list": _gift_list,
}

_SWEEP_DUE = text("SELECT id, user_id, sku, kind, token, checked_at FROM billing_sweep_due(:limit)")
# ``seen`` is the checked_at that _SWEEP_DUE returned: the row is written only if it is unchanged.
_SWEEP_REFRESH = text(
    "SELECT id FROM billing_sweep_refresh(:u, :id, CAST(:valid_until AS timestamptz), "
    "CAST(:state AS text), NULL, CAST(:seen AS timestamptz))"
)


@dataclass
class SweepResult:
    due: int = 0
    checked: int = 0
    refunded: int = 0
    # Why the run ended early: unavailable, refused, cap or database.
    stopped: str | None = None

    def line(self, *, dry_run: bool) -> str:
        text_ = (
            f"sweep{' (dry run)' if dry_run else ''}: due={self.due} checked={self.checked} "
            f"refunded={self.refunded} failed={self.due - self.checked}"
        )
        return text_ + (f" stopped={self.stopped}" if self.stopped else "")


def _bazaar_from_settings(url: str) -> tuple[BazaarClient, BazaarCallCap]:
    """The Bazaar client of the server settings and the server-wide cap on calls (the same Redis
    counter as the API); ``CliError`` when billing or Redis is not set up. The database URL is
    only there because ``Settings`` needs one; it is not used."""
    settings = _billing_settings(url)
    if not settings.billing_configured:
        raise CliError(
            "billing is not configured: OPENDONG_BAZAAR_API_TOKEN_FILE must name a non-empty file"
        )
    if not (settings.debug or settings.bazaar_base_url.startswith("https://")):
        raise CliError("OPENDONG_BAZAAR_BASE_URL must be an https URL")
    try:
        client = BazaarClient.from_settings(settings)
    except (OSError, ValueError):  # never echo: the file content is the secret
        raise CliError("the Bazaar API token file is unreadable or not a valid token") from None
    redis_url = settings.redis_url.get_secret_value().strip() if settings.redis_url else ""
    if not redis_url:
        raise CliError("the sweep shares the call cap with the API: OPENDONG_REDIS_URL is not set")
    try:
        redis = Redis.from_url(redis_url, decode_responses=True)
    except (OSError, ValueError):  # the message of the parser can quote the URL
        raise CliError("OPENDONG_REDIS_URL is not a usable Redis URL") from None
    return client, BazaarCallCap(redis, settings.bazaar_calls_per_hour)


async def _sweep(
    engine: AsyncEngine,
    args: argparse.Namespace,
    out: TextIO,
    client: BazaarClient,
    cap: BazaarCallCap | None = None,
) -> int:
    """The refund sweep (see the module docstring). Never holds a transaction across a Bazaar
    call: the due rows are read in one short transaction, each answer is written in its own.
    ``cap`` None (a test seam) makes the calls without the server-wide cap."""
    result = SweepResult()
    gate = cap.take if cap is not None else None
    try:
        async with engine.begin() as conn:
            due = list((await conn.execute(_SWEEP_DUE, {"limit": args.limit})).mappings().all())
        result.due = len(due)
        for number, row in enumerate(due):
            if number:
                await asyncio.sleep(SWEEP_PAUSE_SECONDS)
            try:
                answer = await ask_bazaar(client, row["sku"], row["token"], gate)
            except RefreshHalted as halt:  # the rest would fail the same way: row left as it is
                result.stopped = halt.reason
                break
            if not args.dry_run:
                try:
                    async with engine.begin() as conn:
                        await conn.execute(
                            _SWEEP_REFRESH,
                            {
                                "u": row["user_id"],
                                "id": row["id"],
                                "valid_until": answer.valid_until,
                                "state": answer.state,
                                "seen": row["checked_at"],
                            },
                        )
                except SQLAlchemyError:
                    result.stopped = "database"
                    break
            result.checked += 1
            result.refunded += answer.refunded
    finally:
        await client.aclose()
    print(result.line(dry_run=args.dry_run), file=out)
    return EXIT_OK if result.stopped is None else EXIT_FAILED


def _database_url() -> str | None:
    """The URL of the environment: the variable, or the secret file the ``_FILE`` variable names
    (as every other setting; the compose file mounts the owner URL as a secret)."""
    value = os.environ.get(URL_VARIABLE)
    if value:
        return value
    path = os.environ.get(f"{URL_VARIABLE}_FILE")
    if path:
        try:
            return Path(path).read_text(encoding="utf-8").strip() or None
        except OSError:
            return None
    return None


async def execute(
    argv: list[str],
    database_url: str | None,
    *,
    out: TextIO = sys.stdout,
    err: TextIO = sys.stderr,
    bazaar: BazaarClient | None = None,
    cap: BazaarCallCap | None = None,
) -> int:
    """Run one command; returns the exit code. ``database_url`` None reads the environment.
    ``bazaar`` and ``cap`` are test injection points for ``sweep``; with no ``bazaar`` the client
    and the cap are built from the settings (the cap needs ``OPENDONG_REDIS_URL``). A ``bazaar``
    without a ``cap`` runs without the cap."""
    try:
        args = _parser().parse_args(argv)
    except SystemExit as exc:  # argparse printed its message to stderr
        return int(exc.code or 0)
    url = database_url or _database_url()
    if not url:
        print(f"error: {URL_VARIABLE} is not set", file=err)
        return EXIT_INPUT
    args.database_url = url  # for the commands that read the server settings (enforce)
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
        if args.command == "sweep":
            if not 1 <= args.limit <= SWEEP_MAX_LIMIT:
                raise CliError(f"--limit must be 1 to {SWEEP_MAX_LIMIT}")
            if bazaar is not None:  # injected by a test: its cap, if any, is the caller's
                return await _sweep(engine, args, out, bazaar, cap)
            client, built = _bazaar_from_settings(url)
            try:
                return await _sweep(engine, args, out, client, built)
            finally:
                await built.redis.aclose()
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
