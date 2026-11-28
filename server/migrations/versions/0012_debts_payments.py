"""Personal debts and member payments.

Design: docs/adr/0007-ledger-fund-settlement.md. Run as ``opendong_owner``. Settlement access
(0013) comes later.

- ``ledger_debts`` with forced RLS: only the debtor and the creditor read a debt, and the
  application role may only read. A decided debt is final for every role.
- Debts have the write door of 0011: ``ledger_create_debt``, ``ledger_accept_debt``,
  ``ledger_reject_debt`` and ``ledger_cancel_debt``. ``ledger_post_debt`` is internal.
- The functions of 0011 are replaced to add the ``payment`` kind: posting, create and the three
  decisions. The limit of pending items of a creator counts transfers and debts together.
  ``ledger_release_deleted_member`` also cancels the pending debts.
- Neither a payment nor a debt runs the cover step: "Fund first" lists a finalize, a confirmed
  deposit and a dropped refund. ``ledger_cover`` of 0011 reads both kinds already.

The downgrade refuses, and changes nothing, while a debt, a payment or a ``debt`` or
``payment`` entry exists. Otherwise it restores the functions of 0011 to the character and
drops what this migration added.

Revision ID: 0012_debts_payments
Revises: 0011_fund
"""

# ruff: noqa: S608 - every statement is built only from the constants of this file.

from alembic import op

revision = "0012_debts_payments"
down_revision = "0011_fund"
branch_labels = None
depends_on = None

# (signature, executable by the application)
NEW_FUNCTIONS = (
    ("ledger_debts_guard()", False),
    ("ledger_post_debt(uuid, uuid, uuid)", False),
    ("ledger_create_debt(uuid, uuid, uuid, bigint, text, bytea)", True),
    ("ledger_accept_debt(uuid)", True),
    ("ledger_reject_debt(uuid)", True),
    ("ledger_cancel_debt(uuid)", True),
)

_PATH = "SET search_path = pg_catalog, public, pg_temp"
_DEFINER = f"SECURITY DEFINER {_PATH}"

MAX_AMOUNT = 1_000_000_000_000
MAX_NOTE = 120
MAX_PENDING_PER_CREATOR = 50


def _check(name: str) -> str:
    """The ``USING`` of a named check violation; app/errors.py maps the name to an API error."""
    return f"USING ERRCODE = 'check_violation', CONSTRAINT = '{name}'"


def _refuse(message: str, name: str) -> str:
    return f"RAISE EXCEPTION '{message}' {_check(name)};"


# As in 0011: the replaced functions keep these texts.
_NOT_FOUND = _refuse("not found", "opendong_ledger_not_found")
_NOT_PENDING = _refuse("the transfer is decided already", "opendong_transfer_not_pending")
_NOT_CONFIRMER = _refuse("only the confirmer decides", "opendong_transfer_not_confirmer")
_SHORT = _refuse("the fund does not hold that much", "opendong_fund_insufficient")


# ---------------------------------------------------------------- journal sums, as in 0011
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


def _too_many_pending() -> str:
    """Pending transfers and debts of one creator count together."""
    counts = " + ".join(
        f"""(SELECT count(*) FROM public.{table} t
      WHERE t.group_id = v_group AND t.created_by_person_id = v_me
      AND t.status = 'pending')"""
        for table in ("ledger_transfers", "ledger_debts")
    )
    return f"""{counts} >= {MAX_PENDING_PER_CREATOR}"""


def _function(
    verb: str, signature: str, returns: str, options: str, body: str, language: str = "plpgsql"
) -> None:
    """``verb`` is CREATE or CREATE OR REPLACE; a replace keeps the owner and the privileges."""
    op.execute(
        f"{verb} FUNCTION public.{signature} RETURNS {returns} "
        f"LANGUAGE {language} {options} AS $$ {body} $$"
    )


# ---------------------------------------------------------------- the table
def _create_table() -> None:
    person = "FOREIGN KEY (group_id, {0}) REFERENCES group_people (group_id, id)"
    op.execute(
        "CREATE TABLE ledger_debts ("
        "id uuid NOT NULL, "
        "group_id uuid NOT NULL REFERENCES groups (id), "
        "debtor_person_id uuid NOT NULL, "
        "creditor_person_id uuid NOT NULL, "
        "amount bigint NOT NULL "
        f"CONSTRAINT ledger_debts_amount CHECK (amount BETWEEN 1 AND {MAX_AMOUNT}), "
        "note text CONSTRAINT ledger_debts_note "
        f"CHECK (char_length(note) BETWEEN 1 AND {MAX_NOTE}), "
        # An accepted debt is 'confirmed', as the contract names it.
        "status text NOT NULL "
        "CHECK (status IN ('pending', 'confirmed', 'rejected', 'cancelled')), "
        "created_by_person_id uuid NOT NULL, "
        "create_hash bytea NOT NULL CHECK (octet_length(create_hash) = 32), "
        "created_at timestamptz NOT NULL DEFAULT now(), "
        "decided_at timestamptz, "
        "PRIMARY KEY (group_id, id), "
        f"CONSTRAINT ledger_debts_debtor {person.format('debtor_person_id')}, "
        f"CONSTRAINT ledger_debts_creditor {person.format('creditor_person_id')}, "
        f"CONSTRAINT ledger_debts_creator {person.format('created_by_person_id')}, "
        "CONSTRAINT ledger_debts_sides CHECK (debtor_person_id <> creditor_person_id "
        "AND created_by_person_id IN (debtor_person_id, creditor_person_id)), "
        "CONSTRAINT ledger_debts_decided CHECK "
        "((status = 'pending') = (decided_at IS NULL)))"
    )
    op.execute(
        "CREATE INDEX ledger_debts_pending ON ledger_debts "
        "(group_id, created_by_person_id) WHERE status = 'pending'"
    )
    op.execute(
        "ALTER TABLE ledger_entries ADD CONSTRAINT ledger_entries_debt "
        "FOREIGN KEY (group_id, debt_id) REFERENCES ledger_debts (group_id, id)"
    )
    _function(
        "CREATE",
        "ledger_debts_guard()",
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
  {_refuse("a debt is only decided, once", "opendong_debt_final")}
END""",
    )


def _create_policies() -> None:
    me = "(SELECT app_current_person_id())"
    visible = (
        "group_id = app_current_group_id() AND (SELECT app_is_group_member()) "
        f"AND (debtor_person_id = {me} OR creditor_person_id = {me})"
    )
    op.execute("ALTER TABLE ledger_debts ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE ledger_debts FORCE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY ledger_debts_owner ON ledger_debts TO opendong_owner "
        "USING (true) WITH CHECK (true)"
    )
    op.execute(
        "CREATE POLICY ledger_debts_select ON ledger_debts FOR SELECT TO opendong_app "
        f"USING ({visible})"
    )
    # Read only: every write goes through a definer function.
    op.execute("GRANT SELECT ON ledger_debts TO opendong_app")


# ---------------------------------------------------------------- debts
def _debt_decision(name: str, status: str, *, by_creditor: bool) -> None:
    """The debtor accepts or rejects, the creditor cancels, from ``pending`` only. A repeat by
    the same person succeeds and changes nothing."""
    if by_creditor:
        column = "creditor_person_id"
        wrong = _refuse("only the creditor cancels", "opendong_debt_not_creditor")
    else:
        column = "debtor_person_id"
        wrong = _refuse("only the debtor decides", "opendong_debt_not_debtor")
    after = ""
    if status == "confirmed":
        after = "\n  PERFORM public.ledger_post_debt(v_group, p_debt_id, v_me);"
    _function(
        "CREATE",
        f"{name}(p_debt_id uuid)",
        "void",
        _DEFINER,
        f"""
DECLARE
  v_group uuid := public.app_current_group_id();
  v_me uuid;
  v_debt public.ledger_debts%ROWTYPE;
BEGIN
  v_me := public.ledger_lock_group();
  SELECT * INTO v_debt FROM public.ledger_debts d
    WHERE d.group_id = v_group AND d.id = p_debt_id;
  -- Who may not read a debt learns nothing about it (the select policy says the same).
  IF NOT FOUND OR (v_me <> v_debt.debtor_person_id
      AND v_me <> v_debt.creditor_person_id) THEN
    {_NOT_FOUND}
  END IF;
  IF v_me <> v_debt.{column} THEN
    {wrong}
  END IF;
  IF v_debt.status = '{status}' THEN
    RETURN;
  END IF;
  IF v_debt.status <> 'pending' THEN
    {_refuse("the debt is decided already", "opendong_debt_not_pending")}
  END IF;
  UPDATE public.ledger_debts d SET status = '{status}'
    WHERE d.group_id = v_group AND d.id = p_debt_id;{after}
END""",
    )


def _create_debt_writers() -> None:
    # The entry of an accepted debt: debit the debtor, credit the creditor. No fund account,
    # and the sum of the balances stays, so no invariant of the fund changes.
    _function(
        "CREATE",
        "ledger_post_debt(p_group_id uuid, p_debt_id uuid, p_actor_person_id uuid)",
        "void",
        _PATH,
        """
DECLARE
  v_debt public.ledger_debts%ROWTYPE;
  v_entry uuid;
BEGIN
  SELECT * INTO STRICT v_debt FROM public.ledger_debts d
    WHERE d.group_id = p_group_id AND d.id = p_debt_id AND d.status = 'confirmed';
  INSERT INTO public.ledger_entries (group_id, kind, debt_id, actor_person_id)
    VALUES (p_group_id, 'debt', p_debt_id, p_actor_person_id)
    RETURNING id INTO v_entry;
  INSERT INTO public.ledger_lines (entry_id, group_id, account, person_id, amount)
    VALUES (v_entry, p_group_id, 'member', v_debt.debtor_person_id, v_debt.amount),
      (v_entry, p_group_id, 'member', v_debt.creditor_person_id, -v_debt.amount);
END""",
    )
    _function(
        "CREATE",
        "ledger_create_debt(p_id uuid, p_debtor_person_id uuid, p_creditor_person_id uuid, "
        "p_amount bigint, p_note text, p_create_hash bytea)",
        # true: recorded now; false: an exact replay, nothing written.
        "boolean",
        _DEFINER,
        f"""
DECLARE
  v_group uuid := public.app_current_group_id();
  v_me uuid;
  v_at_once boolean;
BEGIN
  v_me := public.ledger_lock_group();
  -- A replay first: it stands also when a side has gone since.
  IF EXISTS (SELECT 1 FROM public.ledger_debts d
      WHERE d.group_id = v_group AND d.id = p_id) THEN
    IF EXISTS (SELECT 1 FROM public.ledger_debts d
        WHERE d.group_id = v_group AND d.id = p_id
        AND d.created_by_person_id = v_me AND d.create_hash = p_create_hash) THEN
      RETURN false;
    END IF;
    {_refuse("the id is in use", "opendong_debt_id_conflict")}
  END IF;
  IF p_debtor_person_id IS NULL OR p_creditor_person_id IS NULL
      OR p_debtor_person_id = p_creditor_person_id
      OR (v_me <> p_debtor_person_id AND v_me <> p_creditor_person_id) THEN
    {_refuse("the caller is not one of two sides", "opendong_debt_party")}
  END IF;
  -- Both are active members with an account when the debt is recorded.
  IF NOT {_active("v_group", "p_debtor_person_id")}
      OR NOT {_active("v_group", "p_creditor_person_id")} THEN
    {_refuse("not an eligible member", "opendong_debt_party")}
  END IF;
  -- Who owes states it: that needs nobody else.
  v_at_once := v_me = p_debtor_person_id;
  IF NOT v_at_once AND {_too_many_pending()} THEN
    {_refuse("too many pending items", "opendong_pending_limit")}
  END IF;
  INSERT INTO public.ledger_debts (id, group_id, debtor_person_id, creditor_person_id,
      amount, note, status, created_by_person_id, create_hash)
    VALUES (p_id, v_group, p_debtor_person_id, p_creditor_person_id, p_amount, p_note,
      CASE WHEN v_at_once THEN 'confirmed' ELSE 'pending' END, v_me, p_create_hash);
  IF v_at_once THEN
    PERFORM public.ledger_post_debt(v_group, p_id, v_me);
  END IF;
  RETURN true;
END""",
    )
    _debt_decision("ledger_accept_debt", "confirmed", by_creditor=False)
    _debt_decision("ledger_reject_debt", "rejected", by_creditor=False)
    _debt_decision("ledger_cancel_debt", "cancelled", by_creditor=True)


# ---------------------------------------------------------------- the replaced functions of 0011
# Each takes ``payments``: with it the body of 0012, without it that of 0011, to the character.
_REPLACE = "CREATE OR REPLACE"


def _replace_post_transfer(*, payments: bool) -> None:
    only_fund = "" if payments else " AND t.kind <> 'payment'"
    payment = ""
    if payments:
        # Debit the receiver, credit the sender. No fund account, and the sum of the balances
        # stays: no invariant of the fund changes, and nothing is covered.
        payment = """
  IF v_transfer.kind = 'payment' THEN
    INSERT INTO public.ledger_entries (group_id, kind, transfer_id, actor_person_id)
      VALUES (p_group_id, 'payment', p_transfer_id, p_actor_person_id)
      RETURNING id INTO v_entry;
    INSERT INTO public.ledger_lines (entry_id, group_id, account, person_id, amount)
      VALUES (v_entry, p_group_id, 'member', v_transfer.to_person_id, v_transfer.amount),
        (v_entry, p_group_id, 'member', v_transfer.from_person_id, -v_transfer.amount);
    RETURN;
  END IF;"""
    _function(
        _REPLACE,
        "ledger_post_transfer(p_group_id uuid, p_transfer_id uuid, p_actor_person_id uuid)",
        "void",
        _PATH,
        f"""
DECLARE
  v_transfer public.ledger_transfers%ROWTYPE;
  v_member uuid;
  v_entry uuid;
BEGIN
  SELECT * INTO STRICT v_transfer FROM public.ledger_transfers t
    WHERE t.group_id = p_group_id AND t.id = p_transfer_id
    AND t.status = 'confirmed'{only_fund};{payment}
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


def _fund_create_checks() -> str:
    """The checks of a fund transfer, the text of 0011: from the sides to the reservations."""
    comment = (
        "  -- The request names the member alone: the fund side is always the current custodian."
    )
    return f"""{comment}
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
  END IF;"""


def _payment_create_checks() -> str:
    """The checks of a payment between two members. The fund takes no part: no custodian."""
    return f"""  IF p_kind = 'payment' THEN
    IF p_from_person_id IS NULL OR p_to_person_id IS NULL
        OR p_from_person_id = p_to_person_id
        OR (v_me <> p_from_person_id AND v_me <> p_to_person_id) THEN
      {_refuse("the caller is not one of two sides", "opendong_transfer_party")}
    END IF;
    -- Two members with an account, active or not; never a dependent or another group's
    -- person. The caller is active.
    IF (SELECT count(*) FROM public.group_people p WHERE p.group_id = v_group
        AND p.id IN (p_from_person_id, p_to_person_id) AND p.kind = 'member'
        AND p.user_id IS NOT NULL) <> 2 THEN
      {_refuse("not an eligible member", "opendong_transfer_party")}
    END IF;
    -- The receiver confirms. A receiver who is gone can confirm nothing. When the caller is
    -- the receiver, the sender needs no look: the first condition holds.
    v_at_once := v_me = p_to_person_id OR NOT {_active("v_group", "p_to_person_id")};
  ELSE
{_fund_create_checks()}
  END IF;"""


def _replace_create_transfer(*, payments: bool) -> None:
    checks = _payment_create_checks() if payments else _fund_create_checks()
    if payments:
        limit = f"""  IF NOT v_at_once AND {_too_many_pending()} THEN"""
    else:
        limit = f"""  -- 0012 counts the pending debts of the creator here too.
  IF NOT v_at_once AND (SELECT count(*) FROM public.ledger_transfers t
      WHERE t.group_id = v_group AND t.created_by_person_id = v_me
      AND t.status = 'pending') >= {MAX_PENDING_PER_CREATOR} THEN"""
    _function(
        _REPLACE,
        "ledger_create_transfer(p_id uuid, p_kind text, p_from_person_id uuid, "
        "p_to_person_id uuid, p_amount bigint, p_note text, p_create_hash bytea)",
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
{checks}
{limit}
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


def _replace_decision(name: str, status: str, *, by_creator: bool, payments: bool) -> None:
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
    later = ""
    if not payments:
        later = f"""  IF v_transfer.kind = 'payment' THEN
    {_refuse("payments come later", "opendong_transfer_party")}
  END IF;
"""
    _function(
        _REPLACE,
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
{later}{who}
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


def _replace_release(*, payments: bool) -> None:
    # The caller is the active member of the bound group; there is no argument.
    mine = """t.group_id = v_group AND t.status = 'pending'
      AND (v_me IS NOT DISTINCT FROM t.from_person_id
        OR v_me IS NOT DISTINCT FROM t.to_person_id
        OR v_me IS NOT DISTINCT FROM t.custodian_person_id
        OR t.created_by_person_id = v_me)"""
    debts = ""
    if payments:
        # The creator of a debt is one of its two sides.
        debts = """
  UPDATE public.ledger_debts d SET status = 'cancelled'
    WHERE d.group_id = v_group AND d.status = 'pending'
    AND (d.debtor_person_id = v_me OR d.creditor_person_id = v_me);"""
    _function(
        _REPLACE,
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
  UPDATE public.ledger_transfers t SET status = 'cancelled' WHERE {mine};{debts}
  DELETE FROM public.fund_custodian_offers o
    WHERE o.group_id = v_group AND o.offered_person_id = v_me;
  PERFORM public.ledger_cover(v_group, v_refunded, v_me, NULL);
END""",
    )


def _replace_functions_of_0011(*, payments: bool) -> None:
    _replace_post_transfer(payments=payments)
    _replace_create_transfer(payments=payments)
    for name, status, by_creator in (
        ("ledger_confirm_transfer", "confirmed", False),
        ("ledger_reject_transfer", "rejected", False),
        ("ledger_cancel_transfer", "cancelled", True),
    ):
        _replace_decision(name, status, by_creator=by_creator, payments=payments)
    _replace_release(payments=payments)


def upgrade() -> None:
    _create_table()
    _create_debt_writers()
    # A trigger fires without EXECUTE; the internal writer is for the owner alone.
    for signature, for_app in NEW_FUNCTIONS:
        op.execute(f"REVOKE ALL ON FUNCTION public.{signature} FROM PUBLIC")
        if for_app:
            op.execute(f"GRANT EXECUTE ON FUNCTION public.{signature} TO opendong_app")
    op.execute(
        "CREATE TRIGGER ledger_debts_guard BEFORE INSERT OR UPDATE OR DELETE "
        "ON ledger_debts FOR EACH ROW EXECUTE FUNCTION ledger_debts_guard()"
    )
    _create_policies()
    _replace_functions_of_0011(payments=True)


_REFUSE_WITH_DEBTS = """
DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM public.ledger_debts)
      OR EXISTS (SELECT 1 FROM public.ledger_transfers WHERE kind = 'payment')
      OR EXISTS (SELECT 1 FROM public.ledger_entries WHERE kind IN ('debt', 'payment')) THEN
    RAISE EXCEPTION 'cannot downgrade 0012_debts_payments: debts or payments exist. '
      'Personal debts or payments between members would be lost. Nothing was changed.';
  END IF;
END $$"""


def downgrade() -> None:
    # Nothing may be recorded between the check and the end of the transaction.
    op.execute(
        "LOCK TABLE groups, group_people, users, ledger_entries, ledger_transfers, "
        "ledger_debts IN ACCESS EXCLUSIVE MODE"
    )
    op.execute(_REFUSE_WITH_DEBTS)
    _replace_functions_of_0011(payments=False)
    op.execute("ALTER TABLE ledger_entries DROP CONSTRAINT ledger_entries_debt")
    # With the table go its trigger and its policies.
    op.execute("DROP TABLE ledger_debts")
    for signature, _ in NEW_FUNCTIONS:
        op.execute(f"DROP FUNCTION public.{signature}")
