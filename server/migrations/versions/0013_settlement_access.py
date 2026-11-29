"""Settlement access and open-state guards.

Design: docs/adr/0007-ledger-fund-settlement.md, "Who sees what", "Payment accounts" and
"Leaving, removal, account deletion". Run as ``opendong_owner``.

- ``ledger_adjusted_state`` (internal) is the input of the settlement plan: every balance and
  the free cash with the pending transfers applied. It is ``apply_pending`` of
  app/ledger/settlement.py in SQL, because the payee check needs the same numbers.
- ``app_settlement_inputs()`` returns them to an active member of the bound group. The row
  filter of the plan is in the service.
- ``app_payee_account(person_id)`` returns the card and IBAN under the rule of the ADR.
- ``app_member_open_state(person_id)`` returns one boolean, to the person or an admin.
- ``group_people_open_state_guard`` is a deferred constraint trigger: leaving or removal with
  an open state is refused at commit, except in the transaction that deletes the account.
- ``my_ledger_line_export()``, ``my_transfer_export()`` and ``my_debt_export()`` return the
  caller's own side for the data export.

No table, policy or function of an earlier migration changes, so the downgrade only drops what
this migration added and loses no data.

Revision ID: 0013_settlement_access
Revises: 0012_debts_payments
"""

# ruff: noqa: S608 - every statement is built only from the constants of this file.

from alembic import op

revision = "0013_settlement_access"
down_revision = "0012_debts_payments"
branch_labels = None
depends_on = None

# (signature, executable by the application)
NEW_FUNCTIONS = (
    ("ledger_adjusted_state(uuid)", False),
    ("ledger_open_state(uuid, uuid)", False),
    ("ledger_open_state_guard()", False),
    ("app_settlement_inputs()", True),
    ("app_payee_account(uuid)", True),
    ("app_member_open_state(uuid)", True),
    ("my_ledger_line_export()", True),
    ("my_transfer_export()", True),
    ("my_debt_export()", True),
)

_PATH = "SET search_path = pg_catalog, public, pg_temp"
_DEFINER = f"SECURITY DEFINER {_PATH}"


def _check(name: str) -> str:
    """The ``USING`` of a named check violation; app/errors.py maps the name to an API error."""
    return f"USING ERRCODE = 'check_violation', CONSTRAINT = '{name}'"


def _cash(group: str) -> str:
    return f"""(SELECT COALESCE(sum(l.amount), 0) FROM public.ledger_lines l
      WHERE l.group_id = {group} AND l.account = 'fund')"""


def _custodian(group: str) -> str:
    return f"(SELECT g.custodian_person_id FROM public.groups g WHERE g.id = {group})"


def _active(group: str, person: str) -> str:
    """A member who did not leave and whose account is not deleted."""
    return f"""EXISTS (SELECT 1 FROM public.group_people p
      JOIN public.users u ON u.id = p.user_id
      WHERE p.group_id = {group} AND p.id = {person} AND p.kind = 'member'
      AND p.left_at IS NULL AND u.deleted_at IS NULL)"""


def _create_function(
    signature: str, returns: str, options: str, body: str, language: str = "plpgsql"
) -> None:
    op.execute(
        f"CREATE FUNCTION public.{signature} RETURNS {returns} "
        f"LANGUAGE {language} {options} AS $$ {body} $$"
    )


def _create_internal_readers() -> None:
    # STABLE: every statement inside sees the one snapshot of the calling statement, so the
    # journal and the pending transfers belong together. A balance is the change of what the
    # group owes, negated. Pending refunds change no balance and no free cash.
    _create_function(
        "ledger_adjusted_state(p_group_id uuid, OUT balances jsonb, OUT free_cash bigint)",
        "record",
        f"STABLE {_PATH}",
        """
DECLARE
  v_item record;
  v_balances jsonb;
  v_due_left jsonb := '{}';
  v_free numeric;
  v_from text;
  v_to text;
  v_debt numeric;
  v_credit numeric;
  v_due numeric;
  v_counted numeric;
BEGIN
  SELECT COALESCE(jsonb_object_agg(b.person_id, b.balance), '{}'),
      COALESCE(sum(b.balance), 0)
    INTO v_balances, v_free
    FROM (SELECT l.person_id, -sum(l.amount) AS balance FROM public.ledger_lines l
      WHERE l.group_id = p_group_id AND l.account = 'member' GROUP BY l.person_id) b;
  -- Oldest first. A pending item only shrinks what is open: no balance changes its sign.
  FOR v_item IN SELECT t.kind, t.from_person_id, t.to_person_id, t.amount
      FROM public.ledger_transfers t
      WHERE t.group_id = p_group_id AND t.status = 'pending' AND t.kind <> 'refund'
      ORDER BY t.created_at, t.id LOOP
    v_from := v_item.from_person_id::text;
    v_to := v_item.to_person_id::text;
    v_debt := GREATEST(0, -COALESCE((v_balances ->> v_from)::numeric, 0));
    v_credit := GREATEST(0, COALESCE((v_balances ->> v_to)::numeric, 0));
    IF v_item.kind = 'payment' THEN
      v_counted := LEAST(v_item.amount, v_debt, v_credit);
      IF v_counted > 0 THEN
        v_balances := v_balances || jsonb_build_object(
          v_from, (v_balances ->> v_from)::numeric + v_counted,
          v_to, (v_balances ->> v_to)::numeric - v_counted);
      END IF;
    ELSIF v_item.kind = 'payout' THEN
      v_counted := LEAST(v_item.amount, v_credit, v_free);
      IF v_counted > 0 THEN
        v_balances := v_balances || jsonb_build_object(
          v_to, (v_balances ->> v_to)::numeric - v_counted);
        v_free := v_free - v_counted;
      END IF;
    ELSE
      -- A deposit counts as the cover it would cause. The limit is due(u) of
      -- app/ledger/cover.py before any pending item; all deposits of a member share it.
      v_due := (v_due_left ->> v_from)::numeric;
      IF v_due IS NULL THEN
        SELECT GREATEST(0, -(d.balance - LEAST(0, d.personal + GREATEST(0, d.paid_net))))
          INTO v_due
          FROM (SELECT
              COALESCE(-sum(l.amount), 0) AS balance,
              COALESCE(-sum(l.amount) FILTER (WHERE e.kind = 'debt'), 0) AS personal,
              COALESCE(-sum(l.amount) FILTER (WHERE e.kind = 'payment'), 0) AS paid_net
            FROM public.ledger_lines l
            JOIN public.ledger_entries e ON e.group_id = l.group_id AND e.id = l.entry_id
            WHERE l.group_id = p_group_id AND l.person_id = v_item.from_person_id
              AND l.account = 'member') d;
      END IF;
      v_counted := LEAST(v_item.amount, v_due, v_debt);
      IF v_counted > 0 THEN
        v_balances := v_balances || jsonb_build_object(
          v_from, (v_balances ->> v_from)::numeric + v_counted);
        v_free := v_free + v_counted;
      END IF;
      v_due_left := v_due_left || jsonb_build_object(v_from, v_due - GREATEST(0, v_counted));
    END IF;
  END LOOP;
  balances := v_balances;
  free_cash := v_free::bigint;
END""",
    )
    # Whether anything of the person is unfinished. A custodian recorded on a pending fund
    # transfer is a side of it.
    _create_function(
        "ledger_open_state(p_group_id uuid, p_person_id uuid)",
        "boolean",
        f"STABLE {_PATH}",
        f"""
SELECT EXISTS (SELECT 1 FROM public.ledger_lines l
    WHERE l.group_id = p_group_id AND l.person_id = p_person_id
    GROUP BY l.account HAVING sum(l.amount) <> 0)
  OR EXISTS (SELECT 1 FROM public.ledger_transfers t
    WHERE t.group_id = p_group_id AND t.status = 'pending'
    AND (t.from_person_id = p_person_id OR t.to_person_id = p_person_id
      OR t.custodian_person_id = p_person_id))
  OR EXISTS (SELECT 1 FROM public.ledger_debts d
    WHERE d.group_id = p_group_id AND d.status = 'pending'
    AND (d.debtor_person_id = p_person_id OR d.creditor_person_id = p_person_id))
  OR EXISTS (SELECT 1 FROM public.fund_custodian_offers o
    WHERE o.group_id = p_group_id AND o.offered_person_id = p_person_id)
  OR ({_custodian("p_group_id")} IS NOT DISTINCT FROM p_person_id
    AND {_cash("p_group_id")} <> 0)
""",
        "sql",
    )


def _create_guard() -> None:
    # Definer: an invoker would see only the caller's own rows. The group lock is the one of
    # every ledger write, so what is read after it is final: a write that came first has
    # committed, and one that comes later waits and then finds the person gone.
    _create_function(
        "ledger_open_state_guard()",
        "trigger",
        _DEFINER,
        f"""
BEGIN
  IF current_setting('transaction_isolation') <> 'read committed' THEN
    RAISE EXCEPTION 'this write needs the read committed isolation level';
  END IF;
  -- The account deletion leaves with an open state; the service has asked for the
  -- confirmation. Both times are those of this transaction: no other deletion counts, and
  -- only one that released what waited for the member.
  IF NEW.ledger_released_at = now() AND EXISTS (SELECT 1 FROM public.users u
      WHERE u.id = NEW.user_id AND u.deleted_at = now()) THEN
    RETURN NULL;
  END IF;
  PERFORM 1 FROM public.groups g WHERE g.id = NEW.group_id FOR NO KEY UPDATE;
  IF {_custodian("NEW.group_id")} IS NOT DISTINCT FROM NEW.id
      AND {_cash("NEW.group_id")} <> 0 THEN
    RAISE EXCEPTION 'the custodian holds cash' {_check("opendong_custodian_has_cash")};
  END IF;
  IF public.ledger_open_state(NEW.group_id, NEW.id) THEN
    RAISE EXCEPTION 'something of the member is open' {_check("opendong_member_open_state")};
  END IF;
  RETURN NULL;
END""",
    )


def _create_app_readers() -> None:
    # No row for anyone but an active member of the bound group.
    _create_function(
        "app_settlement_inputs()",
        "TABLE (free_cash bigint, balances jsonb)",
        f"STABLE {_DEFINER}",
        f"""
SELECT s.free_cash,
  (SELECT COALESCE(jsonb_agg(jsonb_build_object(
      'person_id', b.key, 'balance', b.value::bigint) ORDER BY b.key), '[]'::jsonb)
    FROM jsonb_each_text(s.balances) b WHERE b.value::numeric <> 0)
FROM (SELECT public.app_current_group_id() AS group_id,
    public.app_current_person_id() AS me) c
CROSS JOIN LATERAL public.ledger_adjusted_state(c.group_id) s
WHERE c.me IS NOT NULL AND {_active("c.group_id", "c.me")}
""",
        "sql",
    )
    # No row means: not for this caller. A deleted account has no data to give.
    _create_function(
        "app_payee_account(p_person_id uuid)",
        "TABLE (payment_card text, iban text)",
        f"STABLE {_DEFINER}",
        f"""
DECLARE
  v_group uuid := public.app_current_group_id();
  v_me uuid := public.app_current_person_id();
  v_custodian uuid;
  v_state record;
  v_mine numeric;
  v_theirs numeric;
BEGIN
  IF v_me IS NULL OR NOT {_active("v_group", "v_me")}
      OR NOT {_active("v_group", "p_person_id")} THEN
    RETURN;
  END IF;
  v_custodian := {_custodian("v_group")};
  -- The custodian's own account is for every member, for deposits.
  IF p_person_id IS DISTINCT FROM v_custodian THEN
    SELECT * INTO v_state FROM public.ledger_adjusted_state(v_group);
    v_mine := COALESCE((v_state.balances ->> v_me::text)::numeric, 0);
    v_theirs := COALESCE((v_state.balances ->> p_person_id::text)::numeric, 0);
    IF NOT (v_theirs > 0 AND (v_mine < 0
        OR (v_me IS NOT DISTINCT FROM v_custodian AND v_state.free_cash > 0))) THEN
      RETURN;
    END IF;
  END IF;
  RETURN QUERY SELECT u.payment_card::text, u.iban::text FROM public.group_people p
    JOIN public.users u ON u.id = p.user_id
    WHERE p.group_id = v_group AND p.id = p_person_id AND u.deleted_at IS NULL;
END""",
    )
    # NULL means: not for this caller.
    _create_function(
        "app_member_open_state(p_person_id uuid)",
        "boolean",
        f"STABLE {_DEFINER}",
        f"""
SELECT public.ledger_open_state(c.group_id, p_person_id)
FROM (SELECT public.app_current_group_id() AS group_id,
    public.app_current_person_id() AS me) c
WHERE c.me IS NOT NULL AND {_active("c.group_id", "c.me")}
  AND {_active("c.group_id", "p_person_id")}
  AND (p_person_id = c.me OR EXISTS (SELECT 1 FROM public.group_people a
    WHERE a.group_id = c.group_id AND a.id = c.me AND a.role = 'admin'))
""",
        "sql",
    )


def _create_export_readers() -> None:
    """The caller's own side in every membership, the left ones too, which row-level security
    no longer shows. No id and no name of another person; a note only when the caller wrote
    it. The caller is the user of the session, never an argument."""
    mine = (
        "FROM public.group_people p JOIN public.users u ON u.id = p.user_id "
        "{join} WHERE p.user_id = public.app_current_user_id() AND p.kind = 'member' "
        "AND u.deleted_at IS NULL"
    )
    lines = mine.format(
        join="JOIN public.ledger_lines l ON l.group_id = p.group_id AND l.person_id = p.id "
        "JOIN public.ledger_entries e ON e.group_id = l.group_id AND e.id = l.entry_id"
    )
    _create_function(
        "my_ledger_line_export()",
        "TABLE (group_id uuid, kind text, account text, amount bigint, created_at timestamptz)",
        f"STABLE {_DEFINER}",
        f"SELECT l.group_id, e.kind, l.account, -l.amount, e.created_at {lines} "
        "ORDER BY e.created_at, l.id",
        "sql",
    )
    transfers = mine.format(
        join="JOIN public.ledger_transfers t ON t.group_id = p.group_id "
        "AND (t.from_person_id = p.id OR t.to_person_id = p.id "
        "OR t.custodian_person_id = p.id)"
    )
    _create_function(
        "my_transfer_export()",
        "TABLE (group_id uuid, kind text, direction text, amount bigint, status text, "
        "note text, created_at timestamptz, decided_at timestamptz)",
        f"STABLE {_DEFINER}",
        "SELECT t.group_id, t.kind, "
        "CASE WHEN t.from_person_id = p.id THEN 'sent' "
        "WHEN t.to_person_id = p.id THEN 'received' ELSE 'held_as_custodian' END, "
        "t.amount, t.status, CASE WHEN t.created_by_person_id = p.id THEN t.note END, "
        f"t.created_at, t.decided_at {transfers} ORDER BY t.created_at, t.id",
        "sql",
    )
    debts = mine.format(
        join="JOIN public.ledger_debts d ON d.group_id = p.group_id "
        "AND (d.debtor_person_id = p.id OR d.creditor_person_id = p.id)"
    )
    _create_function(
        "my_debt_export()",
        "TABLE (group_id uuid, direction text, amount bigint, status text, note text, "
        "created_at timestamptz, decided_at timestamptz)",
        f"STABLE {_DEFINER}",
        "SELECT d.group_id, "
        "CASE WHEN d.debtor_person_id = p.id THEN 'i_owe' ELSE 'owed_to_me' END, "
        "d.amount, d.status, CASE WHEN d.created_by_person_id = p.id THEN d.note END, "
        f"d.created_at, d.decided_at {debts} ORDER BY d.created_at, d.id",
        "sql",
    )


def upgrade() -> None:
    _create_internal_readers()
    _create_guard()
    _create_app_readers()
    _create_export_readers()
    # A trigger fires without EXECUTE; the internal readers are for the owner alone.
    for signature, for_app in NEW_FUNCTIONS:
        op.execute(f"REVOKE ALL ON FUNCTION public.{signature} FROM PUBLIC")
        if for_app:
            op.execute(f"GRANT EXECUTE ON FUNCTION public.{signature} TO opendong_app")
    # Every role is judged. PostgreSQL evaluates the WHEN at the UPDATE.
    op.execute(
        "CREATE CONSTRAINT TRIGGER group_people_open_state_guard AFTER UPDATE ON group_people "
        "DEFERRABLE INITIALLY DEFERRED FOR EACH ROW WHEN "
        "(NEW.kind = 'member' AND OLD.left_at IS NULL AND NEW.left_at IS NOT NULL) "
        "EXECUTE FUNCTION ledger_open_state_guard()"
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER group_people_open_state_guard ON group_people")
    for signature, _ in NEW_FUNCTIONS:
        op.execute(f"DROP FUNCTION public.{signature}")
