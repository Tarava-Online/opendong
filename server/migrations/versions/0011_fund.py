"""The shared fund: transfers, the custodian offer and their write door.

Design: docs/adr/0007-ledger-fund-settlement.md. Run as ``opendong_owner``. Personal debts and
payments (0012) and settlement access (0013) come later.

- ``ledger_transfers`` and ``fund_custodian_offers`` with forced RLS. The application role may
  only read them. The table holds all four kinds; the functions refuse ``payment`` until 0012.
- One write door, as in 0010: every function reads the caller from the session settings, locks
  the group row and judges the state in later statements. ``ledger_lock_group`` and
  ``ledger_post_transfer`` are internal: the application role cannot execute them.
- A decided transfer is final for every role.
- A new custodian voids a standing offer.
- Fund first: ``ledger_cover`` (internal) pays a member's event debt from their deposit. It
  runs at finalize (the entry records the event), when a deposit is confirmed, when a pending
  refund is rejected or cancelled, and in a reopen.
- ``ledger_post_event`` and ``ledger_reopen_event`` of 0010 are replaced: the reopen also
  reverses the cover of that finalize and checks the fund last. The backfill writer of 0010
  gets no cover.
- The custodian guard (deferred, definer) judges every custodian change that is not a
  statement of the owner. ``ledger_release_deleted_member`` cancels what waits for a member
  whose account is deleted in the same transaction. ``app_fund_overview`` is for the current
  custodian. The application may no longer insert or update every column of ``group_people``:
  ``ledger_released_at`` is for the owner.

The downgrade refuses, and changes nothing, while a transfer, an offer or a cover entry exists.
Otherwise it restores the two functions of 0010 and the grants on ``group_people`` and drops
what this migration added.

Revision ID: 0011_fund
Revises: 0010_ledger
"""

# ruff: noqa: S608 - every statement is built only from the constants of this file.

from alembic import op

revision = "0011_fund"
down_revision = "0010_ledger"
branch_labels = None
depends_on = None

TABLES = ("ledger_transfers", "fund_custodian_offers")

# (signature, executable by the application)
NEW_FUNCTIONS = (
    ("ledger_transfers_guard()", False),
    ("ledger_drop_custodian_offer()", False),
    ("ledger_lock_group()", False),
    ("ledger_check_fund(uuid, uuid)", False),
    ("ledger_cover(uuid, uuid[], uuid, uuid)", False),
    ("ledger_post_transfer(uuid, uuid, uuid)", False),
    ("ledger_create_transfer(uuid, text, uuid, uuid, bigint, text, bytea)", True),
    ("ledger_confirm_transfer(uuid)", True),
    ("ledger_reject_transfer(uuid)", True),
    ("ledger_cancel_transfer(uuid)", True),
    ("ledger_offer_custodian(uuid)", True),
    ("ledger_withdraw_custodian_offer()", True),
    ("ledger_accept_custodian_offer()", True),
    ("ledger_custodian_guard()", False),
    ("ledger_release_guard()", False),
    ("users_deletion_final()", False),
    ("ledger_release_deleted_member()", True),
    ("app_fund_overview()", True),
)

_PATH = "SET search_path = pg_catalog, public, pg_temp"
_DEFINER = f"SECURITY DEFINER {_PATH}"

MAX_AMOUNT = 1_000_000_000_000
MAX_NOTE = 120
MAX_PENDING_PER_CREATOR = 50


def _check(name: str) -> str:
    """The ``USING`` of a named check violation; app/errors.py maps the name to an API error."""
    return f"USING ERRCODE = 'check_violation', CONSTRAINT = '{name}'"


# Each statement after a lock has to see what was committed while it waited. No API error.
_READ_COMMITTED = """  IF current_setting('transaction_isolation') <> 'read committed' THEN
    RAISE EXCEPTION 'this write needs the read committed isolation level';
  END IF;"""


def _refuse(message: str, name: str) -> str:
    return f"RAISE EXCEPTION '{message}' {_check(name)};"


_NOT_FOUND = _refuse("not found", "opendong_ledger_not_found")
_NOT_PENDING = _refuse("the transfer is decided already", "opendong_transfer_not_pending")
_NOT_CONFIRMER = _refuse("only the confirmer decides", "opendong_transfer_not_confirmer")
_SHORT = _refuse("the fund does not hold that much", "opendong_fund_insufficient")


# ---------------------------------------------------------------- journal sums
def _cash(group: str) -> str:
    return f"""(SELECT COALESCE(sum(l.amount), 0) FROM public.ledger_lines l
      WHERE l.group_id = {group} AND l.account = 'fund')"""


def _free_cash(group: str) -> str:
    """The sum of all balances: cash minus all deposits."""
    return f"""(SELECT COALESCE(-sum(l.amount), 0) FROM public.ledger_lines l
      WHERE l.group_id = {group} AND l.account = 'member')"""


def _held(group: str, person: str, account: str) -> str:
    """The balance (``member``) or the deposit (``deposit``) of a person."""
    return f"""(SELECT COALESCE(-sum(l.amount), 0) FROM public.ledger_lines l
      WHERE l.group_id = {group} AND l.person_id = {person} AND l.account = '{account}')"""


def _pending(group: str, kind: str, person: str | None = None) -> str:
    """What the pending transfers of a kind reserve, in the group or towards one person."""
    of_person = "" if person is None else f" AND r.to_person_id = {person}"
    return f"""(SELECT COALESCE(sum(r.amount), 0) FROM public.ledger_transfers r
      WHERE r.group_id = {group} AND r.kind = '{kind}' AND r.status = 'pending'{of_person})"""


def _custodian(group: str) -> str:
    return f"(SELECT g.custodian_person_id FROM public.groups g WHERE g.id = {group})"


def _active(group: str, person: str) -> str:
    """A member who did not leave and whose account is not deleted."""
    return f"""EXISTS (SELECT 1 FROM public.group_people p
      JOIN public.users u ON u.id = p.user_id
      WHERE p.group_id = {group} AND p.id = {person} AND p.kind = 'member'
      AND p.left_at IS NULL AND u.deleted_at IS NULL)"""


def _pending_fund(group: str) -> str:
    return f"""EXISTS (SELECT 1 FROM public.ledger_transfers r
      WHERE r.group_id = {group} AND r.status = 'pending' AND r.kind <> 'payment')"""


# ---------------------------------------------------------------- tables
def _create_tables() -> None:
    person = "FOREIGN KEY (group_id, {0}) REFERENCES group_people (group_id, id)"
    op.execute(
        "CREATE TABLE ledger_transfers ("
        "id uuid NOT NULL, "
        "group_id uuid NOT NULL REFERENCES groups (id), "
        "kind text NOT NULL CHECK (kind IN ('payment', 'deposit', 'refund', 'payout')), "
        # The fund side of a fund kind is NULL; custodian_person_id says who held the fund.
        "from_person_id uuid, "
        "to_person_id uuid, "
        "custodian_person_id uuid, "
        "amount bigint NOT NULL "
        f"CONSTRAINT ledger_transfers_amount CHECK (amount BETWEEN 1 AND {MAX_AMOUNT}), "
        "note text CONSTRAINT ledger_transfers_note "
        f"CHECK (char_length(note) BETWEEN 1 AND {MAX_NOTE}), "
        "status text NOT NULL "
        "CHECK (status IN ('pending', 'confirmed', 'rejected', 'cancelled')), "
        "created_by_person_id uuid NOT NULL, "
        "create_hash bytea NOT NULL CHECK (octet_length(create_hash) = 32), "
        "created_at timestamptz NOT NULL DEFAULT now(), "
        "decided_at timestamptz, "
        "PRIMARY KEY (group_id, id), "
        f"CONSTRAINT ledger_transfers_from {person.format('from_person_id')}, "
        f"CONSTRAINT ledger_transfers_to {person.format('to_person_id')}, "
        f"CONSTRAINT ledger_transfers_custodian {person.format('custodian_person_id')}, "
        f"CONSTRAINT ledger_transfers_creator {person.format('created_by_person_id')}, "
        "CONSTRAINT ledger_transfers_sides CHECK (CASE kind "
        "WHEN 'payment' THEN from_person_id IS NOT NULL AND to_person_id IS NOT NULL "
        "AND from_person_id <> to_person_id AND custodian_person_id IS NULL "
        "WHEN 'deposit' THEN from_person_id IS NOT NULL AND to_person_id IS NULL "
        "AND custodian_person_id IS NOT NULL "
        "ELSE from_person_id IS NULL AND to_person_id IS NOT NULL "
        "AND custodian_person_id IS NOT NULL END), "
        "CONSTRAINT ledger_transfers_decided CHECK "
        "((status = 'pending') = (decided_at IS NULL)))"
    )
    op.execute(
        "CREATE INDEX ledger_transfers_pending ON ledger_transfers "
        "(group_id, created_by_person_id) WHERE status = 'pending'"
    )
    op.execute(
        "ALTER TABLE ledger_entries ADD CONSTRAINT ledger_entries_transfer "
        "FOREIGN KEY (group_id, transfer_id) REFERENCES ledger_transfers (group_id, id)"
    )
    # One offer per group. Who made it is not kept: every member reads the row.
    op.execute(
        "CREATE TABLE fund_custodian_offers ("
        "group_id uuid PRIMARY KEY REFERENCES groups (id), "
        "offered_person_id uuid NOT NULL, "
        "created_at timestamptz NOT NULL DEFAULT now(), "
        f"CONSTRAINT fund_custodian_offers_person {person.format('offered_person_id')})"
    )


def _create_function(signature: str, returns: str, options: str, body: str) -> None:
    op.execute(
        f"CREATE FUNCTION public.{signature} RETURNS {returns} "
        f"LANGUAGE plpgsql {options} AS $$ {body} $$"
    )


def _create_triggers_of_the_tables() -> None:
    _create_function(
        "ledger_transfers_guard()",
        "trigger",
        _PATH,
        f"""
BEGIN
  IF TG_OP = 'INSERT' THEN
    NEW.created_at := now();
    NEW.decided_at := CASE WHEN NEW.status <> 'pending' THEN now() END;
    RETURN NEW;
  END IF;
  IF TG_OP = 'UPDATE' THEN
    IF OLD.status = 'pending' AND NEW.status <> 'pending'
        AND to_jsonb(NEW) - ARRAY['status', 'decided_at']
          = to_jsonb(OLD) - ARRAY['status', 'decided_at'] THEN
      NEW.decided_at := now();
      RETURN NEW;
    END IF;
  END IF;
  {_refuse("a transfer is only decided, once", "opendong_transfer_final")}
END""",
    )
    # Definer: the application, which changes the custodian, cannot delete an offer. Clearing
    # the custodian keeps the offer: the fund then waits for someone to take it.
    _create_function(
        "ledger_drop_custodian_offer()",
        "trigger",
        _DEFINER,
        """
BEGIN
  DELETE FROM public.fund_custodian_offers o WHERE o.group_id = NEW.id;
  RETURN NULL;
END""",
    )


def _attach_triggers() -> None:
    op.execute(
        "CREATE TRIGGER ledger_transfers_guard BEFORE INSERT OR UPDATE OR DELETE "
        "ON ledger_transfers FOR EACH ROW EXECUTE FUNCTION ledger_transfers_guard()"
    )
    op.execute(
        "CREATE TRIGGER groups_drop_custodian_offer AFTER UPDATE OF custodian_person_id "
        "ON groups FOR EACH ROW WHEN (NEW.custodian_person_id IS NOT NULL "
        "AND NEW.custodian_person_id IS DISTINCT FROM OLD.custodian_person_id) "
        "EXECUTE FUNCTION ledger_drop_custodian_offer()"
    )


# ---------------------------------------------------------------- internal writers
def _create_internal_writers() -> None:
    # The first steps of every write that names no event. Invoker, as the writers of 0010.
    _create_function(
        "ledger_lock_group()",
        "uuid",
        _PATH,
        f"""
DECLARE
  v_group uuid := public.app_current_group_id();
BEGIN
{_READ_COMMITTED}
  IF public.app_current_person_id() IS NULL THEN
    {_NOT_FOUND}
  END IF;
  PERFORM 1 FROM public.groups g WHERE g.id = v_group FOR NO KEY UPDATE;
  -- Again, after the lock: the caller may have left while this waited.
  IF public.app_current_person_id() IS NULL THEN
    {_NOT_FOUND}
  END IF;
  RETURN public.app_current_person_id();
END""",
    )
    # The invariants of the fund, as the journal is now.
    _create_function(
        "ledger_check_fund(p_group_id uuid, p_person_id uuid)",
        "void",
        _PATH,
        f"""
BEGIN
  IF {_cash("p_group_id")} < 0 OR {_free_cash("p_group_id")} < 0
      OR {_held("p_group_id", "p_person_id", "deposit")} < 0 THEN
    {_SHORT}
  END IF;
END""",
    )
    # Fund first. The formula is that of app/ledger/cover.py; the personal debts and payments
    # it reads are written from 0012 on. Callers hold the group lock.
    _create_function(
        "ledger_cover(p_group_id uuid, p_people uuid[], p_actor_person_id uuid, p_event_id uuid)",
        "void",
        _PATH,
        f"""
DECLARE
  v_person uuid;
  v_balance numeric;
  v_deposit numeric;
  v_personal numeric;
  v_paid_net numeric;
  v_due numeric;
  v_cover numeric;
  v_entry uuid;
BEGIN
  FOR v_person IN SELECT DISTINCT w.id FROM unnest(p_people) AS w(id)
      WHERE w.id IS NOT NULL ORDER BY w.id LOOP
    -- A journal line is the change of what the group owes, negated.
    SELECT COALESCE(-sum(l.amount) FILTER (WHERE l.account = 'member'), 0),
        COALESCE(-sum(l.amount) FILTER (WHERE l.account = 'deposit'), 0),
        COALESCE(-sum(l.amount) FILTER (WHERE l.account = 'member' AND t.kind = 'debt'), 0),
        COALESCE(-sum(l.amount) FILTER (WHERE l.account = 'member' AND t.kind = 'payment'), 0)
      INTO v_balance, v_deposit, v_personal, v_paid_net
      FROM public.ledger_lines l
      JOIN public.ledger_entries t ON t.group_id = l.group_id AND t.id = l.entry_id
      WHERE l.group_id = p_group_id AND l.person_id = v_person;
    -- A direct payment counts against personal debts first; what stays unpaid of them
    -- (zero or negative) is never covered.
    v_due := GREATEST(0, -(v_balance - LEAST(0, v_personal + GREATEST(0, v_paid_net))));
    -- A pending refund reserves its part of the deposit.
    v_cover := GREATEST(0,
      LEAST(v_deposit - {_pending("p_group_id", "refund", "v_person")}, v_due));
    IF v_cover > 0 THEN
      INSERT INTO public.ledger_entries (group_id, kind, event_id, actor_person_id)
        VALUES (p_group_id, 'cover', p_event_id, p_actor_person_id)
        RETURNING id INTO v_entry;
      INSERT INTO public.ledger_lines (entry_id, group_id, account, person_id, amount)
        VALUES (v_entry, p_group_id, 'deposit', v_person, v_cover::bigint),
          (v_entry, p_group_id, 'member', v_person, -v_cover::bigint);
    END IF;
  END LOOP;
END""",
    )
    # The entry of a confirmed fund transfer. 0012 adds the payments.
    _create_function(
        "ledger_post_transfer(p_group_id uuid, p_transfer_id uuid, p_actor_person_id uuid)",
        "void",
        _PATH,
        """
DECLARE
  v_transfer public.ledger_transfers%ROWTYPE;
  v_member uuid;
  v_entry uuid;
BEGIN
  SELECT * INTO STRICT v_transfer FROM public.ledger_transfers t
    WHERE t.group_id = p_group_id AND t.id = p_transfer_id
    AND t.status = 'confirmed' AND t.kind <> 'payment';
  v_member := COALESCE(v_transfer.from_person_id, v_transfer.to_person_id);
  INSERT INTO public.ledger_entries (group_id, kind, transfer_id, actor_person_id)
    VALUES (p_group_id, v_transfer.kind, p_transfer_id, p_actor_person_id)
    RETURNING id INTO v_entry;
  -- Debit positive: a deposit brings cash in, a refund and a payout take it out.
  INSERT INTO public.ledger_lines (entry_id, group_id, account, person_id, amount)
    VALUES
      (v_entry, p_group_id, 'fund', NULL,
        CASE v_transfer.kind WHEN 'deposit' THEN v_transfer.amount
          ELSE -v_transfer.amount END),
      (v_entry, p_group_id,
        CASE v_transfer.kind WHEN 'payout' THEN 'member' ELSE 'deposit' END, v_member,
        CASE v_transfer.kind WHEN 'deposit' THEN -v_transfer.amount
          ELSE v_transfer.amount END);
  PERFORM public.ledger_check_fund(p_group_id, v_member);
  IF v_transfer.kind = 'deposit' THEN
    PERFORM public.ledger_cover(p_group_id, ARRAY[v_member], p_actor_person_id, NULL);
  END IF;
END""",
    )


# ---------------------------------------------------------------- transfers
def _decision(name: str, status: str, *, by_creator: bool) -> None:
    """``ledger_confirm_transfer``, ``ledger_reject_transfer`` and
    ``ledger_cancel_transfer``: who may, and from ``pending`` only. A repeat by the same
    person succeeds and changes nothing."""
    if by_creator:
        who = f"""  IF v_transfer.created_by_person_id <> v_me THEN
    {_refuse("only the creator cancels", "opendong_transfer_not_creator")}
  END IF;"""
        role = ""
    else:
        who = f"""  IF v_me IS DISTINCT FROM (CASE v_transfer.kind
      WHEN 'deposit' THEN v_transfer.custodian_person_id
      ELSE v_transfer.to_person_id END) THEN
    {_NOT_CONFIRMER}
  END IF;"""
        # The recorded custodian decides a deposit only while they still hold the fund.
        role = f"""  IF v_transfer.kind = 'deposit'
      AND v_me IS DISTINCT FROM {_custodian("v_group")} THEN
    {_NOT_CONFIRMER}
  END IF;"""
    if status == "confirmed":
        after = """  PERFORM public.ledger_post_transfer(v_group, p_transfer_id, v_me);"""
    else:
        # What a pending refund reserved is free again.
        after = """  IF v_transfer.kind = 'refund' THEN
    PERFORM public.ledger_cover(v_group, ARRAY[v_transfer.to_person_id], v_me, NULL);
  END IF;"""
    _create_function(
        f"{name}(p_transfer_id uuid)",
        "void",
        _DEFINER,
        f"""
DECLARE
  v_group uuid := public.app_current_group_id();
  v_me uuid;
  v_transfer public.ledger_transfers%ROWTYPE;
BEGIN
  v_me := public.ledger_lock_group();
  SELECT * INTO v_transfer FROM public.ledger_transfers t
    WHERE t.group_id = v_group AND t.id = p_transfer_id;
  -- Who may not read a transfer learns nothing about it (the select policy says the same).
  IF NOT FOUND OR NOT (v_me IS NOT DISTINCT FROM v_transfer.from_person_id
      OR v_me IS NOT DISTINCT FROM v_transfer.to_person_id
      OR v_me IS NOT DISTINCT FROM v_transfer.custodian_person_id
      OR (v_transfer.kind <> 'payment'
        AND v_me IS NOT DISTINCT FROM {_custodian("v_group")})) THEN
    {_NOT_FOUND}
  END IF;
  IF v_transfer.kind = 'payment' THEN
    {_refuse("payments come later", "opendong_transfer_party")}
  END IF;
{who}
  IF v_transfer.status = '{status}' THEN
    RETURN;
  END IF;
  IF v_transfer.status <> 'pending' THEN
    {_NOT_PENDING}
  END IF;
{role}
  UPDATE public.ledger_transfers t SET status = '{status}'
    WHERE t.group_id = v_group AND t.id = p_transfer_id;
{after}
END""",
    )


def _create_transfer_writers() -> None:
    _create_function(
        "ledger_create_transfer(p_id uuid, p_kind text, p_from_person_id uuid, "
        "p_to_person_id uuid, p_amount bigint, p_note text, p_create_hash bytea)",
        # true: recorded now; false: an exact replay, nothing written.
        "boolean",
        _DEFINER,
        f"""
DECLARE
  v_group uuid := public.app_current_group_id();
  v_me uuid;
  v_custodian uuid;
  v_member uuid;
  v_confirmer uuid;
  v_at_once boolean;
BEGIN
  v_me := public.ledger_lock_group();
  -- A replay first: what it recorded may have used up what the checks below ask for.
  IF EXISTS (SELECT 1 FROM public.ledger_transfers t
      WHERE t.group_id = v_group AND t.id = p_id) THEN
    IF EXISTS (SELECT 1 FROM public.ledger_transfers t
        WHERE t.group_id = v_group AND t.id = p_id
        AND t.created_by_person_id = v_me AND t.create_hash = p_create_hash) THEN
      RETURN false;
    END IF;
    {_refuse("the id is in use", "opendong_transfer_id_conflict")}
  END IF;
  -- The request names the member alone: the fund side is always the current custodian.
  IF p_kind IS NULL OR p_kind NOT IN ('deposit', 'refund', 'payout')
      OR (p_kind = 'deposit') <> (p_from_person_id IS NOT NULL)
      OR (p_kind <> 'deposit') <> (p_to_person_id IS NOT NULL) THEN
    {_refuse("wrong sides for the kind", "opendong_transfer_party")}
  END IF;
  v_member := COALESCE(p_from_person_id, p_to_person_id);
  v_custodian := {_custodian("v_group")};
  IF v_custodian IS NULL OR NOT {_active("v_group", "v_custodian")} THEN
    {_refuse("nobody holds the fund", "opendong_no_custodian")}
  END IF;
  IF p_kind <> 'deposit' AND v_me <> v_custodian THEN
    {_refuse("only the custodian pays out", "opendong_transfer_not_custodian")}
  END IF;
  IF v_me <> v_member AND v_me <> v_custodian THEN
    {_refuse("the caller is not a side", "opendong_transfer_party")}
  END IF;
  -- A member with an account, active or not; never a dependent or another group's person.
  IF NOT EXISTS (SELECT 1 FROM public.group_people p WHERE p.group_id = v_group
      AND p.id = v_member AND p.kind = 'member' AND p.user_id IS NOT NULL) THEN
    {_refuse("not an eligible member", "opendong_transfer_party")}
  END IF;
  v_confirmer := CASE p_kind WHEN 'deposit' THEN v_custodian ELSE v_member END;
  -- A side that is gone can confirm nothing: what the active side records stands.
  v_at_once := v_me = v_confirmer OR NOT {_active("v_group", "v_member")};
  -- Reservations: pending refunds hold deposit, pending payouts credit and free cash.
  IF p_kind = 'refund' AND p_amount > {_held("v_group", "v_member", "deposit")}
      - {_pending("v_group", "refund", "v_member")} THEN
    {_SHORT}
  END IF;
  IF p_kind = 'payout' AND (p_amount > {_held("v_group", "v_member", "member")}
        - {_pending("v_group", "payout", "v_member")}
      OR p_amount > {_free_cash("v_group")} - {_pending("v_group", "payout")}) THEN
    {_SHORT}
  END IF;
  -- 0012 counts the pending debts of the creator here too.
  IF NOT v_at_once AND (SELECT count(*) FROM public.ledger_transfers t
      WHERE t.group_id = v_group AND t.created_by_person_id = v_me
      AND t.status = 'pending') >= {MAX_PENDING_PER_CREATOR} THEN
    {_refuse("too many pending items", "opendong_pending_limit")}
  END IF;
  INSERT INTO public.ledger_transfers (id, group_id, kind, from_person_id, to_person_id,
      custodian_person_id, amount, note, status, created_by_person_id, create_hash)
    VALUES (p_id, v_group, p_kind, p_from_person_id, p_to_person_id, v_custodian,
      p_amount, p_note, CASE WHEN v_at_once THEN 'confirmed' ELSE 'pending' END, v_me,
      p_create_hash);
  IF v_at_once THEN
    PERFORM public.ledger_post_transfer(v_group, p_id, v_me);
  END IF;
  RETURN true;
END""",
    )
    _decision("ledger_confirm_transfer", "confirmed", by_creator=False)
    _decision("ledger_reject_transfer", "rejected", by_creator=False)
    _decision("ledger_cancel_transfer", "cancelled", by_creator=True)


# ---------------------------------------------------------------- posting and reopen
_OPEN_LIMIT = 500  # as in 0010


def _unreversed_of_event(kinds: str) -> str:
    """The entries of these kinds of the event that no other entry reverses."""
    return f"""SELECT t.id FROM public.ledger_entries t
      WHERE t.group_id = v_group AND t.event_id = p_event_id AND t.kind {kinds}
      AND NOT EXISTS (SELECT 1 FROM public.ledger_entries r WHERE r.reverses_entry_id = t.id)"""


def _replace_function(signature: str, body: str) -> None:
    """Keeps the owner and the privileges."""
    op.execute(
        f"CREATE OR REPLACE FUNCTION public.{signature} RETURNS void "
        f"LANGUAGE plpgsql {_DEFINER} AS $$ {body} $$"
    )


def _replace_post(*, fund: bool) -> None:
    """``ledger_post_event()``: with ``fund`` the body of 0011, else that of 0010, to the
    character."""
    declare = "\n  v_entry uuid;" if fund else ""
    write = "public.ledger_write_event(v_group, p_event_id, v_me, p_charges, p_guest_dues);"
    post = f"  PERFORM {write}"
    if fund:
        # Fund first, for every person of the entry; the cover records the event.
        post = f"""  v_entry := {write}
  IF v_entry IS NOT NULL THEN
    PERFORM public.ledger_cover(v_group, ARRAY(SELECT l.person_id FROM public.ledger_lines l
      WHERE l.entry_id = v_entry), v_me, p_event_id);
  END IF;"""
    _replace_function(
        "ledger_post_event(p_event_id uuid, p_charges jsonb, p_guest_dues jsonb)",
        f"""
DECLARE
  v_group uuid := public.app_current_group_id();
  v_me uuid;{declare}
BEGIN
  v_me := public.ledger_lock_event(p_event_id);
  IF NOT EXISTS (SELECT 1 FROM public.events e
      JOIN public.group_people p ON p.group_id = e.group_id AND p.id = v_me
      WHERE e.group_id = v_group AND e.id = p_event_id
      AND (e.organizer_person_id = v_me OR p.role = 'admin')) THEN
    RAISE EXCEPTION 'only the organizer or an admin posts an event'
      {_check("opendong_ledger_not_manager")};
  END IF;
{post}
END""",
    )


# The fund condition, after everything else: a cover step may have taken a new deposit of
# someone who owes again. Free cash is cash minus all deposits, so a result of at least zero,
# with pending payouts never negative, also says that cash covers the restored deposits.
_FUND_LAST = f"""
  PERFORM public.ledger_cover(v_group, ARRAY(SELECT l.person_id FROM public.ledger_lines l
    WHERE l.entry_id = ANY(v_entries)), v_me, NULL);
  IF {_free_cash("v_group")} - {_pending("v_group", "payout")} < 0 THEN
    {_SHORT}
  END IF;"""


def _replace_reopen(*, fund: bool) -> None:
    """``ledger_reopen_event()``: with ``fund`` the body of 0011, else that of 0010, to the
    character."""
    # With the fund, also the cover made at this finalize; later cover records no event.
    entries = _unreversed_of_event("IN ('event', 'cover')" if fund else "= 'event'")
    kind = "'event_reversal'"
    if fund:
        kind = """(SELECT CASE t.kind WHEN 'cover' THEN 'cover_reversal'
      ELSE 'event_reversal' END FROM public.ledger_entries t WHERE t.id = v_entry)"""
    last = _FUND_LAST if fund else ""
    _replace_function(
        "ledger_reopen_event(p_event_id uuid)",
        f"""
DECLARE
  v_group uuid := public.app_current_group_id();
  v_me uuid;
  v_event public.events%ROWTYPE;
  v_entries uuid[];
  v_people uuid[];
  v_entry uuid;
BEGIN
  v_me := public.ledger_lock_event(p_event_id);
  SELECT * INTO v_event FROM public.events e
    WHERE e.group_id = v_group AND e.id = p_event_id;
  IF v_event.organizer_person_id <> v_me AND NOT EXISTS (SELECT 1 FROM public.group_people p
      WHERE p.group_id = v_group AND p.id = v_me AND p.role = 'admin') THEN
    RAISE EXCEPTION 'only the organizer or an admin reopens an event'
      {_check("opendong_ledger_not_manager")};
  END IF;
  IF v_event.status <> 'finalized' THEN
    RAISE EXCEPTION 'only a finalized event is reopened'
      {_check("opendong_reopen_not_finalized")};
  END IF;
  -- The entries this reopen reverses.
  v_entries := ARRAY({entries});
  v_people := ARRAY(SELECT DISTINCT w.id FROM (
      SELECT v_event.organizer_person_id AS id
      UNION ALL SELECT a.person_id FROM public.event_attendees a WHERE a.event_id = p_event_id
      UNION ALL SELECT a.bearer_override_person_id FROM public.event_attendees a
        WHERE a.event_id = p_event_id
      UNION ALL SELECT g.sponsor_person_id FROM public.event_guests g
        WHERE g.event_id = p_event_id
      UNION ALL SELECT l.person_id FROM public.ledger_lines l
        WHERE l.entry_id = ANY(v_entries)) w
    WHERE w.id IS NOT NULL);
  -- The lock: a leave or a deletion either waits for this transaction and then sees a
  -- scheduled event, or it came first and the next statement sees it. No lock on users.
  PERFORM 1 FROM public.group_people p
    WHERE p.group_id = v_group AND p.id = ANY(v_people) ORDER BY p.id FOR SHARE;
  IF EXISTS (SELECT 1 FROM unnest(v_people) AS w(id)
      WHERE NOT EXISTS (SELECT 1 FROM public.group_people p
        LEFT JOIN public.users u ON u.id = p.user_id
        WHERE p.group_id = v_group AND p.id = w.id AND p.left_at IS NULL
        AND u.deleted_at IS NULL)) THEN
    RAISE EXCEPTION 'someone of the event is no longer in the group'
      {_check("opendong_reopen_member_left")};
  END IF;
  IF EXISTS (SELECT 1 FROM public.event_guest_dues d
      WHERE d.group_id = v_group AND d.event_id = p_event_id
      AND d.received_at IS NOT NULL) THEN
    RAISE EXCEPTION 'a guest due is marked received'
      {_check("opendong_reopen_due_received")};
  END IF;
  IF (SELECT g.open_events FROM public.groups g WHERE g.id = v_group)
      >= {_OPEN_LIMIT} THEN
    RAISE EXCEPTION 'too many open events' {_check("opendong_reopen_limit")};
  END IF;
  FOREACH v_entry IN ARRAY v_entries LOOP
    PERFORM public.ledger_reverse_entry(v_entry, {kind}, v_me);
  END LOOP;
  DELETE FROM public.event_guest_dues d
    WHERE d.group_id = v_group AND d.event_id = p_event_id;
  -- The status first: the child guard refuses attendance updates while finalized.
  UPDATE public.events e
    SET status = 'scheduled', finalized_at = NULL, updated_at = now()
    WHERE e.group_id = v_group AND e.id = p_event_id;
  UPDATE public.event_attendees a
    SET weight_permille_snapshot = NULL, bearer_person_id_snapshot = NULL
    WHERE a.group_id = v_group AND a.event_id = p_event_id;{last}
END""",
    )


# ---------------------------------------------------------------- the custodian offer
def _is_admin(group: str, person: str) -> str:
    return f"""EXISTS (SELECT 1 FROM public.group_people p
      WHERE p.group_id = {group} AND p.id = {person} AND p.role = 'admin')"""


def _create_offer_writers() -> None:
    not_admin = _refuse("only an admin offers the fund", "opendong_offer_not_admin")
    pending = _refuse("a fund transfer is pending", "opendong_offer_pending")
    _create_function(
        "ledger_offer_custodian(p_person_id uuid)",
        "void",
        _DEFINER,
        f"""
DECLARE
  v_group uuid := public.app_current_group_id();
  v_me uuid;
BEGIN
  v_me := public.ledger_lock_group();
  IF NOT {_is_admin("v_group", "v_me")} THEN
    {not_admin}
  END IF;
  IF NOT {_active("v_group", "p_person_id")}
      OR p_person_id IS NOT DISTINCT FROM {_custodian("v_group")} THEN
    {_refuse("not a member who can take the fund", "opendong_transfer_party")}
  END IF;
  -- Without cash an admin sets the custodian directly.
  IF {_cash("v_group")} = 0 THEN
    {_refuse("the fund is empty", "opendong_offer_no_cash")}
  END IF;
  IF {_pending_fund("v_group")} THEN
    {pending}
  END IF;
  INSERT INTO public.fund_custodian_offers (group_id, offered_person_id)
    VALUES (v_group, p_person_id)
    ON CONFLICT (group_id) DO UPDATE
    SET offered_person_id = EXCLUDED.offered_person_id, created_at = now();
END""",
    )
    _create_function(
        "ledger_withdraw_custodian_offer()",
        "void",
        _DEFINER,
        f"""
DECLARE
  v_group uuid := public.app_current_group_id();
  v_me uuid;
BEGIN
  v_me := public.ledger_lock_group();
  IF NOT {_is_admin("v_group", "v_me")} AND NOT EXISTS (
      SELECT 1 FROM public.fund_custodian_offers o
      WHERE o.group_id = v_group AND o.offered_person_id = v_me) THEN
    {not_admin}
  END IF;
  DELETE FROM public.fund_custodian_offers o WHERE o.group_id = v_group;
END""",
    )
    _create_function(
        "ledger_accept_custodian_offer()",
        "void",
        _DEFINER,
        f"""
DECLARE
  v_group uuid := public.app_current_group_id();
  v_me uuid;
  v_offered uuid;
BEGIN
  v_me := public.ledger_lock_group();
  SELECT o.offered_person_id INTO v_offered FROM public.fund_custodian_offers o
    WHERE o.group_id = v_group;
  IF NOT FOUND THEN
    {_NOT_FOUND}
  END IF;
  IF v_offered <> v_me THEN
    {_refuse("the offer is for someone else", "opendong_offer_not_offered")}
  END IF;
  IF {_pending_fund("v_group")} THEN
    {pending}
  END IF;
  -- The one change of the custodian that runs as the owner while the fund holds cash.
  UPDATE public.groups g SET custodian_person_id = v_me WHERE g.id = v_group;
  DELETE FROM public.fund_custodian_offers o WHERE o.group_id = v_group;
END""",
    )


# ---------------------------------------------------------------- the custodian guard
# The columns of group_people up to 0010. 0011 narrows the table grant of 0004 to them, so
# that only the owner writes ledger_released_at.
_PEOPLE_COLUMNS = (
    "id, group_id, kind, user_id, display_name, role, weight_permille, bearer_person_id, "
    "guardian_person_id, joined_at, left_at"
)
# What the application changes. Never who the person is: the guards above rely on it.
_PEOPLE_UPDATE_COLUMNS = (
    "display_name, role, weight_permille, bearer_person_id, guardian_person_id, left_at"
)


def _create_deletion_guards() -> None:
    # Definer: an invoker would see only the caller's own journal lines, and so no cash.
    # Every change of a transaction is queued and judged by itself, with the facts of the
    # commit. Which statements are queued at all is the WHEN clause of the trigger.
    _create_function(
        "ledger_custodian_guard()",
        "trigger",
        _DEFINER,
        f"""
BEGIN
{_READ_COMMITTED}
  -- The account deletion of the old custodian clears the role: the fund stays in the
  -- journal. Only this transaction's deletion counts, and it names no successor.
  IF NEW.custodian_person_id IS NULL AND EXISTS (SELECT 1 FROM public.group_people p
      JOIN public.users u ON u.id = p.user_id
      WHERE p.group_id = NEW.id AND p.id = OLD.custodian_person_id
      AND u.deleted_at = now()) THEN
    RETURN NULL;
  END IF;
  IF {_cash("NEW.id")} <> 0 THEN
    {_refuse("the custodian holds cash", "opendong_custodian_has_cash")}
  END IF;
  IF {_pending_fund("NEW.id")} THEN
    {_refuse("a fund transfer is pending", "opendong_custodian_pending")}
  END IF;
  IF NEW.custodian_person_id IS NOT NULL
      AND NOT {_active("NEW.id", "NEW.custodian_person_id")} THEN
    {_refuse("not a member who can take the fund", "opendong_transfer_party")}
  END IF;
  RETURN NULL;
END""",
    )
    # The two rules above trust a deletion, so the application cannot take one back.
    _create_function(
        "users_deletion_final()",
        "trigger",
        _PATH,
        """
BEGIN
  IF current_user = 'opendong_app' THEN
    RAISE EXCEPTION 'a deleted account stays deleted';
  END IF;
  RETURN NEW;
END""",
    )
    # The release takes effect only together with the deletion of the account. deleted_at is
    # the time of this transaction, so an earlier or a later deletion does not count.
    _create_function(
        "ledger_release_guard()",
        "trigger",
        _DEFINER,
        f"""
BEGIN
{_READ_COMMITTED}
  IF NOT EXISTS (SELECT 1 FROM public.users u
      WHERE u.id = NEW.user_id AND u.deleted_at = now()) THEN
    {_refuse("released without an account deletion", "opendong_release_without_deletion")}
  END IF;
  RETURN NULL;
END""",
    )
    # The caller is the active member of the bound group; there is no argument.
    mine = """t.group_id = v_group AND t.status = 'pending'
      AND (v_me IS NOT DISTINCT FROM t.from_person_id
        OR v_me IS NOT DISTINCT FROM t.to_person_id
        OR v_me IS NOT DISTINCT FROM t.custodian_person_id
        OR t.created_by_person_id = v_me)"""
    # 0012 replaces this body: it also cancels the pending debts.
    _create_function(
        "ledger_release_deleted_member()",
        "void",
        _DEFINER,
        f"""
DECLARE
  v_group uuid := public.app_current_group_id();
  v_me uuid;
  v_refunded uuid[];
BEGIN
  v_me := public.ledger_lock_group();
  -- Always, also with nothing to cancel: it queues ledger_release_guard().
  UPDATE public.group_people p SET ledger_released_at = now()
    WHERE p.group_id = v_group AND p.id = v_me;
  v_refunded := ARRAY(SELECT t.to_person_id FROM public.ledger_transfers t
    WHERE {mine} AND t.kind = 'refund');
  UPDATE public.ledger_transfers t SET status = 'cancelled' WHERE {mine};
  DELETE FROM public.fund_custodian_offers o
    WHERE o.group_id = v_group AND o.offered_person_id = v_me;
  PERFORM public.ledger_cover(v_group, v_refunded, v_me, NULL);
END""",
    )
    # What the custodian alone sees: totals and deposits, no movement and no event.
    op.execute(
        "CREATE FUNCTION public.app_fund_overview() "
        "RETURNS TABLE (cash bigint, free_cash bigint, deposits jsonb) "
        f"LANGUAGE sql STABLE {_DEFINER} AS $$ "
        f"SELECT {_cash('g.id')}::bigint, {_free_cash('g.id')}::bigint, "
        "(SELECT COALESCE(jsonb_agg(jsonb_build_object('person_id', d.person_id, "
        "'deposit', d.deposit) ORDER BY d.person_id), '[]'::jsonb) "
        "FROM (SELECT l.person_id, -sum(l.amount) AS deposit FROM public.ledger_lines l "
        "WHERE l.group_id = g.id AND l.account = 'deposit' "
        "GROUP BY l.person_id HAVING sum(l.amount) <> 0) d) "
        "FROM public.groups g WHERE g.id = public.app_current_group_id() "
        "AND g.custodian_person_id = public.app_current_person_id() $$"
    )


def _attach_deletion_guards() -> None:
    op.execute(
        "CREATE TRIGGER users_deletion_final BEFORE UPDATE ON users FOR EACH ROW "
        "WHEN (OLD.deleted_at IS NOT NULL AND NEW.deleted_at IS DISTINCT FROM OLD.deleted_at) "
        "EXECUTE FUNCTION users_deletion_final()"
    )
    # PostgreSQL evaluates the WHEN of a deferred trigger at the UPDATE, so current_user is
    # that of the statement: only the owner (ledger_accept_custodian_offer) is not judged.
    # No column list: a change by any means is a change.
    op.execute(
        "CREATE CONSTRAINT TRIGGER groups_custodian_guard AFTER UPDATE ON groups "
        "DEFERRABLE INITIALLY DEFERRED FOR EACH ROW WHEN "
        "(NEW.custodian_person_id IS DISTINCT FROM OLD.custodian_person_id "
        "AND current_user <> 'opendong_owner') EXECUTE FUNCTION ledger_custodian_guard()"
    )
    op.execute(
        "CREATE CONSTRAINT TRIGGER group_people_release_guard AFTER UPDATE ON group_people "
        "DEFERRABLE INITIALLY DEFERRED FOR EACH ROW WHEN "
        "(NEW.ledger_released_at IS DISTINCT FROM OLD.ledger_released_at) "
        "EXECUTE FUNCTION ledger_release_guard()"
    )


def _narrow_people_grants() -> None:
    op.execute("ALTER TABLE group_people ADD COLUMN ledger_released_at timestamptz")
    op.execute("REVOKE INSERT, UPDATE ON group_people FROM opendong_app")
    op.execute(
        f"GRANT INSERT ({_PEOPLE_COLUMNS}), UPDATE ({_PEOPLE_UPDATE_COLUMNS}) "
        "ON group_people TO opendong_app"
    )


def _restore_people_grants() -> None:
    op.execute(
        f"REVOKE INSERT ({_PEOPLE_COLUMNS}), UPDATE ({_PEOPLE_COLUMNS}) "
        "ON group_people FROM opendong_app"
    )
    op.execute("GRANT INSERT, UPDATE ON group_people TO opendong_app")
    op.execute("ALTER TABLE group_people DROP COLUMN ledger_released_at")


# ---------------------------------------------------------------- policies and grants
def _create_policies() -> None:
    member = "group_id = app_current_group_id() AND (SELECT app_is_group_member())"
    me = "(SELECT app_current_person_id())"
    # The current custodian also reads the fund kinds recorded under earlier custodians; a
    # former custodian keeps those recorded under their own name.
    custodian = "(SELECT g.custodian_person_id FROM groups g WHERE g.id = app_current_group_id())"
    policies = {
        "ledger_transfers": f"{member} AND (from_person_id = {me} OR to_person_id = {me} "
        f"OR custodian_person_id = {me} OR (kind <> 'payment' AND {me} = {custodian}))",
        "fund_custodian_offers": member,
    }
    for table, visible in policies.items():
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY {table}_owner ON {table} TO opendong_owner "
            "USING (true) WITH CHECK (true)"
        )
        op.execute(
            f"CREATE POLICY {table}_select ON {table} FOR SELECT TO opendong_app USING ({visible})"
        )
        # Read only: every write goes through a definer function.
        op.execute(f"GRANT SELECT ON {table} TO opendong_app")


def upgrade() -> None:
    _create_tables()
    _create_triggers_of_the_tables()
    _create_internal_writers()
    _create_transfer_writers()
    _create_offer_writers()
    _narrow_people_grants()
    _create_deletion_guards()
    # A trigger fires without EXECUTE; the internal writers are for the owner alone.
    for signature, for_app in NEW_FUNCTIONS:
        op.execute(f"REVOKE ALL ON FUNCTION public.{signature} FROM PUBLIC")
        if for_app:
            op.execute(f"GRANT EXECUTE ON FUNCTION public.{signature} TO opendong_app")
    _attach_triggers()
    _attach_deletion_guards()
    _create_policies()
    _replace_post(fund=True)
    _replace_reopen(fund=True)


_REFUSE_WITH_FUND = """
DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM public.ledger_transfers)
      OR EXISTS (SELECT 1 FROM public.fund_custodian_offers)
      OR EXISTS (SELECT 1 FROM public.ledger_entries
        WHERE kind IN ('cover', 'cover_reversal')) THEN
    RAISE EXCEPTION 'cannot downgrade 0011_fund: the fund is in use. '
      'Transfers, offers or fund cover would be lost. Nothing was changed.';
  END IF;
END $$"""


def downgrade() -> None:
    # Nothing may be recorded between the check and the end of the transaction.
    op.execute(
        "LOCK TABLE groups, group_people, users, ledger_entries, ledger_transfers, "
        "fund_custodian_offers IN ACCESS EXCLUSIVE MODE"
    )
    op.execute(_REFUSE_WITH_FUND)
    _replace_post(fund=False)
    _replace_reopen(fund=False)
    op.execute("DROP TRIGGER groups_drop_custodian_offer ON groups")
    op.execute("DROP TRIGGER groups_custodian_guard ON groups")
    op.execute("DROP TRIGGER group_people_release_guard ON group_people")
    op.execute("DROP TRIGGER users_deletion_final ON users")
    _restore_people_grants()
    op.execute("ALTER TABLE ledger_entries DROP CONSTRAINT ledger_entries_transfer")
    # With the tables go their policies, which are the last to use the functions they call.
    op.execute(f"DROP TABLE {', '.join(TABLES)}")
    for signature, _ in NEW_FUNCTIONS:
        op.execute(f"DROP FUNCTION public.{signature}")
