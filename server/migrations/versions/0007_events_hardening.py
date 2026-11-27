"""Hardening of the E3 schema: counter, organizer, finalize, visibility cost and search paths.

Design: docs/adr/0006-expenses-receipts.md, "0007_events_hardening". Run as ``opendong_owner``.

a. The application role may update only ``name`` and ``custodian_person_id`` of ``groups``;
   ``events_count_open()`` becomes a definer function and ``open_events`` is recomputed.
b. An event is created with the caller as organizer, and a new organizer attends it.
c. ``events_guard()`` checks the finalize preconditions itself, no longer allows
   ``finalized -> settled`` (E5 brings its own path) and guards the lifecycle timestamps.
d. The policies evaluate the membership once per statement and read visibility rule 1 from the
   row; ``app_event_counts()`` counts for a whole page; one index for the list order.
e. Every definer function of 0002 to 0006, and the invoker trigger ``events_child_guard()``,
   searches the temporary schema last. No trigger function is executable by PUBLIC.

``app_can_see_event()``, ``events_release_left_people()`` and ``events_child_guard()`` keep
their bodies. The downgrade restores the grants, functions, policies and search paths of 0006;
the recomputed counters stay.

Revision ID: 0007_events_hardening
Revises: 0006_event_bearer_visibility
"""

# ruff: noqa: S608 - every statement is built only from the constants of this file.

from alembic import op

revision = "0007_events_hardening"
down_revision = "0006_event_bearer_visibility"
branch_labels = None
depends_on = None

_OPEN = "('draft', 'scheduled')"
_PATH = "SET search_path = pg_catalog, public, pg_temp"
_OLD_PATH = "SET search_path = pg_catalog, public"

NEW_FUNCTIONS = ("app_current_person_id()", "app_event_counts(uuid[])")
# All of them lose EXECUTE; events_guard() and events_count_open() are also replaced.
TRIGGER_FUNCTIONS = ("events_guard()", "events_count_open()", "events_child_guard()")

# The invoker functions of 0005 that keep their body but had the earlier search path. Fired
# inside events_release_left_people(), such a trigger runs as the owner with its own setting.
EARLIER_INVOKERS = ("events_child_guard()",)

# Every SECURITY DEFINER function that 0002 to 0006 created.
EARLIER_DEFINERS = (
    # 0002_auth
    "auth_signup(text, text, text)",
    "auth_login_lookup(text)",
    "auth_recovery_lookup(text)",
    "auth_refresh_lookup(bytea)",
    # 0003_profile
    "object_delete_pending(integer)",
    "object_delete_done(text)",
    "object_delete_failed(text)",
    # 0004_groups
    "app_is_group_member()",
    "group_create(text, integer)",
    "my_group_memberships()",
    "group_member_profiles()",
    "invite_code_lookup(bytea)",
    "invite_code_redeem(bytea)",
    "my_phone_invites()",
    "phone_invite_accept(uuid)",
    "phone_invite_decline(uuid)",
    "my_group_export()",
    # 0005_events (app_can_see_event with the body of 0006)
    "app_can_see_event(uuid)",
    "events_release_left_people()",
)


def _check(name: str) -> str:
    """The ``USING`` of a named check violation; app/errors.py maps the name to an API error."""
    return f"USING ERRCODE = 'check_violation', CONSTRAINT = '{name}'"


# An active member of the group who bears their own share, for the row alias ``p``.
_ELIGIBLE_BEARER = "p.kind = 'member' AND p.left_at IS NULL AND p.bearer_person_id = p.id"


def _replace_count_open(security: str) -> None:
    op.execute(
        "CREATE OR REPLACE FUNCTION public.events_count_open() RETURNS trigger "
        f"LANGUAGE plpgsql {security} AS $$ "
        f"""
DECLARE
  v_group uuid;
  v_delta integer := 0;
BEGIN
  IF TG_OP <> 'INSERT' THEN
    v_group := OLD.group_id;
    IF OLD.status IN {_OPEN} THEN v_delta := v_delta - 1; END IF;
  END IF;
  IF TG_OP <> 'DELETE' THEN
    v_group := NEW.group_id;
    IF NEW.status IN {_OPEN} THEN v_delta := v_delta + 1; END IF;
  END IF;
  IF v_delta <> 0 THEN
    UPDATE public.groups g SET open_events = g.open_events + v_delta WHERE g.id = v_group;
  END IF;
  RETURN NULL;
END $$"""
    )


def _replace_guard(path: str, transitions: str, finalize: str, organizer: str) -> None:
    """``events_guard()``: the parts that differ between 0005 and 0007 are the arguments."""
    op.execute(
        "CREATE OR REPLACE FUNCTION public.events_guard() RETURNS trigger "
        f"LANGUAGE plpgsql {path} AS $$ "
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
    END IF;
  ELSE
    IF NEW.id <> OLD.id OR NEW.group_id <> OLD.group_id THEN
      RAISE EXCEPTION 'an event cannot move' USING ERRCODE = 'check_violation';
    END IF;
{transitions}
    -- Visibility depends on it: set by publishing and never otherwise.
    IF NEW.published_at IS DISTINCT FROM OLD.published_at
        AND NOT (OLD.status = 'draft' AND NEW.status = 'scheduled') THEN
      RAISE EXCEPTION 'only publishing sets published_at' USING ERRCODE = 'check_violation';
    END IF;
{finalize}
    IF NEW.organizer_person_id = OLD.organizer_person_id THEN
      RETURN NEW;
    END IF;
  END IF;
{organizer}
  RETURN NEW;
END $$"""
    )


_TRANSITION_TABLE = """      IF NEW.status <> OLD.status AND NOT (
           (OLD.status = 'draft' AND NEW.status IN ('scheduled', 'cancelled'))
           OR (OLD.status = 'scheduled' AND NEW.status IN ('cancelled', 'finalized'))) THEN
        RAISE EXCEPTION 'invalid event transition' USING ERRCODE = 'check_violation';
      END IF;"""

_SNAPSHOT_CHECK = """SELECT 1 FROM public.event_attendees a WHERE a.event_id = NEW.id
        AND (a.weight_permille_snapshot IS NULL OR a.bearer_person_id_snapshot IS NULL)"""

# 0005: `finalized -> settled` may change nothing else.
_TRANSITIONS_0005 = f"""    IF OLD.status IN {_OPEN} THEN
{_TRANSITION_TABLE}
    ELSIF NOT (OLD.status = 'finalized' AND NEW.status = 'settled'
        AND to_jsonb(NEW) - ARRAY['status', 'settled_at', 'updated_at']
          = to_jsonb(OLD) - ARRAY['status', 'settled_at', 'updated_at']) THEN
      RAISE EXCEPTION 'event is read-only' USING ERRCODE = 'check_violation';
    END IF;"""

_TRANSITIONS_0007 = f"""    IF OLD.status NOT IN {_OPEN} THEN
      RAISE EXCEPTION 'event is read-only' USING ERRCODE = 'check_violation';
    END IF;
{_TRANSITION_TABLE}"""

_FINALIZE_0005 = f"""    IF OLD.status = 'scheduled' AND NEW.status = 'finalized' AND EXISTS (
        {_SNAPSHOT_CHECK}) THEN
      RAISE EXCEPTION 'every attendance needs its snapshot' USING ERRCODE = 'check_violation';
    END IF;"""

# No API error: the server never attempts these, so such a violation stays a 500.
_TIMESTAMPS_0007 = f"""    IF NEW.created_at IS DISTINCT FROM OLD.created_at THEN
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

# In the order of the ADR. The caller sees all rows of an event or none of them, so a caller
# who could not read the attendances would fail on "at least one".
_FINALIZE_0007 = f"""{_TIMESTAMPS_0007}
    IF OLD.status = 'scheduled' AND NEW.status = 'finalized' THEN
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

_ACTIVE_MEMBER = """SELECT 1 FROM public.group_people p
      WHERE p.group_id = NEW.group_id AND p.id = NEW.organizer_person_id
      AND p.kind = 'member' AND p.left_at IS NULL"""

_ORGANIZER_0005 = f"""  IF NOT EXISTS ({_ACTIVE_MEMBER}) THEN
    RAISE EXCEPTION 'the organizer must be an active member' USING ERRCODE = 'check_violation';
  END IF;"""

_ORGANIZER_0007 = f"""  IF NOT EXISTS ({_ACTIVE_MEMBER}) THEN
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


def _create_functions() -> None:
    # NULL outside a membership: the two helpers turn an empty setting into NULL.
    op.execute(
        "CREATE FUNCTION public.app_current_person_id() RETURNS uuid LANGUAGE sql STABLE "
        f"SECURITY DEFINER {_PATH} AS $$ "
        "SELECT p.id FROM public.group_people p "
        "WHERE p.group_id = public.app_current_group_id() "
        "AND p.user_id = public.app_current_user_id() "
        "AND p.kind = 'member' AND p.left_at IS NULL $$"
    )
    # MATERIALIZED: the visibility rule runs once per event, never per counted row.
    op.execute(
        "CREATE FUNCTION public.app_event_counts(p_event_ids uuid[]) "
        "RETURNS TABLE (event_id uuid, attendee_count bigint, guest_count bigint, "
        f"i_am_attending boolean) LANGUAGE sql STABLE SECURITY DEFINER {_PATH} AS $$ "
        "WITH asked AS ("
        "SELECT DISTINCT f.id FROM ("
        "SELECT u.id FROM unnest(p_event_ids) WITH ORDINALITY AS u(id, position) "
        "ORDER BY u.position LIMIT 100) f), "
        "visible AS MATERIALIZED ("
        "SELECT e.id FROM asked JOIN public.events e ON e.id = asked.id "
        "WHERE e.group_id = public.app_current_group_id() "
        "AND public.app_can_see_event(e.id)) "
        "SELECT v.id, "
        "count(*) FILTER (WHERE r.is_guest IS FALSE), "
        "count(*) FILTER (WHERE r.is_guest), "
        "COALESCE(bool_or(r.person_id = (SELECT public.app_current_person_id())), false) "
        "FROM visible v LEFT JOIN ("
        "SELECT a.event_id, a.person_id, false AS is_guest FROM public.event_attendees a "
        "UNION ALL "
        "SELECT g.event_id, NULL::uuid, true FROM public.event_guests g) r "
        "ON r.event_id = v.id "
        "GROUP BY v.id $$"
    )
    for signature in NEW_FUNCTIONS:
        op.execute(f"REVOKE ALL ON FUNCTION public.{signature} FROM PUBLIC")
        op.execute(f"GRANT EXECUTE ON FUNCTION public.{signature} TO opendong_app")


def _alter_policies(member: str, own: str | None, new_event: str | None) -> None:
    """Set the ``opendong_app`` expressions of the three event tables.

    ``member`` is the membership test, ``own`` the rule that is read from an event row without
    calling ``app_can_see_event()``, ``new_event`` an extra condition of a new event.
    """
    in_group = f"group_id = app_current_group_id() AND {member}"
    for table in ("events", "event_attendees", "event_guests"):
        if table == "events":
            sees = "app_can_see_event(id)" if own is None else f"({own} OR app_can_see_event(id))"
            visible = f"{in_group} AND {sees}"
            insert = in_group if new_event is None else f"{in_group} AND {new_event}"
            delete = f"{visible} AND status = 'draft'"
        else:
            visible = f"{in_group} AND app_can_see_event(event_id)"
            insert = delete = visible
        op.execute(f"ALTER POLICY {table}_select ON {table} USING ({visible})")
        op.execute(f"ALTER POLICY {table}_insert ON {table} WITH CHECK ({insert})")
        op.execute(
            f"ALTER POLICY {table}_update ON {table} USING ({visible}) WITH CHECK ({in_group})"
        )
        op.execute(f"ALTER POLICY {table}_delete ON {table} USING ({delete})")


def upgrade() -> None:
    # a. Row locks on a group still work: they need UPDATE on any one column.
    op.execute("REVOKE UPDATE ON groups FROM opendong_app")
    op.execute("GRANT UPDATE (name, custodian_person_id) ON groups TO opendong_app")
    _replace_count_open(f"SECURITY DEFINER {_PATH}")
    # No event may change between the count and the commit.
    op.execute("LOCK TABLE events IN SHARE ROW EXCLUSIVE MODE")
    op.execute(
        "UPDATE groups g SET open_events = (SELECT count(*) FROM events e "
        f"WHERE e.group_id = g.id AND e.status IN {_OPEN})"
    )
    # b and c.
    _create_functions()
    _replace_guard(_PATH, _TRANSITIONS_0007, _FINALIZE_0007, _ORGANIZER_0007)
    # A trigger fires without EXECUTE; nobody may attach these to a table of their own.
    for signature in TRIGGER_FUNCTIONS:
        op.execute(f"REVOKE ALL ON FUNCTION public.{signature} FROM PUBLIC")
    # d.
    _alter_policies(
        member="(SELECT app_is_group_member())",
        own="organizer_person_id = (SELECT app_current_person_id())",
        new_event="organizer_person_id = (SELECT app_current_person_id())",
    )
    op.execute("CREATE INDEX events_group_date ON events (group_id, start_date DESC, id)")
    # e.
    for signature in EARLIER_DEFINERS + EARLIER_INVOKERS:
        op.execute(f"ALTER FUNCTION public.{signature} {_PATH}")


def downgrade() -> None:
    for signature in EARLIER_DEFINERS + EARLIER_INVOKERS:
        op.execute(f"ALTER FUNCTION public.{signature} {_OLD_PATH}")
    op.execute("DROP INDEX events_group_date")
    # Before the functions go: the policies depend on app_current_person_id().
    _alter_policies(member="app_is_group_member()", own=None, new_event=None)
    for signature in NEW_FUNCTIONS:
        op.execute(f"DROP FUNCTION public.{signature}")
    _replace_guard(_OLD_PATH, _TRANSITIONS_0005, _FINALIZE_0005, _ORGANIZER_0005)
    # CREATE OR REPLACE without SECURITY DEFINER makes it an invoker function again.
    _replace_count_open(_OLD_PATH)
    for signature in TRIGGER_FUNCTIONS:
        op.execute(f"GRANT EXECUTE ON FUNCTION public.{signature} TO PUBLIC")
    op.execute("REVOKE UPDATE (name, custodian_person_id) ON groups FROM opendong_app")
    op.execute("GRANT UPDATE ON groups TO opendong_app")
