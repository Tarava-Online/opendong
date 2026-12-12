"""Shared files of an event: their table, write door, quotas and part in the object outbox.

Design: docs/adr/0009-event-shared-files.md. The object key rules are those of 0009. Run as
``opendong_owner``.

- ``event_files`` with forced RLS. Whoever sees the event reads its rows; the application role
  has no other right on the table. No UPDATE exists at all: ``event_files_guard`` refuses it
  and takes ``created_at`` from the database clock.
- ``object_key`` is ``event-files/<uuid>.<extension>``, unique. Kind, content type and the
  extensions of the key and of the name are one row of the table of accepted types.
- ``event_file_add`` is the only way in. It locks the group row, then the event row, judges
  the caller and the status in later statements, then the limits of the event and the group,
  and last, under an advisory lock of its own, the quota of the server. The sums are computed
  from the rows: no counter can drift.
- ``event_file_remove`` is the only way out for the application. The foreign key to ``events``
  cascades. ``event_files_queue_object`` queues the object of every deleted row.
- Nothing here acts on an account deletion: the files stay with their event.
- ``object_delete_pending`` never returns the key of a shared file: every column that points to
  a stored object is protected there. A migration that adds such a column must add it here.

The downgrade refuses, and changes nothing, while ``event_files`` has a row: the files would be
lost. With an empty table it restores ``object_delete_pending`` as it is at 0022 (the body of
0017, the last migration that changed it) and drops what this migration added.

Revision ID: 0023_event_files
Revises: 0022_media_gating
"""

# ruff: noqa: S608 - every statement is built only from the constants of this file.

from alembic import op

revision = "0023_event_files"
down_revision = "0022_media_gating"
branch_labels = None
depends_on = None

_ADD_SIGNATURE = (
    "event_file_add(uuid, uuid, uuid, bytea, text, text, text, integer, text, bytea, bigint)"
)
# (signature, executable by the application)
NEW_FUNCTIONS = (
    ("event_files_guard()", False),
    ("event_files_queue_object()", False),
    ("app_event_file_usage(uuid, bigint, bigint)", True),
    (_ADD_SIGNATURE, True),
    ("event_file_remove(uuid, uuid)", True),
    ("my_event_file_export()", True),
)

_PATH = "SET search_path = pg_catalog, public, pg_temp"
_DEFINER = f"SECURITY DEFINER {_PATH}"

_UUID = "[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
_EXTENSIONS = "jpg|mp3|m4a|ogg|pdf|txt|docx|xlsx|pptx"
_OOXML = "application/vnd.openxmlformats-officedocument."
# (kind, content type, extension): the table of accepted types of the ADR.
_TYPES = (
    ("photo", "image/jpeg", "jpg"),
    ("music", "audio/mpeg", "mp3"),
    ("music", "audio/mp4", "m4a"),
    ("music", "audio/ogg", "ogg"),
    ("file", "application/pdf", "pdf"),
    ("file", f"{_OOXML}wordprocessingml.document", "docx"),
    ("file", f"{_OOXML}spreadsheetml.sheet", "xlsx"),
    ("file", f"{_OOXML}presentationml.presentation", "pptx"),
    ("file", "text/plain; charset=utf-8", "txt"),
)
# The limits of the ADR; app/events/files.py has the same for its checks before the body.
_MAX_FILE_BYTES = 20 * 1024 * 1024
_MAX_PREVIEW_BYTES = 3072
_MAX_FILES_PER_EVENT = 500
_MAX_EVENT_BYTES = 200 * 1024 * 1024
_MAX_GROUP_BYTES = 1024 * 1024 * 1024
# The two-key form of advisory locks shares no key with the one-key form that 0016 uses.
_SERVER_LOCK = "18, 1"


def _refuse(message: str, name: str) -> str:
    """A named check violation; app/errors.py maps the name to an API error."""
    return f"RAISE EXCEPTION '{message}' USING ERRCODE = 'check_violation', CONSTRAINT = '{name}';"


_NOT_FOUND = _refuse("not found", "opendong_file_not_found")
_READ_COMMITTED = """  IF current_setting('transaction_isolation') <> 'read committed' THEN
    RAISE EXCEPTION 'this write needs the read committed isolation level';
  END IF;"""


def _create_table() -> None:
    rows = ", ".join(f"('{kind}', '{ctype}', '{ext}', '{ext}')" for kind, ctype, ext in _TYPES)
    op.execute(
        "CREATE TABLE event_files ("
        "id uuid PRIMARY KEY, "
        "group_id uuid NOT NULL, "
        "event_id uuid NOT NULL, "
        "uploaded_by_person_id uuid NOT NULL, "
        "upload_id uuid NOT NULL, "
        "upload_sha256 bytea NOT NULL CHECK (octet_length(upload_sha256) = 32), "
        "kind text NOT NULL, "
        "content_type text NOT NULL, "
        "name text NOT NULL CHECK (char_length(name) BETWEEN 1 AND 120 "
        r"AND name !~ '[\x01-\x1f\x7f-\x9f/\\]'), "
        f"byte_size integer NOT NULL CHECK (byte_size BETWEEN 1 AND {_MAX_FILE_BYTES}), "
        "object_key text NOT NULL "
        f"CHECK (object_key ~ '^event-files/{_UUID}[.]({_EXTENSIONS})$'), "
        "preview bytea, "
        "created_at timestamptz NOT NULL DEFAULT now(), "
        # COALESCE: a NULL (no extension) would pass the CHECK.
        "CONSTRAINT event_files_type CHECK ((kind, content_type, "
        "COALESCE(substring(object_key from '[.]([a-z0-9]+)$'), ''), "
        f"COALESCE(substring(name from '[.]([a-z0-9]+)$'), '')) IN ({rows})), "
        "CONSTRAINT event_files_preview CHECK ((preview IS NOT NULL) = (kind = 'photo') "
        f"AND (preview IS NULL OR octet_length(preview) BETWEEN 1 AND {_MAX_PREVIEW_BYTES})), "
        "CONSTRAINT event_files_object UNIQUE (object_key), "
        "CONSTRAINT event_files_upload UNIQUE (event_id, uploaded_by_person_id, upload_id), "
        "CONSTRAINT event_files_event FOREIGN KEY (group_id, event_id) "
        "REFERENCES events (group_id, id) ON DELETE CASCADE, "
        "CONSTRAINT event_files_uploader FOREIGN KEY (group_id, uploaded_by_person_id) "
        "REFERENCES group_people (group_id, id))"
    )
    op.execute(
        "CREATE INDEX event_files_event_created ON event_files (event_id, created_at DESC, id)"
    )
    op.execute("CREATE INDEX event_files_group ON event_files (group_id)")
    op.execute(
        "CREATE INDEX event_files_uploader_index ON event_files (group_id, uploaded_by_person_id)"
    )


def _create_function(signature: str, returns: str, options: str, body: str) -> None:
    op.execute(
        f"CREATE FUNCTION public.{signature} RETURNS {returns} "
        f"LANGUAGE plpgsql {options} AS $$ {body} $$"
    )


def _create_triggers() -> None:
    _create_function(
        "event_files_guard()",
        "trigger",
        _PATH,
        """
BEGIN
  IF TG_OP = 'UPDATE' THEN
    RAISE EXCEPTION 'a shared file never changes' USING ERRCODE = 'check_violation';
  END IF;
  -- No timestamp is taken from the caller.
  NEW.created_at := now();
  RETURN NEW;
END""",
    )
    # No conflict target and no RETURNING, as in 0009.
    _create_function(
        "event_files_queue_object()",
        "trigger",
        _PATH,
        """
BEGIN
  INSERT INTO public.pending_object_deletes (key) VALUES (OLD.object_key)
    ON CONFLICT DO NOTHING;
  RETURN NULL;
END""",
    )
    op.execute(
        "CREATE TRIGGER event_files_guard BEFORE INSERT OR UPDATE ON event_files "
        "FOR EACH ROW EXECUTE FUNCTION event_files_guard()"
    )
    op.execute(
        "CREATE TRIGGER event_files_queue_object AFTER DELETE ON event_files "
        "FOR EACH ROW EXECUTE FUNCTION event_files_queue_object()"
    )


def _create_readers() -> None:
    # No row for an event the caller cannot see. app_can_see_event() also binds the event to
    # the current group.
    op.execute(
        "CREATE FUNCTION public.app_event_file_usage(p_event_id uuid, p_size bigint, "
        "p_server_quota bigint) "
        "RETURNS TABLE (event_count bigint, event_bytes bigint, group_bytes bigint, "
        f"server_full boolean) LANGUAGE sql STABLE {_DEFINER} AS $$ "
        "SELECT "
        "(SELECT count(*) FROM public.event_files f WHERE f.event_id = p_event_id), "
        "COALESCE((SELECT sum(f.byte_size) FROM public.event_files f "
        "WHERE f.event_id = p_event_id), 0)::bigint, "
        "COALESCE((SELECT sum(f.byte_size) FROM public.event_files f "
        "WHERE f.group_id = public.app_current_group_id()), 0)::bigint, "
        "COALESCE((SELECT sum(f.byte_size) FROM public.event_files f), 0) + p_size "
        "> p_server_quota "
        "WHERE public.app_can_see_event(p_event_id) $$"
    )
    # The caller's own files in every membership, without their content or key.
    op.execute(
        "CREATE FUNCTION public.my_event_file_export() "
        "RETURNS TABLE (group_id uuid, event_id uuid, file_id uuid, kind text, name text, "
        "byte_size integer, created_at timestamptz) "
        f"LANGUAGE sql STABLE {_DEFINER} AS $$ "
        "SELECT f.group_id, f.event_id, f.id, f.kind, f.name, f.byte_size, f.created_at "
        "FROM public.group_people p JOIN public.event_files f "
        "ON f.group_id = p.group_id AND f.uploaded_by_person_id = p.id "
        "WHERE p.user_id = public.app_current_user_id() AND p.kind = 'member' "
        "ORDER BY f.created_at, f.id $$"
    )


def _create_writers() -> None:
    # Who is not an active member of the current group locks nothing. The lock order is that
    # of 0008: the group, then the event. Everything is judged in statements after the locks.
    # The uploader is never a parameter. Returns p_id when the row was added and the id of the
    # stored file for a replay of the same upload.
    _create_function(
        "event_file_add(p_id uuid, p_event_id uuid, p_upload_id uuid, p_upload_sha256 bytea, "
        "p_kind text, p_content_type text, p_name text, p_byte_size integer, "
        "p_object_key text, p_preview bytea, p_server_quota bigint)",
        "uuid",
        _DEFINER,
        f"""
DECLARE
  v_group uuid := public.app_current_group_id();
  v_me uuid;
  v_status text;
  v_reason text;
  v_id uuid;
  v_hash bytea;
  v_count bigint;
  v_event_bytes bigint;
  v_group_bytes bigint;
  v_server_bytes bigint;
BEGIN
{_READ_COMMITTED}
  IF public.app_current_person_id() IS NULL THEN
    {_NOT_FOUND}
  END IF;
  PERFORM 1 FROM public.groups g WHERE g.id = v_group FOR NO KEY UPDATE;
  PERFORM 1 FROM public.events e WHERE e.group_id = v_group AND e.id = p_event_id FOR SHARE;
  v_me := public.app_current_person_id();
  IF v_me IS NULL OR NOT public.app_can_see_event(p_event_id) THEN
    {_NOT_FOUND}
  END IF;
  IF NOT EXISTS (SELECT 1 FROM public.event_attendees a
      WHERE a.group_id = v_group AND a.event_id = p_event_id AND a.person_id = v_me) THEN
    {_refuse("only an attendee uploads", "opendong_file_not_attendee")}
  END IF;
  SELECT f.id, f.upload_sha256 INTO v_id, v_hash FROM public.event_files f
    WHERE f.event_id = p_event_id AND f.uploaded_by_person_id = v_me
    AND f.upload_id = p_upload_id;
  IF FOUND THEN
    IF v_hash IS DISTINCT FROM p_upload_sha256 THEN
      {_refuse("the upload id has other content", "opendong_file_upload_id")}
    END IF;
    RETURN v_id;
  END IF;
  SELECT e.status INTO v_status FROM public.events e
    WHERE e.group_id = v_group AND e.id = p_event_id;
  IF v_status IS NULL OR v_status NOT IN ('scheduled', 'finalized', 'settled') THEN
    {_refuse("the event takes no files", "opendong_file_not_editable")}
  END IF;
  -- Money (ADR-0011), judged again here: the check before the body is skipped for a replay,
  -- and the replayed file may have been deleted while the body was received.
  v_reason := public.media_upload_reason(p_event_id);
  IF v_reason = 'locked' THEN
    {_NOT_FOUND}
  ELSIF v_reason = 'not_paid' THEN
    {_refuse("media is not paid", "opendong_file_media_not_paid")}
  END IF;
  -- No other upload of the group can change these while the group row is held.
  SELECT count(*), COALESCE(sum(f.byte_size), 0) INTO v_count, v_event_bytes
    FROM public.event_files f WHERE f.event_id = p_event_id;
  IF v_count >= {_MAX_FILES_PER_EVENT} THEN
    {_refuse("too many files", "opendong_file_limit")}
  END IF;
  IF v_event_bytes + p_byte_size > {_MAX_EVENT_BYTES} THEN
    {_refuse("the event is full", "opendong_file_event_full")}
  END IF;
  SELECT COALESCE(sum(f.byte_size), 0) INTO v_group_bytes
    FROM public.event_files f WHERE f.group_id = v_group;
  IF v_group_bytes + p_byte_size > {_MAX_GROUP_BYTES} THEN
    {_refuse("the group is full", "opendong_file_group_full")}
  END IF;
  -- Always the last lock. The sum is a later statement, so it sees every committed upload.
  PERFORM pg_catalog.pg_advisory_xact_lock({_SERVER_LOCK});
  SELECT COALESCE(sum(f.byte_size), 0) INTO v_server_bytes FROM public.event_files f;
  IF p_server_quota IS NULL OR v_server_bytes + p_byte_size > p_server_quota THEN
    {_refuse("the server is full", "opendong_file_server_full")}
  END IF;
  INSERT INTO public.event_files (id, group_id, event_id, uploaded_by_person_id, upload_id,
      upload_sha256, kind, content_type, name, byte_size, object_key, preview)
    VALUES (p_id, v_group, p_event_id, v_me, p_upload_id, p_upload_sha256, p_kind,
      p_content_type, p_name, p_byte_size, p_object_key, p_preview);
  RETURN p_id;
END""",
    )
    # Returns the key of the removed object, which the trigger has queued.
    _create_function(
        "event_file_remove(p_event_id uuid, p_file_id uuid)",
        "text",
        _DEFINER,
        f"""
DECLARE
  v_group uuid := public.app_current_group_id();
  v_me uuid;
  v_uploader uuid;
  v_key text;
BEGIN
{_READ_COMMITTED}
  IF public.app_current_person_id() IS NULL THEN
    {_NOT_FOUND}
  END IF;
  PERFORM 1 FROM public.groups g WHERE g.id = v_group FOR NO KEY UPDATE;
  v_me := public.app_current_person_id();
  IF v_me IS NULL OR NOT public.app_can_see_event(p_event_id) THEN
    {_NOT_FOUND}
  END IF;
  SELECT f.uploaded_by_person_id, f.object_key INTO v_uploader, v_key FROM public.event_files f
    WHERE f.group_id = v_group AND f.event_id = p_event_id AND f.id = p_file_id;
  IF NOT FOUND THEN
    {_NOT_FOUND}
  END IF;
  IF v_uploader <> v_me
      AND NOT EXISTS (SELECT 1 FROM public.events e WHERE e.group_id = v_group
        AND e.id = p_event_id AND e.organizer_person_id = v_me)
      AND NOT EXISTS (SELECT 1 FROM public.group_people p WHERE p.group_id = v_group
        AND p.id = v_me AND p.role = 'admin') THEN
    {_refuse("the caller may not delete this file", "opendong_file_not_editor")}
  END IF;
  DELETE FROM public.event_files f WHERE f.id = p_file_id;
  -- Somebody else was faster.
  IF NOT FOUND THEN
    {_NOT_FOUND}
  END IF;
  RETURN v_key;
END""",
    )


def _create_policies() -> None:
    visible = (
        "group_id = app_current_group_id() AND (SELECT app_is_group_member()) "
        "AND app_can_see_event(event_id)"
    )
    op.execute("ALTER TABLE event_files ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE event_files FORCE ROW LEVEL SECURITY")
    # FORCE applies RLS to the owner too; the SECURITY DEFINER functions run as the owner.
    op.execute(
        "CREATE POLICY event_files_owner ON event_files TO opendong_owner "
        "USING (true) WITH CHECK (true)"
    )
    op.execute(
        "CREATE POLICY event_files_select ON event_files FOR SELECT "
        f"TO opendong_app USING ({visible})"
    )
    # Read only: every write goes through a definer function.
    op.execute("GRANT SELECT ON event_files TO opendong_app")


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


_IN_USE_0017 = (
    "(EXISTS (SELECT 1 FROM public.users u WHERE u.avatar_key = p.key) "
    "OR EXISTS (SELECT 1 FROM public.expense_receipts c WHERE c.object_key = p.key) "
    "OR EXISTS (SELECT 1 FROM public.transfer_receipts r WHERE r.object_key = p.key) "
    "OR EXISTS (SELECT 1 FROM public.event_covers v WHERE v.object_key = p.key))"
)
_IN_USE_0023 = (
    "(EXISTS (SELECT 1 FROM public.users u WHERE u.avatar_key = p.key) "
    "OR EXISTS (SELECT 1 FROM public.expense_receipts c WHERE c.object_key = p.key) "
    "OR EXISTS (SELECT 1 FROM public.transfer_receipts r WHERE r.object_key = p.key) "
    "OR EXISTS (SELECT 1 FROM public.event_covers v WHERE v.object_key = p.key) "
    "OR EXISTS (SELECT 1 FROM public.event_files s WHERE s.object_key = p.key))"
)


def upgrade() -> None:
    _create_table()
    _create_triggers()
    _create_readers()
    _create_writers()
    # A trigger fires without EXECUTE.
    for signature, for_app in NEW_FUNCTIONS:
        op.execute(f"REVOKE ALL ON FUNCTION public.{signature} FROM PUBLIC")
        if for_app:
            op.execute(f"GRANT EXECUTE ON FUNCTION public.{signature} TO opendong_app")
    _create_policies()
    _replace_object_delete_pending(_IN_USE_0023)


_REFUSE_WITH_FILES = """
DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM public.event_files) THEN
    RAISE EXCEPTION 'cannot downgrade 0023_event_files: event_files is not empty. '
      'The shared files would be lost. Nothing was changed.';
  END IF;
END $$"""


def downgrade() -> None:
    # No file may appear between the check and the end of the transaction.
    op.execute("LOCK TABLE event_files IN ACCESS EXCLUSIVE MODE")
    op.execute(_REFUSE_WITH_FILES)
    _replace_object_delete_pending(_IN_USE_0017)
    # With the table go its triggers, policies and indexes.
    op.execute("DROP TABLE event_files")
    for signature, _ in NEW_FUNCTIONS:
        op.execute(f"DROP FUNCTION public.{signature}")
