"""One optional cover image on an event, its part in the object outbox, and the extra fields of
the event list.

Design: docs/adr/0005-events-attendance-lifecycle.md, "Cover image and card fields". The object
key rules are those of 0009. Run as ``opendong_owner``.

- ``event_covers`` with forced RLS, at most one row per event. A table of its own, not columns
  of ``events``: ``events_guard`` keeps a finalized event read-only, and its cover may change.
  Who sees the event reads it. The organizer or an admin who sees it inserts it while the
  event is not cancelled, and deletes it in every status. The policies are the whole write
  door: no definer function is needed. No UPDATE is granted, a new image is a new row.
- ``object_key`` is ``event-covers/<uuid>.jpg``, a form of its own and unique.
- The foreign key to ``events`` cascades, so every path that deletes an event removes the row,
  also ``events_release_left_people()``, which would fail on the key otherwise.
  ``event_covers_queue_object`` queues the object of every deleted row, cascaded ones too.
- ``object_delete_pending`` never returns the key of a cover: every column that points to a
  stored object is protected there. A migration that adds such a column must add it here.
- ``app_event_cards()`` is the one definer function: the sums, the first attendees, the cover
  key and the caller's own result of up to 100 events. Like ``app_event_counts()`` it judges
  visibility once per event; the same reads under the policies would judge it once per
  attendance, guest, expense and ledger line of a page. It answers nothing for an event the
  caller cannot see, and only the caller's own money.

The downgrade refuses, and changes nothing, while ``event_covers`` has a row: the images would
be lost. With an empty table it restores ``object_delete_pending`` as it is at 0015 and drops
what this migration added.

Revision ID: 0017_event_cover
Revises: 0016_push
"""

# ruff: noqa: S608 - every statement is built only from the constants of this file.

from alembic import op

revision = "0017_event_cover"
down_revision = "0016_push"
branch_labels = None
depends_on = None

# (signature, executable by the application)
NEW_FUNCTIONS = (
    ("event_covers_queue_object()", False),
    ("app_event_cards(uuid[])", True),
)

_PATH = "SET search_path = pg_catalog, public, pg_temp"
_DEFINER = f"SECURITY DEFINER {_PATH}"

_UUID = "[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"


def _create_table() -> None:
    op.execute(
        "CREATE TABLE event_covers ("
        # Also: one cover per event.
        "event_id uuid PRIMARY KEY, "
        "group_id uuid NOT NULL, "
        f"object_key text NOT NULL CHECK (object_key ~ '^event-covers/{_UUID}[.]jpg$'), "
        "byte_size integer NOT NULL CHECK (byte_size BETWEEN 1 AND 5242880), "
        "width integer NOT NULL CHECK (width BETWEEN 1 AND 2048), "
        "height integer NOT NULL CHECK (height BETWEEN 1 AND 2048), "
        "uploaded_by_person_id uuid NOT NULL, "
        "created_at timestamptz NOT NULL DEFAULT now(), "
        "CONSTRAINT event_covers_object UNIQUE (object_key), "
        "CONSTRAINT event_covers_event FOREIGN KEY (group_id, event_id) "
        "REFERENCES events (group_id, id) ON DELETE CASCADE, "
        "CONSTRAINT event_covers_uploader FOREIGN KEY (group_id, uploaded_by_person_id) "
        "REFERENCES group_people (group_id, id))"
    )


def _create_trigger() -> None:
    # Invoker, no conflict target and no RETURNING, as in 0009.
    op.execute(
        "CREATE FUNCTION public.event_covers_queue_object() RETURNS trigger "
        f"LANGUAGE plpgsql {_PATH} AS $$ "
        """
BEGIN
  INSERT INTO public.pending_object_deletes (key) VALUES (OLD.object_key)
    ON CONFLICT DO NOTHING;
  RETURN NULL;
END $$"""
    )
    op.execute(
        "CREATE TRIGGER event_covers_queue_object AFTER DELETE ON event_covers "
        "FOR EACH ROW EXECUTE FUNCTION event_covers_queue_object()"
    )


def _create_policies() -> None:
    visible = (
        "group_id = app_current_group_id() AND (SELECT app_is_group_member()) "
        "AND app_can_see_event(event_id)"
    )
    me = "(SELECT app_current_person_id())"
    # The subqueries run as the caller, under the policies of events and group_people.
    manages = (
        "EXISTS (SELECT 1 FROM events e "
        "WHERE e.group_id = event_covers.group_id AND e.id = event_covers.event_id "
        f"AND (e.organizer_person_id = {me} "
        "OR EXISTS (SELECT 1 FROM group_people p "
        f"WHERE p.group_id = e.group_id AND p.id = {me} AND p.role = 'admin')))"
    )
    # A cancelled event takes no new cover; the one it has can still be removed.
    open_event = (
        "EXISTS (SELECT 1 FROM events e "
        "WHERE e.group_id = event_covers.group_id AND e.id = event_covers.event_id "
        "AND e.status <> 'cancelled')"
    )
    op.execute("ALTER TABLE event_covers ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE event_covers FORCE ROW LEVEL SECURITY")
    # FORCE applies RLS to the owner too; the SECURITY DEFINER functions run as the owner.
    op.execute(
        "CREATE POLICY event_covers_owner ON event_covers TO opendong_owner "
        "USING (true) WITH CHECK (true)"
    )
    for command, clause in (
        ("SELECT", f"USING ({visible})"),
        (
            "INSERT",
            f"WITH CHECK ({visible} AND {manages} AND {open_event} "
            f"AND uploaded_by_person_id = {me})",
        ),
        ("DELETE", f"USING ({visible} AND {manages})"),
    ):
        op.execute(
            f"CREATE POLICY event_covers_{command.lower()} ON event_covers "
            f"FOR {command} TO opendong_app {clause}"
        )
    op.execute("GRANT SELECT, DELETE ON event_covers TO opendong_app")
    # Not created_at: the database takes it from its own clock.
    op.execute(
        "GRANT INSERT (event_id, group_id, object_key, byte_size, width, height, "
        "uploaded_by_person_id) ON event_covers TO opendong_app"
    )


# The standing event entry of an event, as app_event_posted_lines() of 0010 reads it, and of
# it only the caller's own lines.
_MY_LINES = """FROM public.ledger_entries t
      JOIN public.ledger_lines l ON l.entry_id = t.id
      WHERE t.event_id = v.id AND t.group_id = v.group_id AND t.kind = 'event'
      AND NOT EXISTS (SELECT 1 FROM public.ledger_entries r WHERE r.reverses_entry_id = t.id)
      AND l.account = 'member' AND l.person_id = me.id"""

# The caller takes part as a payer (a line), as a bearer or as a sponsor: the people that
# GET .../dong lists. A bearer whose share is 0 has no line and gets 0. The attendances of a
# finalized event are frozen. The order of the preview is that of the attendees of an event.
_CARDS = f"""
WITH asked AS (
  SELECT DISTINCT f.id FROM (
    SELECT u.id FROM unnest(p_event_ids) WITH ORDINALITY AS u(id, position)
    ORDER BY u.position LIMIT 100) f),
visible AS MATERIALIZED (
  SELECT e.id, e.group_id, e.status FROM asked JOIN public.events e ON e.id = asked.id
  WHERE e.group_id = public.app_current_group_id() AND public.app_can_see_event(e.id)),
me AS MATERIALIZED (SELECT public.app_current_person_id() AS id)
SELECT v.id,
  (SELECT c.object_key FROM public.event_covers c WHERE c.event_id = v.id),
  COALESCE((SELECT sum(x.amount) FROM public.expenses x
    WHERE x.event_id = v.id AND x.deleted_at IS NULL), 0)::bigint,
  (COALESCE((SELECT sum(COALESCE(a.weight_permille_snapshot, a.weight_override_permille,
        p.weight_permille))
      FROM public.event_attendees a
      JOIN public.group_people p ON p.group_id = a.group_id AND p.id = a.person_id
      WHERE a.event_id = v.id), 0)
    + COALESCE((SELECT sum(g.weight_permille) FROM public.event_guests g
      WHERE g.event_id = v.id), 0))::bigint,
  COALESCE((SELECT jsonb_agg(jsonb_build_object('person_id', f.person_id, 'kind', f.kind,
        'display_name', f.display_name) ORDER BY f.position)
    FROM (
      SELECT a.person_id, p.kind,
        CASE WHEN p.kind = 'dependent' THEN p.display_name END AS display_name,
        row_number() OVER (ORDER BY p.kind DESC, p.joined_at, p.id) AS position
      FROM public.event_attendees a
      JOIN public.group_people p ON p.group_id = a.group_id AND p.id = a.person_id
      WHERE a.event_id = v.id
      ORDER BY position LIMIT 4) f), '[]'::jsonb),
  CASE WHEN v.status IN ('finalized', 'settled') AND (
      EXISTS (SELECT 1 {_MY_LINES})
      OR EXISTS (SELECT 1 FROM public.event_attendees a
        WHERE a.event_id = v.id AND a.bearer_person_id_snapshot = me.id)
      OR EXISTS (SELECT 1 FROM public.event_guests g
        WHERE g.event_id = v.id AND g.sponsor_person_id = me.id))
    THEN COALESCE((SELECT sum(CASE l.component WHEN 'paid' THEN abs(l.amount)
        WHEN 'charged' THEN -abs(l.amount) ELSE 0 END) {_MY_LINES}), 0)::bigint
  END
FROM visible v CROSS JOIN me"""


def _create_cards() -> None:
    op.execute(
        "CREATE FUNCTION public.app_event_cards(p_event_ids uuid[]) "
        "RETURNS TABLE (event_id uuid, cover_object_key text, expense_total bigint, "
        "weight_total_permille bigint, attendee_preview jsonb, my_net bigint) "
        f"LANGUAGE sql STABLE {_DEFINER} AS $$ {_CARDS} $$"
    )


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


_IN_USE_0015 = (
    "(EXISTS (SELECT 1 FROM public.users u WHERE u.avatar_key = p.key) "
    "OR EXISTS (SELECT 1 FROM public.expense_receipts c WHERE c.object_key = p.key) "
    "OR EXISTS (SELECT 1 FROM public.transfer_receipts r WHERE r.object_key = p.key))"
)
_IN_USE_0017 = (
    "(EXISTS (SELECT 1 FROM public.users u WHERE u.avatar_key = p.key) "
    "OR EXISTS (SELECT 1 FROM public.expense_receipts c WHERE c.object_key = p.key) "
    "OR EXISTS (SELECT 1 FROM public.transfer_receipts r WHERE r.object_key = p.key) "
    "OR EXISTS (SELECT 1 FROM public.event_covers v WHERE v.object_key = p.key))"
)


def upgrade() -> None:
    _create_table()
    _create_trigger()
    _create_policies()
    _create_cards()
    # A trigger fires without EXECUTE.
    for signature, for_app in NEW_FUNCTIONS:
        op.execute(f"REVOKE ALL ON FUNCTION public.{signature} FROM PUBLIC")
        if for_app:
            op.execute(f"GRANT EXECUTE ON FUNCTION public.{signature} TO opendong_app")
    _replace_object_delete_pending(_IN_USE_0017)


_REFUSE_WITH_COVERS = """
DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM public.event_covers) THEN
    RAISE EXCEPTION 'cannot downgrade 0017_event_cover: event_covers is not empty. '
      'The cover images would be lost. Nothing was changed.';
  END IF;
END $$"""


def downgrade() -> None:
    # No cover may appear between the check and the end of the transaction.
    op.execute("LOCK TABLE event_covers IN ACCESS EXCLUSIVE MODE")
    op.execute(_REFUSE_WITH_COVERS)
    _replace_object_delete_pending(_IN_USE_0015)
    # With the table go its trigger and policies.
    op.execute("DROP TABLE event_covers")
    for signature, _ in NEW_FUNCTIONS:
        op.execute(f"DROP FUNCTION public.{signature}")
