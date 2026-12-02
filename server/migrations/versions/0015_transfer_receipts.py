"""One optional receipt photo on a transfer, its write door and its part in the object outbox.

Design: docs/adr/0007-ledger-fund-settlement.md, amendment "Receipts of transfers". The object
key rules are those of 0009. Run as ``opendong_owner``.

- ``transfer_receipts`` with forced RLS, at most one row per transfer. The application role may
  only read it, and only as a side of the transfer (``from``, ``to`` or the recorded custodian).
  This is narrower than who reads the transfer: the current custodian reads a fund transfer of
  an earlier one, but not its photo. The policy asks ``ledger_transfers``, whose own policy
  applies to that subquery too.
- ``object_key`` is ``transfer-receipts/<uuid>.jpg``, a form of its own: no row here can make
  the server sign or delete an avatar or the receipt of an expense, and no key of this table
  can be put into those columns.
- ``ledger_add_transfer_receipt`` and ``ledger_remove_transfer_receipt`` are the write door.
  Like the decisions of 0011 they lock the group and read the transfer in a later statement,
  so a removal cannot pass beside a confirmation. A side of the transfer (``from``, ``to`` or
  the recorded custodian) adds while it is pending or confirmed; the uploader removes while it
  is pending. The functions run as the owner, so they repeat the read rule of 0011 first; to
  the removal, a caller who is no side gets the answer for a receipt that is not there.
- ``transfer_receipts_queue_object`` queues the object of every deleted row.
- ``object_delete_pending`` never returns the key of a transfer receipt: every column that
  points to a stored object is protected there. A migration that adds such a column must add
  it here.

The downgrade refuses, and changes nothing, while ``transfer_receipts`` has a row: the images
would be lost. With an empty table it restores ``object_delete_pending`` as it is at 0009 and
drops what this migration added.

Revision ID: 0015_transfer_receipts
Revises: 0014_people_hardening
"""

# ruff: noqa: S608 - every statement is built only from the constants of this file.

from alembic import op

revision = "0015_transfer_receipts"
down_revision = "0014_people_hardening"
branch_labels = None
depends_on = None

# (signature, executable by the application)
NEW_FUNCTIONS = (
    ("transfer_receipts_stamp()", False),
    ("transfer_receipts_queue_object()", False),
    ("ledger_add_transfer_receipt(uuid, uuid, text, integer, integer, integer)", True),
    ("ledger_remove_transfer_receipt(uuid, uuid)", True),
)

_PATH = "SET search_path = pg_catalog, public, pg_temp"
_DEFINER = f"SECURITY DEFINER {_PATH}"

_UUID = "[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"


def _refuse(message: str, name: str) -> str:
    """A named check violation; app/errors.py maps the name to an API error."""
    return f"RAISE EXCEPTION '{message}' USING ERRCODE = 'check_violation', CONSTRAINT = '{name}';"


_NOT_FOUND = _refuse("not found", "opendong_ledger_not_found")


def _create_table() -> None:
    op.execute(
        "CREATE TABLE transfer_receipts ("
        "id uuid PRIMARY KEY, "
        "group_id uuid NOT NULL, "
        "transfer_id uuid NOT NULL, "
        f"object_key text NOT NULL CHECK (object_key ~ '^transfer-receipts/{_UUID}[.]jpg$'), "
        "byte_size integer NOT NULL CHECK (byte_size BETWEEN 1 AND 5242880), "
        "width integer NOT NULL CHECK (width BETWEEN 1 AND 2048), "
        "height integer NOT NULL CHECK (height BETWEEN 1 AND 2048), "
        "uploaded_by_person_id uuid NOT NULL, "
        "created_at timestamptz NOT NULL DEFAULT now(), "
        "CONSTRAINT transfer_receipts_object UNIQUE (object_key), "
        "CONSTRAINT transfer_receipts_one UNIQUE (group_id, transfer_id), "
        "CONSTRAINT transfer_receipts_transfer FOREIGN KEY (group_id, transfer_id) "
        "REFERENCES ledger_transfers (group_id, id), "
        "CONSTRAINT transfer_receipts_uploader FOREIGN KEY (group_id, uploaded_by_person_id) "
        "REFERENCES group_people (group_id, id))"
    )


def _create_function(signature: str, returns: str, options: str, body: str) -> None:
    op.execute(
        f"CREATE FUNCTION public.{signature} RETURNS {returns} "
        f"LANGUAGE plpgsql {options} AS $$ {body} $$"
    )


def _create_trigger_functions() -> None:
    _create_function(
        "transfer_receipts_stamp()",
        "trigger",
        _PATH,
        """
BEGIN
  -- No timestamp is taken from the caller.
  NEW.created_at := now();
  RETURN NEW;
END""",
    )
    # No conflict target and no RETURNING, as in 0009.
    _create_function(
        "transfer_receipts_queue_object()",
        "trigger",
        _PATH,
        """
BEGIN
  INSERT INTO public.pending_object_deletes (key) VALUES (OLD.object_key)
    ON CONFLICT DO NOTHING;
  RETURN NULL;
END""",
    )


# The first steps of both writers: the lock (read committed, an active member), then the
# transfer in a later statement. Who may not read it learns nothing about it: the select
# policy of 0011, written out because the owner is not bound by it.
_LOCK_AND_READ = f"""  v_me := public.ledger_lock_group();
  SELECT * INTO v_transfer FROM public.ledger_transfers t
    WHERE t.group_id = v_group AND t.id = p_transfer_id;
  IF NOT FOUND OR NOT (v_me IS NOT DISTINCT FROM v_transfer.from_person_id
      OR v_me IS NOT DISTINCT FROM v_transfer.to_person_id
      OR v_me IS NOT DISTINCT FROM v_transfer.custodian_person_id
      OR (v_transfer.kind <> 'payment' AND v_me IS NOT DISTINCT FROM
        (SELECT g.custodian_person_id FROM public.groups g WHERE g.id = v_group))) THEN
    {_NOT_FOUND}
  END IF;"""

# Who sees the photo, and who may add one.
_SIDE = """(v_me IS NOT DISTINCT FROM v_transfer.from_person_id
      OR v_me IS NOT DISTINCT FROM v_transfer.to_person_id
      OR v_me IS NOT DISTINCT FROM v_transfer.custodian_person_id)"""

_DECLARE = """
DECLARE
  v_group uuid := public.app_current_group_id();
  v_me uuid;
  v_transfer public.ledger_transfers%ROWTYPE;"""


def _create_writers() -> None:
    # A side: the current custodian who is not the recorded one reads a fund transfer but adds
    # nothing to it.
    _create_function(
        "ledger_add_transfer_receipt(p_id uuid, p_transfer_id uuid, p_object_key text, "
        "p_byte_size integer, p_width integer, p_height integer)",
        "void",
        _DEFINER,
        f"""{_DECLARE}
BEGIN
{_LOCK_AND_READ}
  IF NOT {_SIDE} THEN
    {_refuse("only a side adds a receipt", "opendong_transfer_receipt_party")}
  END IF;
  IF v_transfer.status NOT IN ('pending', 'confirmed') THEN
    {_refuse("the transfer takes no receipt", "opendong_transfer_receipt_closed")}
  END IF;
  IF EXISTS (SELECT 1 FROM public.transfer_receipts r
      WHERE r.group_id = v_group AND r.transfer_id = p_transfer_id) THEN
    {_refuse("the transfer has a receipt", "opendong_transfer_receipt_limit")}
  END IF;
  INSERT INTO public.transfer_receipts (id, group_id, transfer_id, object_key, byte_size,
      width, height, uploaded_by_person_id)
    VALUES (p_id, v_group, p_transfer_id, p_object_key, p_byte_size, p_width, p_height, v_me);
END""",
    )
    # Returns the key of the removed object, which the trigger has queued.
    _create_function(
        "ledger_remove_transfer_receipt(p_transfer_id uuid, p_receipt_id uuid)",
        "text",
        _DEFINER,
        f"""{_DECLARE}
  v_receipt public.transfer_receipts%ROWTYPE;
BEGIN
{_LOCK_AND_READ}
  -- No side, no photo: nothing is said about whether there is one.
  IF NOT {_SIDE} THEN
    {_NOT_FOUND}
  END IF;
  SELECT * INTO v_receipt FROM public.transfer_receipts r
    WHERE r.group_id = v_group AND r.transfer_id = p_transfer_id AND r.id = p_receipt_id;
  IF NOT FOUND THEN
    {_NOT_FOUND}
  END IF;
  IF v_receipt.uploaded_by_person_id <> v_me THEN
    {_refuse("only the uploader removes a receipt", "opendong_transfer_receipt_uploader")}
  END IF;
  IF v_transfer.status <> 'pending' THEN
    {_refuse("the transfer is decided already", "opendong_transfer_not_pending")}
  END IF;
  DELETE FROM public.transfer_receipts r WHERE r.id = v_receipt.id;
  RETURN v_receipt.object_key;
END""",
    )


def _attach_triggers() -> None:
    op.execute(
        "CREATE TRIGGER transfer_receipts_stamp BEFORE INSERT ON transfer_receipts "
        "FOR EACH ROW EXECUTE FUNCTION transfer_receipts_stamp()"
    )
    op.execute(
        "CREATE TRIGGER transfer_receipts_queue_object AFTER DELETE ON transfer_receipts "
        "FOR EACH ROW EXECUTE FUNCTION transfer_receipts_queue_object()"
    )


def _create_policies() -> None:
    # The subquery runs as the caller, so the select policy of ledger_transfers applies to it.
    # The condition on the sides leaves out the current custodian who is not the recorded one.
    me = "(SELECT app_current_person_id())"
    visible = (
        "group_id = app_current_group_id() AND (SELECT app_is_group_member()) "
        "AND EXISTS (SELECT 1 FROM ledger_transfers t "
        "WHERE t.group_id = transfer_receipts.group_id "
        "AND t.id = transfer_receipts.transfer_id "
        f"AND {me} IN (t.from_person_id, t.to_person_id, t.custodian_person_id))"
    )
    op.execute("ALTER TABLE transfer_receipts ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE transfer_receipts FORCE ROW LEVEL SECURITY")
    # FORCE applies RLS to the owner too; the SECURITY DEFINER functions run as the owner.
    op.execute(
        "CREATE POLICY transfer_receipts_owner ON transfer_receipts TO opendong_owner "
        "USING (true) WITH CHECK (true)"
    )
    op.execute(
        "CREATE POLICY transfer_receipts_select ON transfer_receipts FOR SELECT "
        f"TO opendong_app USING ({visible})"
    )
    # Read only: every write goes through a definer function.
    op.execute("GRANT SELECT ON transfer_receipts TO opendong_app")


# ---------------------------------------------------------------- the object outbox
def _replace_object_delete_pending(in_use: str) -> None:
    """The body of 0009 with ``in_use``, the test of every column that points to an object.
    The SELECT filters again: the two statements have their own snapshots, so an entry for a
    live key can be committed between them."""
    body = (
        f"DELETE FROM public.pending_object_deletes p WHERE {in_use}; "
        "SELECT p.key FROM public.pending_object_deletes p "
        f"WHERE NOT {in_use} "
        "ORDER BY p.last_attempt_at NULLS FIRST, p.created_at "
        "LIMIT LEAST(GREATEST(p_limit, 0), 100)"
    )
    # CREATE OR REPLACE keeps the owner and the grants of 0003.
    op.execute(
        "CREATE OR REPLACE FUNCTION public.object_delete_pending(p_limit integer) "
        f"RETURNS SETOF text LANGUAGE sql {_DEFINER} AS $$ {body} $$"
    )
    op.execute("REVOKE ALL ON FUNCTION public.object_delete_pending(integer) FROM PUBLIC")


_IN_USE_0009 = (
    "(EXISTS (SELECT 1 FROM public.users u WHERE u.avatar_key = p.key) "
    "OR EXISTS (SELECT 1 FROM public.expense_receipts c WHERE c.object_key = p.key))"
)
_IN_USE_0015 = (
    "(EXISTS (SELECT 1 FROM public.users u WHERE u.avatar_key = p.key) "
    "OR EXISTS (SELECT 1 FROM public.expense_receipts c WHERE c.object_key = p.key) "
    "OR EXISTS (SELECT 1 FROM public.transfer_receipts r WHERE r.object_key = p.key))"
)


def upgrade() -> None:
    _create_table()
    _create_trigger_functions()
    _create_writers()
    # A trigger fires without EXECUTE.
    for signature, for_app in NEW_FUNCTIONS:
        op.execute(f"REVOKE ALL ON FUNCTION public.{signature} FROM PUBLIC")
        if for_app:
            op.execute(f"GRANT EXECUTE ON FUNCTION public.{signature} TO opendong_app")
    _attach_triggers()
    _create_policies()
    _replace_object_delete_pending(_IN_USE_0015)


_REFUSE_WITH_RECEIPTS = """
DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM public.transfer_receipts) THEN
    RAISE EXCEPTION 'cannot downgrade 0015_transfer_receipts: transfer_receipts is not empty. '
      'The receipt images would be lost. Nothing was changed.';
  END IF;
END $$"""


def downgrade() -> None:
    # No receipt may appear between the check and the end of the transaction.
    op.execute("LOCK TABLE transfer_receipts IN ACCESS EXCLUSIVE MODE")
    op.execute(_REFUSE_WITH_RECEIPTS)
    _replace_object_delete_pending(_IN_USE_0009)
    # With the table go its triggers and policies.
    op.execute("DROP TABLE transfer_receipts")
    for signature, _ in NEW_FUNCTIONS:
        op.execute(f"DROP FUNCTION public.{signature}")
