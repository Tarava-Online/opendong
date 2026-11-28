"""The ledger: journal, guest dues, event posting, reopen and their database guards.

Design: docs/adr/0007-ledger-fund-settlement.md. Run as ``opendong_owner``. The fund (0011),
debts and payments (0012) and settlement access (0013) come later.

- ``ledger_entries``, ``ledger_lines`` and ``event_guest_dues`` with forced RLS. The
  application role may only read them, and only what "Who sees what" of the ADR allows.
- The journal is append-only for every role, an entry is balanced at commit, and lines are
  added only by the transaction that created their entry.
- One write door: ``ledger_post_event``, ``ledger_reopen_event`` and
  ``ledger_mark_guest_due`` read the caller from the session settings, lock the group row and
  then the event row, and judge the state in later statements. ``ledger_write_event``,
  ``ledger_reverse_entry`` and ``ledger_lock_event`` are internal: the application role
  cannot execute them.
- ``events_guard()`` lets only the owner return a finalized event to ``scheduled``, and only
  when its event entry is reversed in the same transaction (or it never had live expenses and
  so no entry). It also takes the lifecycle timestamps of an INSERT and ``cancelled_at`` away
  from the caller. ``events_ledger_posted`` (deferred, definer) refuses to commit a finalized
  event with live expenses and no entry.
- Events finalized earlier are posted with the frozen engine of ``migrations/frozen``.

The downgrade refuses, and changes nothing, while a ledger entry or a guest due exists.
Otherwise it restores ``events_guard()`` of 0007 and drops what this migration added.

Revision ID: 0010_ledger
Revises: 0009_expense_receipts
"""

# ruff: noqa: S608 - every statement is built only from the constants of this file.

import json

import sqlalchemy as sa
from alembic import op

from migrations.frozen import dong_v1

revision = "0010_ledger"
down_revision = "0009_expense_receipts"
branch_labels = None
depends_on = None

TABLES = ("ledger_entries", "ledger_lines", "event_guest_dues")
_JOURNAL = ("ledger_entries", "ledger_lines")

# (signature, executable by the application)
NEW_FUNCTIONS = (
    ("ledger_entries_stamp()", False),
    ("ledger_lines_guard()", False),
    ("ledger_append_only()", False),
    ("ledger_entry_balanced()", False),
    ("events_ledger_posted()", False),
    ("ledger_lock_event(uuid)", False),
    ("ledger_write_event(uuid, uuid, uuid, jsonb, jsonb)", False),
    ("ledger_reverse_entry(uuid, text, uuid)", False),
    ("ledger_post_event(uuid, jsonb, jsonb)", True),
    ("ledger_reopen_event(uuid)", True),
    ("ledger_mark_guest_due(uuid, uuid, boolean)", True),
    ("app_event_posted_lines(uuid)", True),
)

_PATH = "SET search_path = pg_catalog, public, pg_temp"
_DEFINER = f"SECURITY DEFINER {_PATH}"
_OPEN = "('draft', 'scheduled')"
MAX_OPEN_EVENTS = 500

_KINDS = (
    "'event', 'event_reversal', 'cover', 'cover_reversal', 'deposit', 'refund', 'payout', "
    "'payment', 'debt'"
)


def _check(name: str) -> str:
    """The ``USING`` of a named check violation; app/errors.py maps the name to an API error."""
    return f"USING ERRCODE = 'check_violation', CONSTRAINT = '{name}'"


# Each statement after a lock has to see what was committed while it waited. No API error.
_READ_COMMITTED = """  IF current_setting('transaction_isolation') <> 'read committed' THEN
    RAISE EXCEPTION 'this write needs the read committed isolation level';
  END IF;"""


def _unreversed(event: str, group: str) -> str:
    """The event entries of an event that no other entry reverses (at most one)."""
    return f"""SELECT t.id FROM public.ledger_entries t
      WHERE t.group_id = {group} AND t.event_id = {event} AND t.kind = 'event'
      AND NOT EXISTS (SELECT 1 FROM public.ledger_entries r WHERE r.reverses_entry_id = t.id)"""


def _live_expense(event: str) -> str:
    return f"""SELECT 1 FROM public.expenses x
      WHERE x.event_id = {event} AND x.deleted_at IS NULL"""


# ---------------------------------------------------------------- tables
def _create_tables() -> None:
    # The target of the guest dues: a due names a guest of its own event and group. No
    # cascade, and a due exists only while its event is finalized, which nothing deletes.
    op.execute(
        "ALTER TABLE event_guests ADD CONSTRAINT event_guests_in_event "
        "UNIQUE (group_id, event_id, id)"
    )
    op.execute(
        "CREATE TABLE ledger_entries ("
        "id uuid PRIMARY KEY DEFAULT gen_random_uuid(), "
        "group_id uuid NOT NULL REFERENCES groups (id), "
        f"kind text NOT NULL CHECK (kind IN ({_KINDS})), "
        "event_id uuid, "
        # The tables of 0011 and 0012; they add the foreign keys.
        "transfer_id uuid, "
        "debt_id uuid, "
        "reverses_entry_id uuid, "
        # NULL only for the entries the backfill of this migration wrote: nobody acted.
        "actor_person_id uuid, "
        "change_txid xid8 NOT NULL, "
        "created_at timestamptz NOT NULL DEFAULT now(), "
        "CONSTRAINT ledger_entries_in_group UNIQUE (group_id, id), "
        "CONSTRAINT ledger_entries_reversed_once UNIQUE (reverses_entry_id), "
        "CONSTRAINT ledger_entries_event FOREIGN KEY (group_id, event_id) "
        "REFERENCES events (group_id, id), "
        "CONSTRAINT ledger_entries_reverses FOREIGN KEY (group_id, reverses_entry_id) "
        "REFERENCES ledger_entries (group_id, id), "
        "CONSTRAINT ledger_entries_actor FOREIGN KEY (group_id, actor_person_id) "
        "REFERENCES group_people (group_id, id), "
        "CONSTRAINT ledger_entries_of_event CHECK "
        "(kind NOT IN ('event', 'event_reversal') OR event_id IS NOT NULL), "
        "CONSTRAINT ledger_entries_reversal CHECK "
        "((reverses_entry_id IS NOT NULL) = (kind IN ('event_reversal', 'cover_reversal'))))"
    )
    op.execute("CREATE INDEX ledger_entries_event_id ON ledger_entries (event_id)")
    op.execute(
        "CREATE TABLE ledger_lines ("
        "id uuid PRIMARY KEY DEFAULT gen_random_uuid(), "
        "entry_id uuid NOT NULL, "
        "group_id uuid NOT NULL, "
        "account text NOT NULL CHECK (account IN ('member', 'deposit', 'fund', 'event')), "
        "person_id uuid, "
        "component text CHECK (component IN ('paid', 'charged', 'guest_held')), "
        "amount bigint NOT NULL CHECK (amount <> 0), "
        "CONSTRAINT ledger_lines_entry FOREIGN KEY (group_id, entry_id) "
        "REFERENCES ledger_entries (group_id, id), "
        "CONSTRAINT ledger_lines_person FOREIGN KEY (group_id, person_id) "
        "REFERENCES group_people (group_id, id), "
        "CONSTRAINT ledger_lines_account_person CHECK "
        "((person_id IS NOT NULL) = (account IN ('member', 'deposit'))))"
    )
    op.execute("CREATE INDEX ledger_lines_entry_id ON ledger_lines (entry_id)")
    op.execute("CREATE INDEX ledger_lines_of_person ON ledger_lines (group_id, person_id)")
    op.execute(
        "CREATE TABLE event_guest_dues ("
        "id uuid PRIMARY KEY DEFAULT gen_random_uuid(), "
        "group_id uuid NOT NULL, "
        "event_id uuid NOT NULL, "
        "guest_id uuid NOT NULL, "
        "creditor_person_id uuid NOT NULL, "
        "amount bigint NOT NULL CHECK (amount > 0), "
        "received_at timestamptz, "
        "CONSTRAINT event_guest_dues_once UNIQUE (event_id, guest_id, creditor_person_id), "
        "CONSTRAINT event_guest_dues_event FOREIGN KEY (group_id, event_id) "
        "REFERENCES events (group_id, id), "
        "CONSTRAINT event_guest_dues_guest FOREIGN KEY (group_id, event_id, guest_id) "
        "REFERENCES event_guests (group_id, event_id, id), "
        "CONSTRAINT event_guest_dues_creditor FOREIGN KEY (group_id, creditor_person_id) "
        "REFERENCES group_people (group_id, id))"
    )


# ---------------------------------------------------------------- journal guards
def _create_function(signature: str, returns: str, options: str, body: str) -> None:
    op.execute(
        f"CREATE FUNCTION public.{signature} RETURNS {returns} "
        f"LANGUAGE plpgsql {options} AS $$ {body} $$"
    )


def _create_journal_guards() -> None:
    _create_function(
        "ledger_entries_stamp()",
        "trigger",
        _PATH,
        """
BEGIN
  -- "By this transaction" later means both of these; the caller's values are ignored.
  NEW.change_txid := pg_current_xact_id();
  NEW.created_at := now();
  RETURN NEW;
END""",
    )
    _create_function(
        "ledger_lines_guard()",
        "trigger",
        _PATH,
        f"""
DECLARE
  v_kind text;
BEGIN
  SELECT t.kind INTO v_kind FROM public.ledger_entries t
    WHERE t.group_id = NEW.group_id AND t.id = NEW.entry_id
    AND t.change_txid = pg_current_xact_id() AND t.created_at = now();
  IF v_kind IS NULL THEN
    RAISE EXCEPTION 'lines are added only by the transaction of their entry'
      {_check("opendong_ledger_closed_entry")};
  END IF;
  IF (NEW.component IS NOT NULL) <> (v_kind = 'event') THEN
    RAISE EXCEPTION 'a line of an event entry, and no other, has a component'
      {_check("opendong_ledger_component")};
  END IF;
  RETURN NEW;
END""",
    )
    _create_function(
        "ledger_append_only()",
        "trigger",
        _PATH,
        f"""
BEGIN
  RAISE EXCEPTION 'the journal is append-only' {_check("opendong_ledger_append_only")};
END""",
    )
    # Definer: RLS must not hide a line from the sum. Every run reads the whole entry.
    _create_function(
        "ledger_entry_balanced()",
        "trigger",
        _DEFINER,
        f"""
DECLARE
  v_entry uuid;
  v_lines bigint;
  v_sum numeric;
  v_event_sum numeric;
BEGIN
  IF TG_TABLE_NAME = 'ledger_entries' THEN
    v_entry := NEW.id;
  ELSE
    v_entry := NEW.entry_id;
  END IF;
  SELECT count(*), COALESCE(sum(l.amount), 0),
      COALESCE(sum(l.amount) FILTER (WHERE l.account = 'event'), 0)
    INTO v_lines, v_sum, v_event_sum
    FROM public.ledger_lines l WHERE l.entry_id = v_entry;
  -- An event account is a passage: nothing stays on it.
  IF v_lines < 2 OR v_sum <> 0 OR v_event_sum <> 0 THEN
    RAISE EXCEPTION 'a ledger entry is not balanced' {_check("opendong_ledger_unbalanced")};
  END IF;
  RETURN NULL;
END""",
    )
    # Definer: RLS must not hide an expense or an entry. Every run judges the row as it is now.
    _create_function(
        "events_ledger_posted()",
        "trigger",
        _DEFINER,
        f"""
BEGIN
  IF EXISTS (SELECT 1 FROM public.events e WHERE e.id = NEW.id AND e.status = 'finalized')
      AND EXISTS ({_live_expense("NEW.id")})
      AND NOT EXISTS ({_unreversed("NEW.id", "NEW.group_id")}) THEN
    RAISE EXCEPTION 'a finalized event with expenses needs its ledger entry'
      {_check("opendong_event_unposted")};
  END IF;
  RETURN NULL;
END""",
    )


def _create_journal_triggers() -> None:
    op.execute(
        "CREATE TRIGGER ledger_entries_stamp BEFORE INSERT ON ledger_entries "
        "FOR EACH ROW EXECUTE FUNCTION ledger_entries_stamp()"
    )
    op.execute(
        "CREATE TRIGGER ledger_lines_guard BEFORE INSERT ON ledger_lines "
        "FOR EACH ROW EXECUTE FUNCTION ledger_lines_guard()"
    )
    for table in _JOURNAL:
        op.execute(
            f"CREATE TRIGGER {table}_append_only BEFORE UPDATE OR DELETE ON {table} "
            "FOR EACH ROW EXECUTE FUNCTION ledger_append_only()"
        )
        op.execute(
            f"CREATE TRIGGER {table}_no_truncate BEFORE TRUNCATE ON {table} "
            "FOR EACH STATEMENT EXECUTE FUNCTION ledger_append_only()"
        )
        # On both tables: an entry without lines, and every line added later.
        op.execute(
            f"CREATE CONSTRAINT TRIGGER {table}_balanced AFTER INSERT ON {table} "
            "DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION ledger_entry_balanced()"
        )


# ---------------------------------------------------------------- the write door
def _create_internal_writers() -> None:
    # The first steps of every write that names an event. Invoker, as the two writers below:
    # they run as the owner inside a definer function or a migration, and the application
    # role has neither EXECUTE nor a privilege that they would need.
    _create_function(
        "ledger_lock_event(p_event_id uuid)",
        "uuid",
        _PATH,
        f"""
DECLARE
  v_group uuid := public.app_current_group_id();
  v_me uuid;
BEGIN
{_READ_COMMITTED}
  IF public.app_current_person_id() IS NULL THEN
    RAISE EXCEPTION 'not found' {_check("opendong_ledger_not_found")};
  END IF;
  -- The group, then the event: all ledger writes of a group are serial.
  PERFORM 1 FROM public.groups g WHERE g.id = v_group FOR NO KEY UPDATE;
  -- Again, after the lock: the caller may have left while this waited.
  v_me := public.app_current_person_id();
  IF v_me IS NULL THEN
    RAISE EXCEPTION 'not found' {_check("opendong_ledger_not_found")};
  END IF;
  PERFORM 1 FROM public.events e
    WHERE e.group_id = v_group AND e.id = p_event_id FOR UPDATE;
  IF NOT FOUND OR public.app_can_see_event(p_event_id) IS NOT TRUE THEN
    RAISE EXCEPTION 'not found' {_check("opendong_ledger_not_found")};
  END IF;
  RETURN v_me;
END""",
    )
    # The posting without caller checks. What it can derive it does not take from the caller:
    # the paid lines are those of the live expenses. NULL when there is nothing to post.
    _create_function(
        "ledger_write_event(p_group_id uuid, p_event_id uuid, p_actor_person_id uuid, "
        "p_charges jsonb, p_guest_dues jsonb)",
        "uuid",
        _PATH,
        f"""
DECLARE
  v_total numeric;
  v_paid numeric;
  v_entry uuid;
BEGIN
  IF NOT EXISTS (SELECT 1 FROM public.events e
      WHERE e.group_id = p_group_id AND e.id = p_event_id AND e.status = 'finalized') THEN
    RAISE EXCEPTION 'only a finalized event is posted' {_check("opendong_post_not_finalized")};
  END IF;
  IF EXISTS ({_unreversed("p_event_id", "p_group_id")}) THEN
    RAISE EXCEPTION 'the event is posted already' {_check("opendong_post_twice")};
  END IF;
  IF jsonb_typeof(p_charges) IS DISTINCT FROM 'array'
      OR jsonb_typeof(p_guest_dues) IS DISTINCT FROM 'array' THEN
    RAISE EXCEPTION 'charges and dues are lists' {_check("opendong_post_input")};
  END IF;
  IF EXISTS (SELECT 1 FROM jsonb_to_recordset(p_charges) AS c(person_id uuid, amount bigint)
        WHERE c.person_id IS NULL OR c.amount IS NULL OR c.amount < 0)
      OR EXISTS (SELECT 1 FROM jsonb_to_recordset(p_guest_dues)
          AS d(guest_id uuid, creditor_person_id uuid, amount bigint)
        WHERE d.guest_id IS NULL OR d.creditor_person_id IS NULL OR d.amount IS NULL
          OR d.amount <= 0) THEN
    RAISE EXCEPTION 'a charge or a due is incomplete or negative'
      {_check("opendong_post_input")};
  END IF;
  -- Each charged person once, and a snapshot bearer or a sponsor of this event.
  IF EXISTS (SELECT 1 FROM jsonb_to_recordset(p_charges) AS c(person_id uuid, amount bigint)
      GROUP BY c.person_id HAVING count(*) > 1) THEN
    RAISE EXCEPTION 'a person is charged once' {_check("opendong_post_charges")};
  END IF;
  IF EXISTS (SELECT 1 FROM jsonb_to_recordset(p_charges) AS c(person_id uuid, amount bigint)
      WHERE NOT EXISTS (SELECT 1 FROM public.event_attendees a
        WHERE a.group_id = p_group_id AND a.event_id = p_event_id
        AND a.bearer_person_id_snapshot = c.person_id)
      AND NOT EXISTS (SELECT 1 FROM public.event_guests g
        WHERE g.group_id = p_group_id AND g.event_id = p_event_id AND g.mode = 'sponsor'
        AND g.sponsor_person_id = c.person_id)) THEN
    RAISE EXCEPTION 'only a bearer or a sponsor of the event is charged'
      {_check("opendong_post_charges")};
  END IF;
  SELECT COALESCE(sum(x.amount), 0) INTO v_total FROM public.expenses x
    WHERE x.group_id = p_group_id AND x.event_id = p_event_id AND x.deleted_at IS NULL;
  SELECT COALESCE(sum(p.amount), 0) INTO v_paid FROM public.expense_payers p
    JOIN public.expenses x ON x.event_id = p.event_id AND x.id = p.expense_id
    WHERE x.group_id = p_group_id AND x.event_id = p_event_id AND x.deleted_at IS NULL;
  IF v_paid <> v_total
      OR v_total <> (SELECT COALESCE(sum(c.amount), 0)
        FROM jsonb_to_recordset(p_charges) AS c(person_id uuid, amount bigint))
      + (SELECT COALESCE(sum(d.amount), 0) FROM jsonb_to_recordset(p_guest_dues)
        AS d(guest_id uuid, creditor_person_id uuid, amount bigint)) THEN
    RAISE EXCEPTION 'charges and dues do not add up to the expenses'
      {_check("opendong_post_total")};
  END IF;
  -- A due: a self guest of this event, once per creditor.
  IF EXISTS (SELECT 1 FROM jsonb_to_recordset(p_guest_dues)
        AS d(guest_id uuid, creditor_person_id uuid, amount bigint)
      WHERE NOT EXISTS (SELECT 1 FROM public.event_guests g
        WHERE g.group_id = p_group_id AND g.event_id = p_event_id AND g.id = d.guest_id
        AND g.mode = 'self'))
      OR EXISTS (SELECT 1 FROM jsonb_to_recordset(p_guest_dues)
          AS d(guest_id uuid, creditor_person_id uuid, amount bigint)
        GROUP BY d.guest_id, d.creditor_person_id HAVING count(*) > 1) THEN
    RAISE EXCEPTION 'a due names a self guest of the event once per creditor'
      {_check("opendong_post_dues")};
  END IF;
  -- The creditor paid, and holds no more than what the event owes them.
  IF EXISTS (
      SELECT 1 FROM (SELECT d.creditor_person_id AS person_id, sum(d.amount) AS held
        FROM jsonb_to_recordset(p_guest_dues)
          AS d(guest_id uuid, creditor_person_id uuid, amount bigint)
        GROUP BY d.creditor_person_id) h
      LEFT JOIN (SELECT p.person_id, sum(p.amount) AS paid FROM public.expense_payers p
        JOIN public.expenses x ON x.event_id = p.event_id AND x.id = p.expense_id
        WHERE x.group_id = p_group_id AND x.event_id = p_event_id AND x.deleted_at IS NULL
        GROUP BY p.person_id) s ON s.person_id = h.person_id
      LEFT JOIN jsonb_to_recordset(p_charges) AS c(person_id uuid, amount bigint)
        ON c.person_id = h.person_id
      WHERE s.paid IS NULL OR h.held > GREATEST(0, s.paid - COALESCE(c.amount, 0))) THEN
    RAISE EXCEPTION 'a creditor holds more than the event owes them'
      {_check("opendong_post_dues")};
  END IF;
  IF v_total = 0 THEN
    RETURN NULL;
  END IF;
  INSERT INTO public.ledger_entries (group_id, kind, event_id, actor_person_id)
    VALUES (p_group_id, 'event', p_event_id, p_actor_person_id)
    RETURNING id INTO v_entry;
  -- Every member line has the opposite line on the event account. A zero writes none.
  INSERT INTO public.ledger_lines (entry_id, group_id, account, person_id, component, amount)
    SELECT v_entry, p_group_id, s.account,
      CASE WHEN s.account = 'member' THEN t.person_id END, t.component, t.amount * s.sign
    FROM (
      SELECT p.person_id, 'paid'::text AS component, (-sum(p.amount))::bigint AS amount
        FROM public.expense_payers p
        JOIN public.expenses x ON x.event_id = p.event_id AND x.id = p.expense_id
        WHERE x.group_id = p_group_id AND x.event_id = p_event_id AND x.deleted_at IS NULL
        GROUP BY p.person_id
      UNION ALL
      SELECT c.person_id, 'charged', c.amount
        FROM jsonb_to_recordset(p_charges) AS c(person_id uuid, amount bigint)
        WHERE c.amount > 0
      UNION ALL
      SELECT d.creditor_person_id, 'guest_held', sum(d.amount)::bigint
        FROM jsonb_to_recordset(p_guest_dues)
          AS d(guest_id uuid, creditor_person_id uuid, amount bigint)
        GROUP BY d.creditor_person_id) t
    CROSS JOIN (VALUES ('member', 1), ('event', -1)) AS s(account, sign);
  INSERT INTO public.event_guest_dues
      (group_id, event_id, guest_id, creditor_person_id, amount)
    SELECT p_group_id, p_event_id, d.guest_id, d.creditor_person_id, d.amount
    FROM jsonb_to_recordset(p_guest_dues)
      AS d(guest_id uuid, creditor_person_id uuid, amount bigint);
  RETURN v_entry;
END""",
    )
    # A correction is a new entry: the same lines with the opposite sign.
    _create_function(
        "ledger_reverse_entry(p_entry_id uuid, p_kind text, p_actor_person_id uuid)",
        "uuid",
        _PATH,
        """
DECLARE
  v_entry uuid;
BEGIN
  INSERT INTO public.ledger_entries
      (group_id, kind, event_id, transfer_id, debt_id, reverses_entry_id, actor_person_id)
    SELECT t.group_id, p_kind, t.event_id, t.transfer_id, t.debt_id, t.id, p_actor_person_id
    FROM public.ledger_entries t WHERE t.id = p_entry_id
    RETURNING id INTO STRICT v_entry;
  INSERT INTO public.ledger_lines (entry_id, group_id, account, person_id, amount)
    SELECT v_entry, l.group_id, l.account, l.person_id, -l.amount
    FROM public.ledger_lines l WHERE l.entry_id = p_entry_id;
  RETURN v_entry;
END""",
    )


def _create_public_writers() -> None:
    _create_function(
        "ledger_post_event(p_event_id uuid, p_charges jsonb, p_guest_dues jsonb)",
        "void",
        _DEFINER,
        f"""
DECLARE
  v_group uuid := public.app_current_group_id();
  v_me uuid;
BEGIN
  v_me := public.ledger_lock_event(p_event_id);
  IF NOT EXISTS (SELECT 1 FROM public.events e
      JOIN public.group_people p ON p.group_id = e.group_id AND p.id = v_me
      WHERE e.group_id = v_group AND e.id = p_event_id
      AND (e.organizer_person_id = v_me OR p.role = 'admin')) THEN
    RAISE EXCEPTION 'only the organizer or an admin posts an event'
      {_check("opendong_ledger_not_manager")};
  END IF;
  PERFORM public.ledger_write_event(v_group, p_event_id, v_me, p_charges, p_guest_dues);
END""",
    )
    # 0011 replaces this body: it adds the cover entries to v_entries and their reversals,
    # and after the snapshot is cleared the cover step and, last, the fund condition.
    _create_function(
        "ledger_reopen_event(p_event_id uuid)",
        "void",
        _DEFINER,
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
  v_entries := ARRAY({_unreversed("p_event_id", "v_group")});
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
      >= {MAX_OPEN_EVENTS} THEN
    RAISE EXCEPTION 'too many open events' {_check("opendong_reopen_limit")};
  END IF;
  FOREACH v_entry IN ARRAY v_entries LOOP
    PERFORM public.ledger_reverse_entry(v_entry, 'event_reversal', v_me);
  END LOOP;
  DELETE FROM public.event_guest_dues d
    WHERE d.group_id = v_group AND d.event_id = p_event_id;
  -- The status first: the child guard refuses attendance updates while finalized.
  UPDATE public.events e
    SET status = 'scheduled', finalized_at = NULL, updated_at = now()
    WHERE e.group_id = v_group AND e.id = p_event_id;
  UPDATE public.event_attendees a
    SET weight_permille_snapshot = NULL, bearer_person_id_snapshot = NULL
    WHERE a.group_id = v_group AND a.event_id = p_event_id;
END""",
    )
    # A due is the creditor's own statement: only they set or clear the mark.
    _create_function(
        "ledger_mark_guest_due(p_event_id uuid, p_due_id uuid, p_received boolean)",
        "void",
        _DEFINER,
        f"""
DECLARE
  v_group uuid := public.app_current_group_id();
  v_me uuid;
  v_creditor uuid;
BEGIN
  v_me := public.ledger_lock_event(p_event_id);
  SELECT d.creditor_person_id INTO v_creditor FROM public.event_guest_dues d
    WHERE d.group_id = v_group AND d.event_id = p_event_id AND d.id = p_due_id;
  IF NOT FOUND THEN
    RAISE EXCEPTION 'not found' {_check("opendong_ledger_not_found")};
  END IF;
  IF v_creditor <> v_me THEN
    RAISE EXCEPTION 'only the creditor marks a due' {_check("opendong_due_not_creditor")};
  END IF;
  IF p_received IS NULL THEN
    RAISE EXCEPTION 'received or not' {_check("opendong_post_input")};
  END IF;
  -- Idempotent: a second mark keeps the first time.
  UPDATE public.event_guest_dues d
    SET received_at = CASE WHEN p_received THEN COALESCE(d.received_at, now()) END
    WHERE d.id = p_due_id;
END""",
    )
    # The dong table of a finalized event is for whoever sees the event, while RLS shows a
    # caller only their own lines: member lines of the standing event entry, nothing else.
    op.execute(
        "CREATE FUNCTION public.app_event_posted_lines(p_event_id uuid) "
        "RETURNS TABLE (person_id uuid, component text, amount bigint) "
        f"LANGUAGE sql STABLE {_DEFINER} AS $$ "
        "SELECT l.person_id, l.component, abs(l.amount) "
        "FROM public.ledger_entries t JOIN public.ledger_lines l ON l.entry_id = t.id "
        "WHERE t.event_id = p_event_id AND t.group_id = public.app_current_group_id() "
        "AND t.kind = 'event' AND NOT EXISTS (SELECT 1 FROM public.ledger_entries r "
        "WHERE r.reverses_entry_id = t.id) AND l.account = 'member' "
        "AND (SELECT public.app_can_see_event(p_event_id)) $$"
    )


# ---------------------------------------------------------------- events_guard
_TRANSITION_TABLE = """      IF NEW.status <> OLD.status AND NOT (
           (OLD.status = 'draft' AND NEW.status IN ('scheduled', 'cancelled'))
           OR (OLD.status = 'scheduled' AND NEW.status IN ('cancelled', 'finalized'))) THEN
        RAISE EXCEPTION 'invalid event transition' USING ERRCODE = 'check_violation';
      END IF;"""

_READ_ONLY = f"""    IF OLD.status NOT IN {_OPEN} THEN
      RAISE EXCEPTION 'event is read-only' USING ERRCODE = 'check_violation';
    END IF;
{_TRANSITION_TABLE}"""

# The one way back. current_user is the owner only inside a definer function of the owner
# (or a migration). The standing entry must be reversed by this transaction; an event
# without a live expense never had one.
_REOPEN_ROW = "ARRAY['status', 'finalized_at', 'updated_at']"
_REOPEN_0010 = f"""    IF OLD.status = 'finalized' AND NEW.status = 'scheduled'
        AND current_user = 'opendong_owner' THEN
      IF NEW.finalized_at IS NOT NULL
          OR to_jsonb(NEW) - {_REOPEN_ROW}
            IS DISTINCT FROM to_jsonb(OLD) - {_REOPEN_ROW}
          OR EXISTS ({_unreversed("NEW.id", "NEW.group_id")})
          OR NOT (EXISTS (SELECT 1 FROM public.ledger_entries r
              WHERE r.group_id = NEW.group_id AND r.event_id = NEW.id
              AND r.kind = 'event_reversal'
              AND r.change_txid = pg_current_xact_id() AND r.created_at = now())
            OR NOT EXISTS ({_live_expense("NEW.id")})) THEN
        RAISE EXCEPTION 'event is read-only' USING ERRCODE = 'check_violation';
      END IF;
      RETURN NEW;
    END IF;
"""

# No API error: the server never attempts these.
_INSERT_0010 = f"""
    IF NEW.created_at IS DISTINCT FROM now() THEN
      RAISE EXCEPTION 'created_at is the time of the database'
        {_check("opendong_event_created_at")};
    END IF;
    IF NEW.finalized_at IS NOT NULL THEN
      RAISE EXCEPTION 'a new event is not finalized'
        {_check("opendong_event_finalized_at")};
    END IF;
    IF NEW.cancelled_at IS NOT NULL THEN
      RAISE EXCEPTION 'a new event is not cancelled'
        {_check("opendong_event_cancelled_at")};
    END IF;
    IF NEW.settled_at IS NOT NULL THEN
      RAISE EXCEPTION 'a new event is not settled'
        {_check("opendong_event_settled_at")};
    END IF;"""

_SNAPSHOT_CHECK = """SELECT 1 FROM public.event_attendees a WHERE a.event_id = NEW.id
        AND (a.weight_permille_snapshot IS NULL OR a.bearer_person_id_snapshot IS NULL)"""

# As 0007 has them.
_TIMESTAMPS = f"""    IF NEW.created_at IS DISTINCT FROM OLD.created_at THEN
      RAISE EXCEPTION 'created_at never changes'
        {_check("opendong_event_created_at")};
    END IF;
    -- The finalize below sets it; the caller's value of that update is ignored.
    IF NEW.finalized_at IS DISTINCT FROM OLD.finalized_at
        AND NOT (OLD.status = 'scheduled' AND NEW.status = 'finalized') THEN
      RAISE EXCEPTION 'only finalizing sets finalized_at'
        {_check("opendong_event_finalized_at")};
    END IF;
    IF NEW.cancelled_at IS DISTINCT FROM OLD.cancelled_at
        AND NOT (OLD.status <> 'cancelled' AND NEW.status = 'cancelled') THEN
      RAISE EXCEPTION 'only cancelling sets cancelled_at'
        {_check("opendong_event_cancelled_at")};
    END IF;
    -- E5 brings its own path.
    IF NEW.settled_at IS DISTINCT FROM OLD.settled_at THEN
      RAISE EXCEPTION 'settled_at cannot change'
        {_check("opendong_event_settled_at")};
    END IF;"""

_CANCELLED_AT_0010 = """    -- The database clock, whoever cancels: the service or a function.
    IF OLD.status <> 'cancelled' AND NEW.status = 'cancelled' THEN
      NEW.cancelled_at := now();
    END IF;
"""

# The commit check of a finalize (events_ledger_posted) reads "as it is now" only under read
# committed: an older snapshot would miss an expense committed meanwhile and let the event
# finalize without its entry.
_FINALIZE_BRANCH = "    IF OLD.status = 'scheduled' AND NEW.status = 'finalized' THEN\n"

_ELIGIBLE_BEARER = "p.kind = 'member' AND p.left_at IS NULL AND p.bearer_person_id = p.id"

_FINALIZE = f"""    IF OLD.status = 'scheduled' AND NEW.status = 'finalized' THEN
      IF EXISTS (
        {_SNAPSHOT_CHECK}) THEN
        RAISE EXCEPTION 'every attendance needs its snapshot' USING ERRCODE = 'check_violation';
      END IF;
      IF NOT EXISTS (SELECT 1 FROM public.event_attendees a WHERE a.event_id = NEW.id) THEN
        RAISE EXCEPTION 'a finalized event needs an attendance'
          {_check("opendong_finalize_attendees")};
      END IF;
      IF EXISTS (SELECT 1 FROM public.event_attendees a WHERE a.event_id = NEW.id
          AND NOT EXISTS (SELECT 1 FROM public.group_people p
            WHERE p.group_id = NEW.group_id AND p.id = a.bearer_person_id_snapshot
            AND {_ELIGIBLE_BEARER})) THEN
        RAISE EXCEPTION 'every bearer must be an eligible member'
          {_check("opendong_finalize_bearer")};
      END IF;
      IF EXISTS (SELECT 1 FROM public.event_guests g
          WHERE g.event_id = NEW.id AND g.mode = 'sponsor'
          AND NOT EXISTS (SELECT 1 FROM public.event_attendees a
            JOIN public.group_people p ON p.group_id = a.group_id AND p.id = a.person_id
            WHERE a.event_id = NEW.id AND a.person_id = g.sponsor_person_id
            AND {_ELIGIBLE_BEARER})) THEN
        RAISE EXCEPTION 'every sponsor must be an attending eligible member'
          {_check("opendong_finalize_sponsor")};
      END IF;
      -- The database clock; app/events/lifecycle.py has the same timezone.
      IF NEW.start_date > (clock_timestamp() AT TIME ZONE 'Asia/Tehran')::date THEN
        RAISE EXCEPTION 'the event has not started'
          {_check("opendong_finalize_date")};
      END IF;
      NEW.finalized_at := now();
    END IF;"""

_ORGANIZER = f"""  IF NOT EXISTS (SELECT 1 FROM public.group_people p
      WHERE p.group_id = NEW.group_id AND p.id = NEW.organizer_person_id
      AND p.kind = 'member' AND p.left_at IS NULL) THEN
    RAISE EXCEPTION 'the organizer must be an active member'
      {_check("opendong_organizer")};
  END IF;
  IF TG_OP = 'UPDATE' THEN
    IF NOT EXISTS (SELECT 1 FROM public.event_attendees a
        WHERE a.event_id = NEW.id AND a.person_id = NEW.organizer_person_id) THEN
      RAISE EXCEPTION 'a new organizer must attend the event'
        {_check("opendong_organizer")};
    END IF;
  END IF;"""


def _replace_guard(*, ledger: bool) -> None:
    """``events_guard()``: with ``ledger`` the body of 0010, else that of 0007, to the
    character."""
    on_insert = _INSERT_0010 if ledger else ""
    reopen = _REOPEN_0010 if ledger else ""
    cancelled = _CANCELLED_AT_0010 if ledger else ""
    finalize = _FINALIZE
    if ledger:
        assert _FINALIZE.startswith(_FINALIZE_BRANCH)  # noqa: S101 - a constant of this file
        finalize = _FINALIZE.replace(_FINALIZE_BRANCH, f"{_FINALIZE_BRANCH}{_READ_COMMITTED}\n", 1)
    op.execute(
        "CREATE OR REPLACE FUNCTION public.events_guard() RETURNS trigger "
        f"LANGUAGE plpgsql {_PATH} AS $$ "
        f"""
BEGIN
  IF TG_OP = 'DELETE' THEN
    IF OLD.status <> 'draft' THEN
      RAISE EXCEPTION 'only a draft event is deleted' USING ERRCODE = 'check_violation';
    END IF;
    RETURN OLD;
  END IF;
  IF TG_OP = 'INSERT' THEN
    IF NEW.status <> 'draft' THEN
      RAISE EXCEPTION 'an event starts as a draft' USING ERRCODE = 'check_violation';
    END IF;{on_insert}
  ELSE
    IF NEW.id <> OLD.id OR NEW.group_id <> OLD.group_id THEN
      RAISE EXCEPTION 'an event cannot move' USING ERRCODE = 'check_violation';
    END IF;
{reopen}{_READ_ONLY}
    -- Visibility depends on it: set by publishing and never otherwise.
    IF NEW.published_at IS DISTINCT FROM OLD.published_at
        AND NOT (OLD.status = 'draft' AND NEW.status = 'scheduled') THEN
      RAISE EXCEPTION 'only publishing sets published_at' USING ERRCODE = 'check_violation';
    END IF;
{_TIMESTAMPS}
{cancelled}{finalize}
    IF NEW.organizer_person_id = OLD.organizer_person_id THEN
      RETURN NEW;
    END IF;
  END IF;
{_ORGANIZER}
  RETURN NEW;
END $$"""
    )


# ---------------------------------------------------------------- policies and grants
def _create_policies() -> None:
    member = "group_id = app_current_group_id() AND (SELECT app_is_group_member())"
    me = "(SELECT app_current_person_id())"
    policies = {
        # The narrow rule "own rows". The lines policy never reads entries: no recursion.
        "ledger_lines": f"{member} AND person_id = {me}",
        "ledger_entries": f"{member} AND EXISTS (SELECT 1 FROM ledger_lines l "
        "WHERE l.group_id = ledger_entries.group_id AND l.entry_id = ledger_entries.id "
        f"AND l.person_id = {me})",
        "event_guest_dues": f"{member} AND app_can_see_event(event_id)",
    }
    for table, visible in policies.items():
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        # FORCE applies RLS to the owner too; the SECURITY DEFINER functions run as the owner.
        op.execute(
            f"CREATE POLICY {table}_owner ON {table} TO opendong_owner "
            "USING (true) WITH CHECK (true)"
        )
        op.execute(
            f"CREATE POLICY {table}_select ON {table} FOR SELECT TO opendong_app USING ({visible})"
        )
        # Read only: every write goes through a definer function.
        op.execute(f"GRANT SELECT ON {table} TO opendong_app")


# ---------------------------------------------------------------- backfill
_TO_POST = sa.text(
    "SELECT e.group_id, e.id FROM public.events e WHERE e.status = 'finalized' "
    "AND EXISTS (SELECT 1 FROM public.expenses x "
    "WHERE x.event_id = e.id AND x.deleted_at IS NULL) "
    "ORDER BY e.group_id, e.finalized_at, e.id"
)
_ATTENDANCES = sa.text(
    "SELECT person_id, weight_permille_snapshot, bearer_person_id_snapshot "
    "FROM public.event_attendees WHERE group_id = :g AND event_id = :e"
)
_GUESTS = sa.text(
    "SELECT id, weight_permille, mode, sponsor_person_id FROM public.event_guests "
    "WHERE group_id = :g AND event_id = :e"
)
_PAYMENTS = sa.text(
    "SELECT p.person_id, sum(p.amount) AS amount FROM public.expense_payers p "
    "JOIN public.expenses x ON x.event_id = p.event_id AND x.id = p.expense_id "
    "WHERE x.group_id = :g AND x.event_id = :e AND x.deleted_at IS NULL "
    "GROUP BY p.person_id"
)
_WRITE = sa.text(
    "SELECT public.ledger_write_event(:g, :e, NULL, "
    "CAST(CAST(:charges AS text) AS jsonb), CAST(CAST(:dues AS text) AS jsonb))"
)


def _backfill() -> None:
    """Post the events that were finalized before the ledger existed (no fund cover; a payer
    or bearer who has left since keeps the balance)."""
    bind = op.get_bind()
    for event in bind.execute(_TO_POST).all():
        keys = {"g": event.group_id, "e": event.id}
        result = dong_v1.compute(
            dong_v1.DongInput(
                attendances=[
                    dong_v1.Attendance(
                        a.person_id, a.weight_permille_snapshot, a.bearer_person_id_snapshot
                    )
                    for a in bind.execute(_ATTENDANCES, keys).all()
                ],
                guests=[
                    dong_v1.Guest(g.id, g.weight_permille, g.mode, g.sponsor_person_id)
                    for g in bind.execute(_GUESTS, keys).all()
                ],
                payments=[
                    dong_v1.Payment(p.person_id, int(p.amount))
                    for p in bind.execute(_PAYMENTS, keys).all()
                ],
            )
        )
        charges = [
            {"person_id": str(p.person_id), "amount": p.charged}
            for p in result.persons
            if p.charged > 0
        ]
        dues = [
            {
                "guest_id": str(d.guest_id),
                "creditor_person_id": str(d.creditor_person_id),
                "amount": d.amount,
            }
            for d in result.guest_dues
        ]
        bind.execute(_WRITE, keys | {"charges": json.dumps(charges), "dues": json.dumps(dues)})
    # Check now: a later migration of the same transaction could not alter a table with
    # pending trigger events.
    balanced = "public.ledger_entries_balanced, public.ledger_lines_balanced"
    op.execute(f"SET CONSTRAINTS {balanced} IMMEDIATE")
    op.execute(f"SET CONSTRAINTS {balanced} DEFERRED")


def upgrade() -> None:
    # No event or expense may change between the backfill and the commit.
    op.execute("LOCK TABLE events, expenses, expense_payers IN SHARE ROW EXCLUSIVE MODE")
    _create_tables()
    _create_journal_guards()
    _create_internal_writers()
    _create_public_writers()
    # A trigger fires without EXECUTE; the internal writers are for the owner alone.
    for signature, for_app in NEW_FUNCTIONS:
        op.execute(f"REVOKE ALL ON FUNCTION public.{signature} FROM PUBLIC")
        if for_app:
            op.execute(f"GRANT EXECUTE ON FUNCTION public.{signature} TO opendong_app")
    _create_journal_triggers()
    _create_policies()
    # CREATE OR REPLACE keeps the owner and the revoke of 0007.
    _replace_guard(ledger=True)
    op.execute(
        "CREATE CONSTRAINT TRIGGER events_ledger_posted AFTER INSERT OR UPDATE ON events "
        "DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION events_ledger_posted()"
    )
    _backfill()


_REFUSE_WITH_LEDGER = """
DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM public.ledger_entries)
      OR EXISTS (SELECT 1 FROM public.event_guest_dues) THEN
    RAISE EXCEPTION 'cannot downgrade 0010_ledger: the ledger is not empty. '
      'Balances and guest dues would be lost. Nothing was changed.';
  END IF;
END $$"""


def downgrade() -> None:
    # Nothing may be posted between the check and the end of the transaction.
    op.execute("LOCK TABLE events, ledger_entries, event_guest_dues IN ACCESS EXCLUSIVE MODE")
    op.execute(_REFUSE_WITH_LEDGER)
    op.execute("DROP TRIGGER events_ledger_posted ON events")
    _replace_guard(ledger=False)
    # One statement: the policy of ledger_entries depends on ledger_lines.
    op.execute(f"DROP TABLE {', '.join(reversed(TABLES))}")
    op.execute("ALTER TABLE event_guests DROP CONSTRAINT event_guests_in_event")
    for signature, _ in NEW_FUNCTIONS:
        op.execute(f"DROP FUNCTION public.{signature}")
