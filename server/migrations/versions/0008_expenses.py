"""Expenses: payers, lines, revisions and the database guards of the money rules.

Design: docs/adr/0006-expenses-receipts.md (with the amendment of 2026-11-27: a named payer is
an editor). Run as ``opendong_owner``. Receipts are 0009.

- Four tables with forced RLS. The application role cannot write ``expense_revisions`` and
  cannot delete an expense.
- ``expenses_guard`` and ``expense_children_guard`` (invoker triggers) make every change of an
  expense or of a row below it a new version, written once per transaction, in a scheduled
  event, by someone the UPDATE policy lets through.
- ``expense_commit`` (deferred, definer) checks the sums, the payers and the limits when the
  transaction commits and writes the revision.
- Four definer guards keep every payer of a live expense in a draft or scheduled event
  attending and an active member, and keep such an event from being cancelled.

``expense_children_guard`` already knows the rules of receipt rows, so 0009 only attaches it.
0009 replaces ``expense_commit`` and ``app_expense_list_extras``.

The downgrade drops the tables, triggers and functions; expense data is lost.

Revision ID: 0008_expenses
Revises: 0007_events_hardening
"""

# ruff: noqa: S608 - every statement is built only from the constants of this file.

from alembic import op

revision = "0008_expenses"
down_revision = "0007_events_hardening"
branch_labels = None
depends_on = None

TABLES = ("expenses", "expense_payers", "expense_lines", "expense_revisions")
_CHILD_TABLES = ("expense_payers", "expense_lines")

# (signature, executable by the application)
FUNCTIONS = (
    ("expenses_guard()", False),
    ("expense_children_guard()", False),
    ("expense_commit()", False),
    ("event_attendees_keep_payers()", False),
    ("group_people_keep_payers()", False),
    ("users_keep_payers()", False),
    ("events_keep_expenses()", False),
    ("app_expense_list_extras(uuid)", True),
    ("my_expense_paid_export()", True),
    ("my_expense_entry_export()", True),
)
# The triggers on tables of earlier migrations; those of the new tables go with them.
_OUTER_TRIGGERS = (
    ("event_attendees_keep_payers", "event_attendees"),
    ("group_people_keep_payers", "group_people"),
    ("users_keep_payers", "users"),
    ("events_keep_expenses", "events"),
)

_PATH = "SET search_path = pg_catalog, public, pg_temp"
_DEFINER = f"SECURITY DEFINER {_PATH}"

_CATEGORIES = (
    "'food', 'drinks', 'groceries', 'transport', 'fuel', 'accommodation', 'tickets', "
    "'entertainment', 'supplies', 'other'"
)
_ACTIONS = "'created', 'updated', 'deleted', 'receipt_added', 'receipt_removed'"
_MAX = 1_000_000_000_000


def _check(name: str) -> str:
    """The ``USING`` of a named check violation; app/errors.py maps the name to an API error."""
    return f"USING ERRCODE = 'check_violation', CONSTRAINT = '{name}'"


_UNNAMED = "USING ERRCODE = 'check_violation'"

# Each query of a guard has to see what was committed while it waited for a lock. Under an
# older snapshot a concurrent payer could stay hidden. No API error: a 500.
_READ_COMMITTED = """  IF current_setting('transaction_isolation') <> 'read committed' THEN
    RAISE EXCEPTION 'this write needs the read committed isolation level';
  END IF;"""


def _create_tables() -> None:
    op.execute(
        "CREATE TABLE expenses ("
        "id uuid NOT NULL, "
        "group_id uuid NOT NULL, "
        "event_id uuid NOT NULL, "
        "title text NOT NULL CHECK (char_length(title) BETWEEN 1 AND 64), "
        f"category text NOT NULL CHECK (category IN ({_CATEGORIES})), "
        "kind text NOT NULL CHECK (kind IN ('lump', 'itemised')), "
        f"amount bigint NOT NULL CHECK (amount BETWEEN 1 AND {_MAX}), "
        f"adjustment bigint NOT NULL DEFAULT 0 CHECK (adjustment BETWEEN -{_MAX} AND {_MAX}), "
        "created_by_person_id uuid NOT NULL, "
        "create_hash bytea NOT NULL CHECK (octet_length(create_hash) = 32), "
        "version integer NOT NULL CHECK (version >= 1), "
        f"change_action text NOT NULL CHECK (change_action IN ({_ACTIONS})), "
        "change_txid xid8 NOT NULL, "
        "created_at timestamptz NOT NULL DEFAULT now(), "
        "updated_at timestamptz NOT NULL DEFAULT now(), "
        "deleted_at timestamptz, "
        # An id is unique inside one event only: it reveals nothing about other events.
        "PRIMARY KEY (event_id, id), "
        "CONSTRAINT expenses_in_group UNIQUE (group_id, event_id, id), "
        "CONSTRAINT expenses_event FOREIGN KEY (group_id, event_id) "
        "REFERENCES events (group_id, id), "
        "CONSTRAINT expenses_creator FOREIGN KEY (group_id, created_by_person_id) "
        "REFERENCES group_people (group_id, id), "
        "CONSTRAINT expenses_adjustment_kind CHECK (kind = 'itemised' OR adjustment = 0))"
    )
    op.execute("CREATE INDEX expenses_event_created ON expenses (event_id, created_at DESC, id)")
    # No foreign key to event_attendees: the payers of a deleted expense pin no attendance.
    op.execute(
        "CREATE TABLE expense_payers ("
        "group_id uuid NOT NULL, "
        "event_id uuid NOT NULL, "
        "expense_id uuid NOT NULL, "
        "person_id uuid NOT NULL, "
        f"amount bigint NOT NULL CHECK (amount BETWEEN 1 AND {_MAX}), "
        "PRIMARY KEY (event_id, expense_id, person_id), "
        "CONSTRAINT expense_payers_expense FOREIGN KEY (group_id, event_id, expense_id) "
        "REFERENCES expenses (group_id, event_id, id), "
        "CONSTRAINT expense_payers_person FOREIGN KEY (group_id, person_id) "
        "REFERENCES group_people (group_id, id))"
    )
    op.execute("CREATE INDEX expense_payers_person ON expense_payers (group_id, person_id)")
    op.execute(
        "CREATE TABLE expense_lines ("
        "id uuid PRIMARY KEY, "
        "group_id uuid NOT NULL, "
        "event_id uuid NOT NULL, "
        "expense_id uuid NOT NULL, "
        "position integer NOT NULL CHECK (position BETWEEN 1 AND 100), "
        "name text NOT NULL CHECK (char_length(name) BETWEEN 1 AND 64), "
        f"amount bigint NOT NULL CHECK (amount BETWEEN 1 AND {_MAX}), "
        "quantity integer CHECK (quantity BETWEEN 1 AND 100000), "
        f"unit_price bigint CHECK (unit_price BETWEEN 1 AND {_MAX}), "
        "CONSTRAINT expense_lines_in_expense UNIQUE (group_id, event_id, expense_id, id), "
        # Deferred, so one statement or several may reorder the lines.
        "CONSTRAINT expense_lines_position UNIQUE (event_id, expense_id, position) "
        "DEFERRABLE INITIALLY DEFERRED, "
        "CONSTRAINT expense_lines_expense FOREIGN KEY (group_id, event_id, expense_id) "
        "REFERENCES expenses (group_id, event_id, id), "
        # At most 10^5 x 10^12, which fits into bigint.
        "CONSTRAINT expense_lines_product CHECK (quantity IS NULL OR unit_price IS NULL "
        "OR quantity * unit_price = amount))"
    )
    op.execute(
        "CREATE TABLE expense_revisions ("
        "group_id uuid NOT NULL, "
        "event_id uuid NOT NULL, "
        "expense_id uuid NOT NULL, "
        "version integer NOT NULL CHECK (version >= 1), "
        f"action text NOT NULL CHECK (action IN ({_ACTIONS})), "
        "actor_person_id uuid NOT NULL, "
        "at timestamptz NOT NULL, "
        "snapshot jsonb NOT NULL, "
        "PRIMARY KEY (event_id, expense_id, version), "
        "CONSTRAINT expense_revisions_expense FOREIGN KEY (group_id, event_id, expense_id) "
        "REFERENCES expenses (group_id, event_id, id), "
        "CONSTRAINT expense_revisions_actor FOREIGN KEY (group_id, actor_person_id) "
        "REFERENCES group_people (group_id, id))"
    )
    op.execute(
        "CREATE INDEX expense_revisions_actor ON expense_revisions (group_id, actor_person_id)"
    )


def _create_function(signature: str, returns: str, options: str, body: str) -> None:
    op.execute(
        f"CREATE FUNCTION public.{signature} RETURNS {returns} "
        f"LANGUAGE plpgsql {options} AS $$ {body} $$"
    )


def _create_write_guards() -> None:
    _create_function(
        "expenses_guard()",
        "trigger",
        _PATH,
        f"""
DECLARE
  v_status text;
BEGIN
{_READ_COMMITTED}
  -- The group, then the event: the lock order of the service, also for a writer that skips
  -- it. On an UPDATE the expense row is locked already, before any row trigger runs.
  PERFORM 1 FROM public.groups g WHERE g.id = NEW.group_id FOR NO KEY UPDATE;
  -- One writer per event at a time. An event the caller cannot read counts as read-only.
  SELECT e.status INTO v_status FROM public.events e
    WHERE e.group_id = NEW.group_id AND e.id = NEW.event_id FOR UPDATE;
  IF v_status IS DISTINCT FROM 'scheduled' THEN
    RAISE EXCEPTION 'expenses change only while the event is scheduled'
      {_check("opendong_expense_not_editable")};
  END IF;
  IF TG_OP = 'INSERT' THEN
    IF NEW.version <> 1 OR NEW.change_action <> 'created' OR NEW.deleted_at IS NOT NULL THEN
      RAISE EXCEPTION 'a new expense is version 1, created and not deleted' {_UNNAMED};
    END IF;
    NEW.created_at := now();
  ELSE
    -- The UPDATE policy judged the editor with the snapshot of the statement, which can be
    -- older than the row if the writer did not lock the event first. This new query applies
    -- the same policy to what is committed now, before anything below the row changes.
    PERFORM 1 FROM public.expenses x
      WHERE x.event_id = OLD.event_id AND x.id = OLD.id FOR NO KEY UPDATE;
    IF NOT FOUND THEN
      RAISE EXCEPTION 'the caller may not change this expense'
        USING ERRCODE = 'insufficient_privilege';
    END IF;
    IF NEW.id <> OLD.id OR NEW.group_id <> OLD.group_id OR NEW.event_id <> OLD.event_id
        OR NEW.created_by_person_id <> OLD.created_by_person_id
        OR NEW.create_hash IS DISTINCT FROM OLD.create_hash
        OR NEW.created_at IS DISTINCT FROM OLD.created_at THEN
      RAISE EXCEPTION 'these columns of an expense never change' {_UNNAMED};
    END IF;
    IF OLD.deleted_at IS NOT NULL THEN
      RAISE EXCEPTION 'a deleted expense is final' {_UNNAMED};
    END IF;
    -- updated_at too: a transaction id can come back after a dump is restored elsewhere.
    IF OLD.change_txid = pg_current_xact_id() AND OLD.updated_at = now() THEN
      RAISE EXCEPTION 'an expense is written once per transaction' {_UNNAMED};
    END IF;
    IF NEW.version IS DISTINCT FROM OLD.version + 1 THEN
      RAISE EXCEPTION 'every write is the next version' {_UNNAMED};
    END IF;
    IF NEW.change_action = 'created'
        OR (NEW.change_action = 'deleted') IS DISTINCT FROM (NEW.deleted_at IS NOT NULL) THEN
      RAISE EXCEPTION 'the action does not fit the change' {_UNNAMED};
    END IF;
    IF NEW.change_action <> 'updated'
        AND (NEW.title, NEW.category, NEW.kind, NEW.amount, NEW.adjustment)
          IS DISTINCT FROM (OLD.title, OLD.category, OLD.kind, OLD.amount, OLD.adjustment) THEN
      RAISE EXCEPTION 'only an update changes the content' {_UNNAMED};
    END IF;
    IF NEW.change_action IN ('updated', 'receipt_added') AND NEW.version > 200 THEN
      RAISE EXCEPTION 'too many versions of one expense'
        {_check("opendong_expense_revisions")};
    END IF;
    IF NEW.deleted_at IS NOT NULL THEN
      NEW.deleted_at := now();
    END IF;
  END IF;
  -- No timestamp is taken from the caller.
  NEW.change_txid := pg_current_xact_id();
  NEW.updated_at := now();
  RETURN NEW;
END""",
    )
    # The receipt branches are for 0009, which only has to attach the trigger.
    _create_function(
        "expense_children_guard()",
        "trigger",
        _PATH,
        f"""
DECLARE
  v_row record;
  v_action text;
  v_status text;
BEGIN
  IF TG_OP = 'DELETE' THEN
    v_row := OLD;
  ELSE
    v_row := NEW;
  END IF;
  IF TG_OP = 'UPDATE' THEN
    IF NEW.group_id <> OLD.group_id OR NEW.event_id <> OLD.event_id
        OR NEW.expense_id <> OLD.expense_id THEN
      RAISE EXCEPTION 'a row cannot move to another expense' {_UNNAMED};
    END IF;
    IF TG_TABLE_NAME = 'expense_payers' THEN
      IF NEW.person_id <> OLD.person_id THEN
        RAISE EXCEPTION 'a payer row keeps its person' {_UNNAMED};
      END IF;
    ELSE
      IF NEW.id <> OLD.id THEN
        RAISE EXCEPTION 'a row keeps its id' {_UNNAMED};
      END IF;
    END IF;
  END IF;
  -- The permission to change a child is the permission to write its expense, in this very
  -- transaction; that write is a new version and so gets a revision.
  SELECT x.change_action INTO v_action FROM public.expenses x
    WHERE x.group_id = v_row.group_id AND x.event_id = v_row.event_id
    AND x.id = v_row.expense_id
    AND x.change_txid = pg_current_xact_id() AND x.updated_at = now();
  IF v_action IS NULL THEN
    RAISE EXCEPTION 'a row changes only together with its expense' {_UNNAMED};
  END IF;
  SELECT e.status INTO v_status FROM public.events e
    WHERE e.group_id = v_row.group_id AND e.id = v_row.event_id;
  IF v_status IS DISTINCT FROM 'scheduled' THEN
    RAISE EXCEPTION 'expenses change only while the event is scheduled'
      {_check("opendong_expense_not_editable")};
  END IF;
  IF TG_TABLE_NAME IN ('expense_payers', 'expense_lines') THEN
    IF v_action NOT IN ('created', 'updated') THEN
      RAISE EXCEPTION 'this change of the expense touches no such row' {_UNNAMED};
    END IF;
  ELSIF TG_OP = 'INSERT' THEN
    IF v_action <> 'receipt_added' THEN
      RAISE EXCEPTION 'this change of the expense adds no receipt' {_UNNAMED};
    END IF;
  ELSIF TG_OP = 'DELETE' THEN
    IF v_action NOT IN ('receipt_removed', 'deleted') THEN
      RAISE EXCEPTION 'this change of the expense removes no receipt' {_UNNAMED};
    END IF;
  ELSE
    -- Only the foreign key action of a removed line: line_id becomes NULL.
    IF v_action <> 'updated' OR to_jsonb(NEW) ->> 'line_id' IS NOT NULL
        OR to_jsonb(NEW) - 'line_id' <> to_jsonb(OLD) - 'line_id' THEN
      RAISE EXCEPTION 'a receipt does not change' {_UNNAMED};
    END IF;
  END IF;
  IF TG_OP = 'DELETE' THEN
    RETURN OLD;
  END IF;
  RETURN NEW;
END""",
    )


def _create_commit_check() -> None:
    # Fired once per changed row, and every run does the whole check: between two runs (with
    # SET CONSTRAINTS toggled) a payer row can be gone for a moment, and then no guard keeps
    # the attendance or the membership of that person. A run must not trust an earlier one.
    _create_function(
        "expense_commit()",
        "trigger",
        _DEFINER,
        f"""
DECLARE
  v_group uuid;
  v_event uuid;
  v_id uuid;
  v_expense public.expenses%ROWTYPE;
  v_snapshot jsonb;
  v_actor uuid;
  v_payers bigint;
  v_paid numeric;
  v_lines bigint;
  v_line_sum numeric;
  v_members bigint;
  v_live bigint;
  v_rows bigint;
BEGIN
  IF TG_TABLE_NAME = 'expenses' THEN
    v_group := NEW.group_id;
    v_event := NEW.event_id;
    v_id := NEW.id;
  ELSIF TG_OP = 'DELETE' THEN
    v_group := OLD.group_id;
    v_event := OLD.event_id;
    v_id := OLD.expense_id;
  ELSE
    v_group := NEW.group_id;
    v_event := NEW.event_id;
    v_id := NEW.expense_id;
  END IF;
  SELECT * INTO v_expense FROM public.expenses x
    WHERE x.group_id = v_group AND x.event_id = v_event AND x.id = v_id;
  IF NOT FOUND THEN
    RETURN NULL;
  END IF;
  -- No receipt table yet, so such a version would record a change that cannot have happened.
  -- The body of 0009 judges these actions against the receipt rows instead. No API error:
  -- the server does not attempt them.
  IF v_expense.change_action IN ('receipt_added', 'receipt_removed') THEN
    RAISE EXCEPTION 'there are no receipts yet' {_check("opendong_expense_receipt_action")};
  END IF;

  IF v_expense.deleted_at IS NULL THEN
    SELECT count(*), COALESCE(sum(p.amount), 0) INTO v_payers, v_paid
      FROM public.expense_payers p WHERE p.event_id = v_event AND p.expense_id = v_id;
    SELECT count(*), COALESCE(sum(l.amount), 0) INTO v_lines, v_line_sum
      FROM public.expense_lines l WHERE l.event_id = v_event AND l.expense_id = v_id;
    IF v_payers NOT BETWEEN 1 AND 20 OR v_paid <> v_expense.amount
        OR (v_expense.kind = 'lump' AND v_lines <> 0)
        OR (v_expense.kind = 'itemised' AND (v_lines NOT BETWEEN 1 AND 100
          OR v_line_sum + v_expense.adjustment <> v_expense.amount)) THEN
      RAISE EXCEPTION 'the amounts of the expense do not add up'
        {_check("opendong_expense_sum")};
    END IF;
    -- The lock: a leave either waits for this transaction and then sees the payer, or it
    -- committed first and its person is no longer found here.
    SELECT count(*) INTO v_members FROM (
      SELECT g.id FROM public.group_people g
      WHERE g.group_id = v_group AND g.kind = 'member' AND g.left_at IS NULL
      AND g.user_id IS NOT NULL
      AND g.id IN (SELECT p.person_id FROM public.expense_payers p
        WHERE p.event_id = v_event AND p.expense_id = v_id)
      ORDER BY g.id FOR SHARE) locked;
    -- A direct deletion of an account changes no person row, it only locks them. This later
    -- statement sees a deletion that the lock above waited for. No lock on users: another
    -- lock order could deadlock.
    IF EXISTS (SELECT 1 FROM public.expense_payers p
        JOIN public.group_people g ON g.group_id = p.group_id AND g.id = p.person_id
        JOIN public.users u ON u.id = g.user_id
        WHERE p.event_id = v_event AND p.expense_id = v_id AND u.deleted_at IS NOT NULL) THEN
      RAISE EXCEPTION 'the account of a payer must not be deleted'
        {_check("opendong_expense_payer")};
    END IF;
    IF v_members <> v_payers OR EXISTS (
        SELECT 1 FROM public.expense_payers p
        WHERE p.event_id = v_event AND p.expense_id = v_id
        AND NOT EXISTS (SELECT 1 FROM public.event_attendees a
          WHERE a.event_id = v_event AND a.person_id = p.person_id)) THEN
      RAISE EXCEPTION 'a payer is an attending member with an account'
        {_check("opendong_expense_payer")};
    END IF;
    -- Only a new row raises either count: expenses_guard lets no deleted expense become live
    -- again and no expense move to another event. Every INSERT queues its own run, which
    -- sees all rows there are by then.
    IF TG_TABLE_NAME = 'expenses' AND TG_OP = 'INSERT' THEN
      SELECT count(*) FILTER (WHERE x.deleted_at IS NULL), count(*) INTO v_live, v_rows
        FROM public.expenses x WHERE x.event_id = v_event;
      IF v_live > 300 OR v_rows > 1000 THEN
        RAISE EXCEPTION 'too many expenses in one event' {_check("opendong_expense_limit")};
      END IF;
    END IF;
  END IF;

  v_actor := public.app_current_person_id();
  IF v_actor IS NULL THEN
    RAISE EXCEPTION 'a change of an expense needs an actor';
  END IF;
  v_snapshot := jsonb_build_object(
    'title', v_expense.title,
    'category', v_expense.category,
    'kind', v_expense.kind,
    'amount', v_expense.amount,
    'adjustment', v_expense.adjustment,
    'payers', COALESCE((SELECT jsonb_agg(
        jsonb_build_object('person_id', p.person_id, 'amount', p.amount) ORDER BY p.person_id)
      FROM public.expense_payers p
      WHERE p.event_id = v_event AND p.expense_id = v_id), '[]'::jsonb),
    'lines', COALESCE((SELECT jsonb_agg(
        jsonb_build_object('id', l.id, 'name', l.name, 'amount', l.amount,
          'quantity', l.quantity, 'unit_price', l.unit_price) ORDER BY l.position)
      FROM public.expense_lines l
      WHERE l.event_id = v_event AND l.expense_id = v_id), '[]'::jsonb),
    'receipts', '[]'::jsonb);
  -- A second run of the same version happens only after SET CONSTRAINTS ... IMMEDIATE; no
  -- other transaction reaches this row, because any later change is a new version.
  INSERT INTO public.expense_revisions AS r
      (group_id, event_id, expense_id, version, action, actor_person_id, at, snapshot)
    VALUES (v_group, v_event, v_id, v_expense.version, v_expense.change_action, v_actor,
      now(), v_snapshot)
    ON CONFLICT (event_id, expense_id, version) DO UPDATE
      SET action = EXCLUDED.action, actor_person_id = EXCLUDED.actor_person_id,
        at = EXCLUDED.at, snapshot = EXCLUDED.snapshot
      WHERE r.snapshot IS DISTINCT FROM EXCLUDED.snapshot;
  RETURN NULL;
END""",
    )


def _create_payer_guards() -> None:
    # Definer: row visibility must not let them pass. A row trigger sees the rows already
    # changed by the same statement, under which an invoker could have lost its view.
    _create_function(
        "event_attendees_keep_payers()",
        "trigger",
        _DEFINER,
        f"""
BEGIN
{_READ_COMMITTED}
  IF TG_OP = 'UPDATE' THEN
    IF NEW.person_id = OLD.person_id AND NEW.event_id = OLD.event_id THEN
      RETURN NEW;
    END IF;
  END IF;
  IF EXISTS (SELECT 1 FROM public.expense_payers p
      JOIN public.expenses x ON x.event_id = p.event_id AND x.id = p.expense_id
      WHERE p.event_id = OLD.event_id AND p.person_id = OLD.person_id
      AND x.deleted_at IS NULL) THEN
    RAISE EXCEPTION 'a payer of an expense keeps the attendance'
      {_check("opendong_attendee_is_payer")};
  END IF;
  IF TG_OP = 'DELETE' THEN
    RETURN OLD;
  END IF;
  RETURN NEW;
END""",
    )
    pays_in_open_event = """SELECT 1 FROM public.expense_payers p
      JOIN public.expenses x ON x.event_id = p.event_id AND x.id = p.expense_id
      JOIN public.events e ON e.id = x.event_id
      WHERE x.deleted_at IS NULL AND e.status IN ('draft', 'scheduled')"""
    _create_function(
        "group_people_keep_payers()",
        "trigger",
        _DEFINER,
        f"""
BEGIN
{_READ_COMMITTED}
  -- Only an active member with an account can be a payer; staying one changes nothing.
  IF OLD.kind <> 'member' OR OLD.left_at IS NOT NULL OR OLD.user_id IS NULL
      OR (NEW.kind = 'member' AND NEW.left_at IS NULL
        AND NEW.user_id IS NOT DISTINCT FROM OLD.user_id) THEN
    RETURN NEW;
  END IF;
  IF EXISTS ({pays_in_open_event}
      AND p.group_id = OLD.group_id AND p.person_id = OLD.id) THEN
    RAISE EXCEPTION 'a payer of an expense stays a member'
      {_check("opendong_member_is_payer")};
  END IF;
  RETURN NEW;
END""",
    )
    _create_function(
        "users_keep_payers()",
        "trigger",
        _DEFINER,
        f"""
BEGIN
{_READ_COMMITTED}
  IF OLD.deleted_at IS NOT NULL OR NEW.deleted_at IS NULL THEN
    RETURN NEW;
  END IF;
  -- Waits for a commit check that holds one of these rows FOR SHARE; the query below is a
  -- later statement and so sees the payer it committed. The service has left every group by
  -- now, so this locks nothing there.
  PERFORM 1 FROM public.group_people
    WHERE user_id = OLD.id AND kind = 'member' AND left_at IS NULL FOR NO KEY UPDATE;
  IF EXISTS ({pays_in_open_event}
      AND (p.group_id, p.person_id) IN (SELECT g.group_id, g.id FROM public.group_people g
        WHERE g.user_id = OLD.id)) THEN
    RAISE EXCEPTION 'a payer of an expense keeps the account'
      {_check("opendong_member_is_payer")};
  END IF;
  RETURN NEW;
END""",
    )
    _create_function(
        "events_keep_expenses()",
        "trigger",
        _DEFINER,
        f"""
BEGIN
{_READ_COMMITTED}
  IF NEW.status = 'cancelled' AND OLD.status <> 'cancelled' AND EXISTS (
      SELECT 1 FROM public.expenses x
      WHERE x.event_id = OLD.id AND x.deleted_at IS NULL) THEN
    RAISE EXCEPTION 'an event with expenses is not cancelled'
      {_check("opendong_event_has_expenses")};
  END IF;
  RETURN NEW;
END""",
    )


def _create_readers() -> None:
    # The visibility rule runs once for the whole event, not once per counted row.
    op.execute(
        "CREATE FUNCTION public.app_expense_list_extras(p_event_id uuid) "
        "RETURNS TABLE (expense_id uuid, payers jsonb, line_count integer, "
        f"receipt_count integer) LANGUAGE sql STABLE {_DEFINER} AS $$ "
        "SELECT x.id, "
        "COALESCE((SELECT jsonb_agg(jsonb_build_object('person_id', p.person_id, "
        "'amount', p.amount) ORDER BY p.person_id) FROM public.expense_payers p "
        "WHERE p.event_id = x.event_id AND p.expense_id = x.id), '[]'::jsonb), "
        "(SELECT count(*)::integer FROM public.expense_lines l "
        "WHERE l.event_id = x.event_id AND l.expense_id = x.id), "
        "0 "
        "FROM public.expenses x "
        "WHERE x.event_id = p_event_id AND x.group_id = public.app_current_group_id() "
        "AND (SELECT public.app_can_see_event(p_event_id)) $$"
    )
    # Every membership of the caller, also left ones; nobody else's id, name or amount.
    op.execute(
        "CREATE FUNCTION public.my_expense_paid_export() "
        "RETURNS TABLE (group_id uuid, event_id uuid, expense_id uuid, title text, "
        "category text, my_amount bigint, created_at timestamptz, deleted_at timestamptz) "
        f"LANGUAGE sql STABLE {_DEFINER} AS $$ "
        "SELECT x.group_id, x.event_id, x.id, x.title, x.category, p.amount, "
        "x.created_at, x.deleted_at "
        "FROM public.group_people me "
        "JOIN public.expense_payers p ON p.group_id = me.group_id AND p.person_id = me.id "
        "JOIN public.expenses x ON x.event_id = p.event_id AND x.id = p.expense_id "
        "WHERE me.user_id = public.app_current_user_id() "
        "ORDER BY x.created_at, x.event_id, x.id $$"
    )
    # The content is cut down here, so the function never returns another payer.
    op.execute(
        "CREATE FUNCTION public.my_expense_entry_export() "
        "RETURNS TABLE (group_id uuid, event_id uuid, expense_id uuid, version integer, "
        "action text, at timestamptz, content jsonb) "
        f"LANGUAGE sql STABLE {_DEFINER} AS $$ "
        "SELECT r.group_id, r.event_id, r.expense_id, r.version, r.action, r.at, "
        "CASE WHEN r.action IN ('created', 'updated') THEN jsonb_build_object("
        "'title', r.snapshot -> 'title', 'category', r.snapshot -> 'category', "
        "'kind', r.snapshot -> 'kind', 'amount', r.snapshot -> 'amount', "
        "'adjustment', r.snapshot -> 'adjustment', "
        "'lines', COALESCE((SELECT jsonb_agg(t.line - 'id' ORDER BY t.position) "
        "FROM jsonb_array_elements(r.snapshot -> 'lines') "
        "WITH ORDINALITY AS t(line, position)), '[]'::jsonb), "
        "'my_paid_amount', (SELECT t.payer -> 'amount' "
        "FROM jsonb_array_elements(r.snapshot -> 'payers') AS t(payer) "
        "WHERE t.payer ->> 'person_id' = me.id::text)) END "
        "FROM public.group_people me "
        "JOIN public.expense_revisions r "
        "ON r.group_id = me.group_id AND r.actor_person_id = me.id "
        "WHERE me.user_id = public.app_current_user_id() "
        "ORDER BY r.at, r.event_id, r.expense_id, r.version $$"
    )


def _create_triggers() -> None:
    op.execute(
        "CREATE TRIGGER expenses_guard BEFORE INSERT OR UPDATE ON expenses "
        "FOR EACH ROW EXECUTE FUNCTION expenses_guard()"
    )
    for table in _CHILD_TABLES:
        op.execute(
            f"CREATE TRIGGER {table}_guard BEFORE INSERT OR UPDATE OR DELETE ON {table} "
            "FOR EACH ROW EXECUTE FUNCTION expense_children_guard()"
        )
    # On every table, so that SET CONSTRAINTS ... IMMEDIATE can only make the check stricter:
    # a later change of any of these rows fires it again.
    for table in TABLES[:3]:
        events = "INSERT OR UPDATE" if table == "expenses" else "INSERT OR UPDATE OR DELETE"
        op.execute(
            f"CREATE CONSTRAINT TRIGGER {table}_commit AFTER {events} ON {table} "
            "DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION expense_commit()"
        )
    for name, table, events in (
        ("event_attendees_keep_payers", "event_attendees", "DELETE OR UPDATE OF person_id, "),
        ("group_people_keep_payers", "group_people", "UPDATE OF left_at, kind, user_id"),
        ("users_keep_payers", "users", "UPDATE OF deleted_at"),
        ("events_keep_expenses", "events", "UPDATE OF status"),
    ):
        # "event_attendees_guard", which locks the event, fires first: names order triggers.
        events += "event_id" if events.endswith(", ") else ""
        op.execute(
            f"CREATE TRIGGER {name} BEFORE {events} ON {table} "
            f"FOR EACH ROW EXECUTE FUNCTION {name}()"
        )


def _create_policies() -> None:
    visible = (
        "group_id = app_current_group_id() AND (SELECT app_is_group_member()) "
        "AND app_can_see_event(event_id)"
    )
    me = "(SELECT app_current_person_id())"
    # The creator, the organizer, an admin or a named payer. The subqueries run under the
    # caller's RLS and see the payer rows as they were before the statement. The policies of
    # expense_payers do not read expenses, so there is no recursion.
    editor = (
        f"(expenses.created_by_person_id = {me} "
        "OR EXISTS (SELECT 1 FROM events ev WHERE ev.group_id = expenses.group_id "
        f"AND ev.id = expenses.event_id AND ev.organizer_person_id = {me}) "
        "OR EXISTS (SELECT 1 FROM group_people gp WHERE gp.group_id = expenses.group_id "
        f"AND gp.id = {me} AND gp.role = 'admin') "
        "OR EXISTS (SELECT 1 FROM expense_payers pp WHERE pp.group_id = expenses.group_id "
        "AND pp.event_id = expenses.event_id AND pp.expense_id = expenses.id "
        f"AND pp.person_id = {me}))"
    )
    policies: dict[str, dict[str, str]] = {
        "expenses": {
            "SELECT": f"USING ({visible})",
            "INSERT": f"WITH CHECK ({visible} AND created_by_person_id = {me})",
            "UPDATE": f"USING ({visible} AND {editor}) WITH CHECK ({visible})",
        },
        "expense_payers": {
            "SELECT": f"USING ({visible})",
            "INSERT": f"WITH CHECK ({visible})",
            "DELETE": f"USING ({visible})",
        },
        "expense_lines": {
            "SELECT": f"USING ({visible})",
            "INSERT": f"WITH CHECK ({visible})",
            "UPDATE": f"USING ({visible}) WITH CHECK ({visible})",
            "DELETE": f"USING ({visible})",
        },
        "expense_revisions": {"SELECT": f"USING ({visible})"},
    }
    for table, by_command in policies.items():
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        # FORCE applies RLS to the owner too; the SECURITY DEFINER functions run as the owner.
        op.execute(
            f"CREATE POLICY {table}_owner ON {table} TO opendong_owner "
            "USING (true) WITH CHECK (true)"
        )
        for command, clause in by_command.items():
            op.execute(
                f"CREATE POLICY {table}_{command.lower()} ON {table} FOR {command} "
                f"TO opendong_app {clause}"
            )
    # SELECT on whole tables: INSERT ... ON CONFLICT needs it.
    op.execute("GRANT SELECT, INSERT ON expenses TO opendong_app")
    op.execute(
        "GRANT UPDATE (title, category, kind, amount, adjustment, version, change_action, "
        "deleted_at) ON expenses TO opendong_app"
    )
    op.execute("GRANT SELECT, INSERT, DELETE ON expense_payers TO opendong_app")
    op.execute("GRANT SELECT, INSERT, DELETE ON expense_lines TO opendong_app")
    op.execute(
        "GRANT UPDATE (position, name, amount, quantity, unit_price) ON expense_lines "
        "TO opendong_app"
    )
    op.execute("GRANT SELECT ON expense_revisions TO opendong_app")


def upgrade() -> None:
    _create_tables()
    _create_write_guards()
    _create_commit_check()
    _create_payer_guards()
    _create_readers()
    # A trigger fires without EXECUTE; nobody may attach these to a table of their own.
    for signature, for_app in FUNCTIONS:
        op.execute(f"REVOKE ALL ON FUNCTION public.{signature} FROM PUBLIC")
        if for_app:
            op.execute(f"GRANT EXECUTE ON FUNCTION public.{signature} TO opendong_app")
    _create_triggers()
    _create_policies()


def downgrade() -> None:
    for name, table in _OUTER_TRIGGERS:
        op.execute(f"DROP TRIGGER {name} ON {table}")
    # One statement: the UPDATE policy of expenses depends on expense_payers.
    op.execute(f"DROP TABLE {', '.join(reversed(TABLES))}")
    for signature, _ in FUNCTIONS:
        op.execute(f"DROP FUNCTION public.{signature}")
