"""Receipts of expenses, their part in the object outbox, and the rules of avatar keys.

Design: docs/adr/0006-expenses-receipts.md ("0009_expense_receipts"). Run as ``opendong_owner``.

- ``expense_receipts`` with forced RLS. ``expense_children_guard`` and the deferred
  ``expense_commit`` of 0008 are attached to it, so a receipt changes only with a new version
  of its expense and every version is checked and recorded.
- ``expense_receipts_stamp`` takes ``created_at`` from the database clock.
- ``expense_receipts_queue_object`` queues the object of every deleted receipt row in
  ``pending_object_deletes``. The application role has had ``INSERT`` there (grant and policy)
  since 0003, and ``ON CONFLICT DO NOTHING`` without a conflict target needs no ``SELECT``:
  nothing of that table changes here.
- ``expense_commit`` now judges the receipts, ``app_expense_list_extras`` counts them and
  ``object_delete_pending`` never returns the key of a receipt. The application role can queue
  any key, so that function protects every column that points to a stored object:
  ``users.avatar_key`` and ``expense_receipts.object_key``. A migration that adds such a
  column must add it here.

- ``users.avatar_key``, which the application role may write in its own row, gets a form
  (``avatars/<uuid>.jpg``) and its index of 0003 becomes unique. A key is visible in its
  presigned URL; these keep a known key of somebody else out of the column, so it is not
  signed or deleted as the caller's avatar. Postgres leaves the row and the key out of the
  error message of both, because row-level security applies to the writer.

The downgrade refuses, and changes nothing, while ``expense_receipts`` has a row: the images
would be lost, and after a new upgrade the commit check would refuse every change of their
expenses, whose latest revision lists receipts that are gone. With an empty table it drops
the table, restores the three functions as they are at 0008, makes the avatar index
non-unique again and drops the check.

Revision ID: 0009_expense_receipts
Revises: 0008_expenses
"""

# ruff: noqa: S608 - every statement is built only from the constants of this file.

from alembic import op

revision = "0009_expense_receipts"
down_revision = "0008_expenses"
branch_labels = None
depends_on = None

_PATH = "SET search_path = pg_catalog, public, pg_temp"
_DEFINER = f"SECURITY DEFINER {_PATH}"

# Both are invoker trigger functions: never granted.
NEW_FUNCTIONS = ("expense_receipts_stamp()", "expense_receipts_queue_object()")

_UUID = "[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
_AVATAR_KEY = f"'^avatars/{_UUID}[.]jpg$'"
# As 0003 created it; 0009 makes the same index unique.
_AVATAR_INDEX = "users_avatar_key ON users (avatar_key) WHERE avatar_key IS NOT NULL"


def _check(name: str) -> str:
    """The ``USING`` of a named check violation; app/errors.py maps the name to an API error."""
    return f"USING ERRCODE = 'check_violation', CONSTRAINT = '{name}'"


def _create_table() -> None:
    op.execute(
        "CREATE TABLE expense_receipts ("
        "id uuid PRIMARY KEY, "
        "group_id uuid NOT NULL, "
        "event_id uuid NOT NULL, "
        "expense_id uuid NOT NULL, "
        "line_id uuid, "
        # A receipt row can never make the server sign another kind of object.
        f"object_key text NOT NULL CHECK (object_key ~ '^receipts/{_UUID}[.]jpg$'), "
        "byte_size integer NOT NULL CHECK (byte_size BETWEEN 1 AND 5242880), "
        "width integer NOT NULL CHECK (width BETWEEN 1 AND 2048), "
        "height integer NOT NULL CHECK (height BETWEEN 1 AND 2048), "
        "uploaded_by_person_id uuid NOT NULL, "
        "created_at timestamptz NOT NULL DEFAULT now(), "
        "CONSTRAINT expense_receipts_object UNIQUE (object_key), "
        "CONSTRAINT expense_receipts_expense FOREIGN KEY (group_id, event_id, expense_id) "
        "REFERENCES expenses (group_id, event_id, id), "
        "CONSTRAINT expense_receipts_uploader FOREIGN KEY (group_id, uploaded_by_person_id) "
        "REFERENCES group_people (group_id, id), "
        # Only line_id: the other columns of the key say which expense the receipt is on.
        "CONSTRAINT expense_receipts_line "
        "FOREIGN KEY (group_id, event_id, expense_id, line_id) "
        "REFERENCES expense_lines (group_id, event_id, expense_id, id) "
        "ON DELETE SET NULL (line_id))"
    )
    op.execute("CREATE INDEX expense_receipts_expense ON expense_receipts (event_id, expense_id)")


def _create_function(signature: str, options: str, body: str, *, replace: bool = False) -> None:
    verb = "CREATE OR REPLACE" if replace else "CREATE"
    op.execute(
        f"{verb} FUNCTION public.{signature} RETURNS trigger "
        f"LANGUAGE plpgsql {options} AS $$ {body} $$"
    )


def _create_receipt_triggers_functions() -> None:
    _create_function(
        "expense_receipts_stamp()",
        _PATH,
        """
BEGIN
  -- No timestamp is taken from the caller.
  NEW.created_at := now();
  RETURN NEW;
END""",
    )
    # Invoker: the INSERT policy and grant of 0003 are all it needs. No conflict target and
    # no RETURNING, which would need SELECT.
    _create_function(
        "expense_receipts_queue_object()",
        _PATH,
        """
BEGIN
  INSERT INTO public.pending_object_deletes (key) VALUES (OLD.object_key)
    ON CONFLICT DO NOTHING;
  RETURN NULL;
END""",
    )


# ---------------------------------------------------------------- expense_commit
_COMMIT_DECLARE_0009 = """
  v_before uuid[];
  v_receipts bigint;
  v_added bigint;
  v_removed bigint;"""

_COMMIT_REFUSAL_0008 = f"""  -- No receipt table yet, so such a version would record a change that \
cannot have happened.
  -- The body of 0009 judges these actions against the receipt rows instead. No API error:
  -- the server does not attempt them.
  IF v_expense.change_action IN ('receipt_added', 'receipt_removed') THEN
    RAISE EXCEPTION 'there are no receipts yet' {_check("opendong_expense_receipt_action")};
  END IF;
"""

# Compared with the previous version, not with the revision of this one: an earlier run of
# this transaction (SET CONSTRAINTS ... IMMEDIATE) may have written that already. Without a
# previous revision every receipt counts as new, so the check fails closed. No API error: the
# server does not attempt such a write.
_COMMIT_RECEIPTS_0009 = f"""  SELECT COALESCE(array_agg((t.receipt ->> 'id')::uuid), '{{}}') \
INTO v_before
    FROM public.expense_revisions r,
      jsonb_array_elements(r.snapshot -> 'receipts') AS t(receipt)
    WHERE r.event_id = v_event AND r.expense_id = v_id
    AND r.version = v_expense.version - 1;
  SELECT count(*), count(*) FILTER (WHERE c.id <> ALL(v_before)) INTO v_receipts, v_added
    FROM public.expense_receipts c WHERE c.event_id = v_event AND c.expense_id = v_id;
  SELECT count(*) INTO v_removed FROM unnest(v_before) AS b(id)
    WHERE NOT EXISTS (SELECT 1 FROM public.expense_receipts c
      WHERE c.event_id = v_event AND c.expense_id = v_id AND c.id = b.id);
  IF v_expense.deleted_at IS NOT NULL AND v_receipts <> 0 THEN
    RAISE EXCEPTION 'a deleted expense has no receipts'
      {_check("opendong_expense_receipt_action")};
  END IF;
  -- A delete removes all of them. Every other action changes exactly what its name says.
  IF v_expense.change_action <> 'deleted' AND (
      v_added <> (v_expense.change_action = 'receipt_added')::integer
      OR v_removed <> (v_expense.change_action = 'receipt_removed')::integer) THEN
    RAISE EXCEPTION 'the receipts do not fit the action of this version'
      {_check("opendong_expense_receipt_action")};
  END IF;
"""

_COMMIT_LIMIT_0009 = f"""    IF v_receipts > 5 THEN
      RAISE EXCEPTION 'too many receipts on one expense' {_check("opendong_expense_limit")};
    END IF;
"""

_SNAPSHOT_RECEIPTS_0008 = "'[]'::jsonb);"
_SNAPSHOT_RECEIPTS_0009 = """COALESCE((SELECT jsonb_agg(
        jsonb_build_object('id', c.id, 'line_id', c.line_id) ORDER BY c.created_at, c.id)
      FROM public.expense_receipts c
      WHERE c.event_id = v_event AND c.expense_id = v_id), '[]'::jsonb));"""


def _commit_body(*, receipts: bool) -> str:
    """The body of ``expense_commit``: with ``receipts`` that of 0009, else that of 0008, to
    the character. Everything outside the marked parts is the same in both, and every run
    checks its expense in full."""
    declare = _COMMIT_DECLARE_0009 if receipts else ""
    actions = _COMMIT_RECEIPTS_0009 if receipts else _COMMIT_REFUSAL_0008
    limit = _COMMIT_LIMIT_0009 if receipts else ""
    snapshot = (
        f"'receipts', {_SNAPSHOT_RECEIPTS_0009}"
        if receipts
        else f"'receipts', {_SNAPSHOT_RECEIPTS_0008}"
    )
    return f"""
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
  v_rows bigint;{declare}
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
{actions}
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
{limit}    -- The lock: a leave either waits for this transaction and then sees the payer, or it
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
    {snapshot}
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
END"""


# ---------------------------------------------------------------- the two SQL functions
def _replace_list_extras(receipt_count: str) -> None:
    op.execute(
        "CREATE OR REPLACE FUNCTION public.app_expense_list_extras(p_event_id uuid) "
        "RETURNS TABLE (expense_id uuid, payers jsonb, line_count integer, "
        f"receipt_count integer) LANGUAGE sql STABLE {_DEFINER} AS $$ "
        "SELECT x.id, "
        "COALESCE((SELECT jsonb_agg(jsonb_build_object('person_id', p.person_id, "
        "'amount', p.amount) ORDER BY p.person_id) FROM public.expense_payers p "
        "WHERE p.event_id = x.event_id AND p.expense_id = x.id), '[]'::jsonb), "
        "(SELECT count(*)::integer FROM public.expense_lines l "
        "WHERE l.event_id = x.event_id AND l.expense_id = x.id), "
        f"{receipt_count} "
        "FROM public.expenses x "
        "WHERE x.event_id = p_event_id AND x.group_id = public.app_current_group_id() "
        "AND (SELECT public.app_can_see_event(p_event_id)) $$"
    )


_RECEIPT_COUNT = (
    "(SELECT count(*)::integer FROM public.expense_receipts c "
    "WHERE c.event_id = x.event_id AND c.expense_id = x.id)"
)


def _replace_object_delete_pending(body: str) -> None:
    op.execute(
        "CREATE OR REPLACE FUNCTION public.object_delete_pending(p_limit integer) "
        f"RETURNS SETOF text LANGUAGE sql {_DEFINER} AS $$ {body} $$"
    )


_PENDING_0003 = (
    "DELETE FROM public.pending_object_deletes p WHERE EXISTS "
    "(SELECT 1 FROM public.users u WHERE u.avatar_key = p.key); "
    "SELECT p.key FROM public.pending_object_deletes p "
    "ORDER BY p.last_attempt_at NULLS FIRST, p.created_at "
    "LIMIT LEAST(GREATEST(p_limit, 0), 100)"
)
# Every column that points to a stored object.
_IN_USE = (
    "(EXISTS (SELECT 1 FROM public.users u WHERE u.avatar_key = p.key) "
    "OR EXISTS (SELECT 1 FROM public.expense_receipts c WHERE c.object_key = p.key))"
)
# The SELECT filters again: the two statements have their own snapshots, so an entry for a
# live key can be committed between them.
_PENDING_0009 = (
    f"DELETE FROM public.pending_object_deletes p WHERE {_IN_USE}; "
    "SELECT p.key FROM public.pending_object_deletes p "
    f"WHERE NOT {_IN_USE} "
    "ORDER BY p.last_attempt_at NULLS FIRST, p.created_at "
    "LIMIT LEAST(GREATEST(p_limit, 0), 100)"
)


def _create_triggers() -> None:
    events = "BEFORE INSERT OR UPDATE OR DELETE"
    op.execute(
        f"CREATE TRIGGER expense_receipts_guard {events} ON expense_receipts "
        "FOR EACH ROW EXECUTE FUNCTION expense_children_guard()"
    )
    op.execute(
        "CREATE TRIGGER expense_receipts_stamp BEFORE INSERT ON expense_receipts "
        "FOR EACH ROW EXECUTE FUNCTION expense_receipts_stamp()"
    )
    op.execute(
        "CREATE CONSTRAINT TRIGGER expense_receipts_commit "
        "AFTER INSERT OR UPDATE OR DELETE ON expense_receipts "
        "DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION expense_commit()"
    )
    op.execute(
        "CREATE TRIGGER expense_receipts_queue_object AFTER DELETE ON expense_receipts "
        "FOR EACH ROW EXECUTE FUNCTION expense_receipts_queue_object()"
    )


def _create_policies() -> None:
    visible = (
        "group_id = app_current_group_id() AND (SELECT app_is_group_member()) "
        "AND app_can_see_event(event_id)"
    )
    op.execute("ALTER TABLE expense_receipts ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE expense_receipts FORCE ROW LEVEL SECURITY")
    # FORCE applies RLS to the owner too; the SECURITY DEFINER functions run as the owner.
    op.execute(
        "CREATE POLICY expense_receipts_owner ON expense_receipts TO opendong_owner "
        "USING (true) WITH CHECK (true)"
    )
    for command, clause in (
        ("SELECT", f"USING ({visible})"),
        (
            "INSERT",
            f"WITH CHECK ({visible} AND uploaded_by_person_id = (SELECT app_current_person_id()))",
        ),
        ("DELETE", f"USING ({visible})"),
    ):
        op.execute(
            f"CREATE POLICY expense_receipts_{command.lower()} ON expense_receipts "
            f"FOR {command} TO opendong_app {clause}"
        )
    # No UPDATE: line_id changes only through the foreign key, which runs as the owner.
    op.execute("GRANT SELECT, INSERT, DELETE ON expense_receipts TO opendong_app")


# ---------------------------------------------------------------- users.avatar_key
def _constrain_avatar_keys() -> None:
    """The app role may write the avatar_key of its own row, and a key can be read from its
    presigned URL. So a user points only at an avatar, and at one that nobody else points at:
    the server signs it and deletes it when the user replaces or removes it."""
    op.execute(
        "ALTER TABLE users ADD CONSTRAINT users_avatar_key_check "
        f"CHECK (avatar_key IS NULL OR avatar_key ~ {_AVATAR_KEY})"
    )
    op.execute("DROP INDEX users_avatar_key")
    op.execute(f"CREATE UNIQUE INDEX {_AVATAR_INDEX}")


def upgrade() -> None:
    _constrain_avatar_keys()
    _create_table()
    _create_receipt_triggers_functions()
    # CREATE OR REPLACE keeps the owner and the grants of 0003 and 0008; the settings are
    # those named here.
    _create_function("expense_commit()", _DEFINER, _commit_body(receipts=True), replace=True)
    _replace_list_extras(_RECEIPT_COUNT)
    _replace_object_delete_pending(_PENDING_0009)
    replaced = (
        "expense_commit()",
        "app_expense_list_extras(uuid)",
        "object_delete_pending(integer)",
    )
    for signature in NEW_FUNCTIONS + replaced:
        op.execute(f"REVOKE ALL ON FUNCTION public.{signature} FROM PUBLIC")
    _create_triggers()
    _create_policies()


_REFUSE_WITH_RECEIPTS = """
DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM public.expense_receipts) THEN
    RAISE EXCEPTION 'cannot downgrade 0009_expense_receipts: expense_receipts is not empty. '
      'The receipt images would be lost, and after a new upgrade their expenses could not be '
      'changed. Nothing was changed.';
  END IF;
END $$"""


def downgrade() -> None:
    # No receipt may appear between the check and the end of the transaction.
    op.execute("LOCK TABLE expense_receipts IN ACCESS EXCLUSIVE MODE")
    op.execute(_REFUSE_WITH_RECEIPTS)
    _replace_object_delete_pending(_PENDING_0003)
    _replace_list_extras("0")
    _create_function("expense_commit()", _DEFINER, _commit_body(receipts=False), replace=True)
    op.execute("DROP TABLE expense_receipts")  # with its triggers and policies
    for signature in NEW_FUNCTIONS:
        op.execute(f"DROP FUNCTION public.{signature}")
    op.execute("DROP INDEX users_avatar_key")
    op.execute(f"CREATE INDEX {_AVATAR_INDEX}")
    op.execute("ALTER TABLE users DROP CONSTRAINT users_avatar_key_check")
