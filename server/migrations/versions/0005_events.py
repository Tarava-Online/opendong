"""Events, attendees and guests with forced RLS, lifecycle triggers and two definer functions.

Design: docs/adr/0005-events-attendance-lifecycle.md. Run as ``opendong_owner``.

The application role reaches an event only when ``app_can_see_event()`` says so; the two
``SECURITY DEFINER`` functions are the only ones this migration adds. The triggers run as the
caller and enforce the transition table and the read-only rule below the service. They also keep
``groups.open_events``, the count behind the limit of open events per group: the creator may not
see every event of the group, so counting rows under RLS would be wrong.

The downgrade drops the three tables and with them every event.

Revision ID: 0005_events
Revises: 0004_groups
"""

# ruff: noqa: S608 - every statement is built only from the constants of this file.

from alembic import op

revision = "0005_events"
down_revision = "0004_groups"
branch_labels = None
depends_on = None

TABLES = ("events", "event_attendees", "event_guests")
FUNCTIONS = ("app_can_see_event(uuid)", "events_release_left_people()")
TRIGGER_FUNCTIONS = ("events_guard()", "events_child_guard()", "events_count_open()")

_DEFINER = "SECURITY DEFINER SET search_path = pg_catalog, public"
_INVOKER = "SET search_path = pg_catalog, public"
_OPEN = "('draft', 'scheduled')"


def _create_tables() -> None:
    op.execute(
        "ALTER TABLE groups ADD COLUMN open_events integer NOT NULL DEFAULT 0 "
        "CONSTRAINT groups_open_events CHECK (open_events >= 0)"
    )
    op.execute(
        "CREATE TABLE events ("
        "id uuid PRIMARY KEY DEFAULT gen_random_uuid(), "
        "group_id uuid NOT NULL REFERENCES groups (id), "
        "name text NOT NULL CHECK (char_length(name) BETWEEN 1 AND 64), "
        "status text NOT NULL DEFAULT 'draft' "
        "CHECK (status IN ('draft', 'scheduled', 'cancelled', 'finalized', 'settled')), "
        "start_date date NOT NULL, "
        "end_date date, "
        "start_time time, "
        "location_label text CHECK (char_length(location_label) BETWEEN 1 AND 120), "
        "latitude numeric(8,6) CHECK (latitude BETWEEN -90 AND 90), "
        "longitude numeric(9,6) CHECK (longitude BETWEEN -180 AND 180), "
        "organizer_person_id uuid NOT NULL, "
        "created_at timestamptz NOT NULL DEFAULT now(), "
        "updated_at timestamptz NOT NULL DEFAULT now(), "
        "published_at timestamptz, "
        "cancelled_at timestamptz, "
        "finalized_at timestamptz, "
        "settled_at timestamptz, "
        "CONSTRAINT events_in_group UNIQUE (group_id, id), "
        "CONSTRAINT events_organizer FOREIGN KEY (group_id, organizer_person_id) "
        "REFERENCES group_people (group_id, id), "
        "CONSTRAINT events_dates CHECK ("
        "start_date BETWEEN DATE '2000-01-01' AND DATE '2100-12-31' AND "
        "(end_date IS NULL OR (end_date BETWEEN start_date AND DATE '2100-12-31' "
        "AND end_date - start_date <= 90))), "
        # A draft was never published, a live or finished event was; a cancelled one either way.
        "CONSTRAINT events_published CHECK (status = 'cancelled' "
        "OR (status = 'draft') = (published_at IS NULL)), "
        "CONSTRAINT events_coordinates CHECK ((latitude IS NULL) = (longitude IS NULL)))"
    )
    op.execute("CREATE INDEX events_group_status_date ON events (group_id, status, start_date)")
    op.execute(
        "CREATE TABLE event_attendees ("
        "id uuid PRIMARY KEY DEFAULT gen_random_uuid(), "
        "event_id uuid NOT NULL, "
        "group_id uuid NOT NULL, "
        "person_id uuid NOT NULL, "
        "weight_override_permille integer CHECK (weight_override_permille BETWEEN 1 AND 1000), "
        "bearer_override_person_id uuid, "
        "weight_permille_snapshot integer CHECK (weight_permille_snapshot BETWEEN 1 AND 1000), "
        "bearer_person_id_snapshot uuid, "
        "created_at timestamptz NOT NULL DEFAULT now(), "
        # Also the index for lookups by event_id.
        "CONSTRAINT event_attendees_once UNIQUE (event_id, person_id), "
        "CONSTRAINT event_attendees_event FOREIGN KEY (group_id, event_id) "
        "REFERENCES events (group_id, id), "
        "CONSTRAINT event_attendees_person FOREIGN KEY (group_id, person_id) "
        "REFERENCES group_people (group_id, id), "
        "CONSTRAINT event_attendees_bearer_override "
        "FOREIGN KEY (group_id, bearer_override_person_id) "
        "REFERENCES group_people (group_id, id), "
        "CONSTRAINT event_attendees_bearer_snapshot "
        "FOREIGN KEY (group_id, bearer_person_id_snapshot) "
        "REFERENCES group_people (group_id, id), "
        "CONSTRAINT event_attendees_snapshot CHECK "
        "((weight_permille_snapshot IS NULL) = (bearer_person_id_snapshot IS NULL)))"
    )
    op.execute(
        "CREATE TABLE event_guests ("
        "id uuid PRIMARY KEY DEFAULT gen_random_uuid(), "
        "event_id uuid NOT NULL, "
        "group_id uuid NOT NULL, "
        "display_name text NOT NULL CHECK (char_length(display_name) BETWEEN 1 AND 64), "
        "weight_permille integer NOT NULL CHECK (weight_permille BETWEEN 1 AND 1000), "
        "mode text NOT NULL CHECK (mode IN ('self', 'sponsor', 'shared')), "
        "sponsor_person_id uuid, "
        "created_at timestamptz NOT NULL DEFAULT now(), "
        "CONSTRAINT event_guests_event FOREIGN KEY (group_id, event_id) "
        "REFERENCES events (group_id, id), "
        "CONSTRAINT event_guests_sponsor FOREIGN KEY (group_id, sponsor_person_id) "
        "REFERENCES group_people (group_id, id), "
        "CONSTRAINT event_guests_mode_shape CHECK "
        "((sponsor_person_id IS NOT NULL) = (mode = 'sponsor')))"
    )
    op.execute("CREATE INDEX event_guests_event_id ON event_guests (event_id)")


def _create_triggers() -> None:
    # The transition table of ADR-0005. `finalized -> settled` belongs to E5 and may change
    # nothing else.
    op.execute(
        f"CREATE FUNCTION events_guard() RETURNS trigger LANGUAGE plpgsql {_INVOKER} AS $$ "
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
    IF OLD.status IN {_OPEN} THEN
      IF NEW.status <> OLD.status AND NOT (
           (OLD.status = 'draft' AND NEW.status IN ('scheduled', 'cancelled'))
           OR (OLD.status = 'scheduled' AND NEW.status IN ('cancelled', 'finalized'))) THEN
        RAISE EXCEPTION 'invalid event transition' USING ERRCODE = 'check_violation';
      END IF;
    ELSIF NOT (OLD.status = 'finalized' AND NEW.status = 'settled'
        AND to_jsonb(NEW) - ARRAY['status', 'settled_at', 'updated_at']
          = to_jsonb(OLD) - ARRAY['status', 'settled_at', 'updated_at']) THEN
      RAISE EXCEPTION 'event is read-only' USING ERRCODE = 'check_violation';
    END IF;
    -- Visibility depends on it: set by publishing and never otherwise.
    IF NEW.published_at IS DISTINCT FROM OLD.published_at
        AND NOT (OLD.status = 'draft' AND NEW.status = 'scheduled') THEN
      RAISE EXCEPTION 'only publishing sets published_at' USING ERRCODE = 'check_violation';
    END IF;
    IF OLD.status = 'scheduled' AND NEW.status = 'finalized' AND EXISTS (
        SELECT 1 FROM public.event_attendees a WHERE a.event_id = NEW.id
        AND (a.weight_permille_snapshot IS NULL OR a.bearer_person_id_snapshot IS NULL)) THEN
      RAISE EXCEPTION 'every attendance needs its snapshot' USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.organizer_person_id = OLD.organizer_person_id THEN
      RETURN NEW;
    END IF;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM public.group_people p
      WHERE p.group_id = NEW.group_id AND p.id = NEW.organizer_person_id
      AND p.kind = 'member' AND p.left_at IS NULL) THEN
    RAISE EXCEPTION 'the organizer must be an active member' USING ERRCODE = 'check_violation';
  END IF;
  RETURN NEW;
END $$"""
    )
    # Fails closed: an event the caller cannot read counts as read-only.
    op.execute(
        f"CREATE FUNCTION events_child_guard() RETURNS trigger LANGUAGE plpgsql {_INVOKER} AS $$ "
        f"""
DECLARE
  v_event uuid;
  v_status text;
BEGIN
  IF TG_OP = 'DELETE' THEN
    v_event := OLD.event_id;
  ELSE
    v_event := NEW.event_id;
  END IF;
  IF TG_OP = 'UPDATE' THEN
    IF NEW.id <> OLD.id OR NEW.event_id <> OLD.event_id OR NEW.group_id <> OLD.group_id THEN
      RAISE EXCEPTION 'a row cannot move to another event' USING ERRCODE = 'check_violation';
    END IF;
  END IF;
  SELECT e.status INTO v_status FROM public.events e WHERE e.id = v_event FOR SHARE;
  IF v_status IS NULL OR v_status NOT IN {_OPEN} THEN
    RAISE EXCEPTION 'event is read-only' USING ERRCODE = 'check_violation';
  END IF;
  IF TG_OP = 'DELETE' THEN
    RETURN OLD;
  END IF;
  RETURN NEW;
END $$"""
    )
    op.execute(
        f"CREATE FUNCTION events_count_open() RETURNS trigger LANGUAGE plpgsql {_INVOKER} AS $$ "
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
    op.execute(
        "CREATE TRIGGER events_guard BEFORE INSERT OR UPDATE OR DELETE ON events "
        "FOR EACH ROW EXECUTE FUNCTION events_guard()"
    )
    op.execute(
        "CREATE TRIGGER events_count_open AFTER INSERT OR UPDATE OR DELETE ON events "
        "FOR EACH ROW EXECUTE FUNCTION events_count_open()"
    )
    for table in ("event_attendees", "event_guests"):
        op.execute(
            f"CREATE TRIGGER {table}_guard BEFORE INSERT OR UPDATE OR DELETE ON {table} "
            "FOR EACH ROW EXECUTE FUNCTION events_child_guard()"
        )


def _create_functions() -> None:
    # Visibility rules 1 to 3. "Not a draft" of rules 2 and 3 is "was published", so that a
    # cancelled draft stays with its organizer. STABLE: inside a policy it sees the rows as they
    # were when the statement began.
    op.execute(
        "CREATE FUNCTION app_can_see_event(p_event_id uuid) RETURNS boolean LANGUAGE sql STABLE "
        f"{_DEFINER} AS $$ "
        "SELECT EXISTS (SELECT 1 FROM public.events e "
        "JOIN public.group_people me ON me.group_id = e.group_id "
        "AND me.user_id = public.app_current_user_id() "
        "AND me.kind = 'member' AND me.left_at IS NULL "
        "WHERE e.id = p_event_id AND e.group_id = public.app_current_group_id() "
        "AND public.app_is_group_member() "
        "AND (e.organizer_person_id = me.id OR (e.published_at IS NOT NULL AND EXISTS ("
        "SELECT 1 FROM public.event_attendees a "
        "JOIN public.group_people p ON p.group_id = a.group_id AND p.id = a.person_id "
        "WHERE a.event_id = e.id AND (a.person_id = me.id OR (p.kind = 'dependent' "
        "AND COALESCE(a.bearer_person_id_snapshot, a.bearer_override_person_id, "
        "p.bearer_person_id) = me.id)))))) $$"
    )
    # Acts only on persons of the current group that have already left. The caller may have just
    # left, so any member row of theirs in the group (active or not) is enough to call it.
    op.execute(
        "CREATE FUNCTION events_release_left_people() RETURNS void LANGUAGE plpgsql "
        f"{_DEFINER} AS $$ "
        f"""
DECLARE
  v_group uuid := public.app_current_group_id();
  v_event record;
  v_heir uuid;
BEGIN
  IF NOT EXISTS (SELECT 1 FROM public.group_people p
      WHERE p.group_id = v_group AND p.user_id = public.app_current_user_id()
      AND p.kind = 'member') THEN
    RETURN;
  END IF;
  PERFORM 1 FROM public.events e
    WHERE e.group_id = v_group AND e.status IN {_OPEN} ORDER BY e.id FOR UPDATE;
  UPDATE public.event_guests g SET mode = 'self', sponsor_person_id = NULL
    FROM public.events e, public.group_people p
    WHERE e.id = g.event_id AND e.group_id = v_group AND e.status IN {_OPEN}
    AND p.group_id = v_group AND p.id = g.sponsor_person_id AND p.left_at IS NOT NULL;
  UPDATE public.event_attendees a SET bearer_override_person_id = NULL
    FROM public.events e, public.group_people p
    WHERE e.id = a.event_id AND e.group_id = v_group AND e.status IN {_OPEN}
    AND p.group_id = v_group AND p.id = a.bearer_override_person_id
    AND p.left_at IS NOT NULL;
  DELETE FROM public.event_attendees a
    USING public.events e, public.group_people p
    WHERE e.id = a.event_id AND e.group_id = v_group AND e.status IN {_OPEN}
    AND p.group_id = v_group AND p.id = a.person_id AND p.left_at IS NOT NULL;
  FOR v_event IN
    SELECT e.id, e.status FROM public.events e
    JOIN public.group_people o ON o.group_id = e.group_id AND o.id = e.organizer_person_id
    WHERE e.group_id = v_group AND e.status IN {_OPEN} AND o.left_at IS NOT NULL
    ORDER BY e.id
  LOOP
    SELECT p.id INTO v_heir FROM public.event_attendees a
      JOIN public.group_people p ON p.group_id = a.group_id AND p.id = a.person_id
      WHERE a.event_id = v_event.id AND p.kind = 'member' AND p.left_at IS NULL
      ORDER BY p.joined_at, p.id LIMIT 1;
    IF FOUND THEN
      UPDATE public.events e SET organizer_person_id = v_heir, updated_at = now()
        WHERE e.id = v_event.id;
    ELSIF v_event.status = 'draft' THEN
      DELETE FROM public.event_guests g WHERE g.event_id = v_event.id;
      DELETE FROM public.event_attendees a WHERE a.event_id = v_event.id;
      DELETE FROM public.events e WHERE e.id = v_event.id;
    ELSE
      UPDATE public.events e
        SET status = 'cancelled', cancelled_at = now(), updated_at = now()
        WHERE e.id = v_event.id;
    END IF;
  END LOOP;
END $$"""
    )
    for signature in FUNCTIONS:
        op.execute(f"REVOKE ALL ON FUNCTION {signature} FROM PUBLIC")
        op.execute(f"GRANT EXECUTE ON FUNCTION {signature} TO opendong_app")


def _create_policies() -> None:
    for table in TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        # FORCE applies RLS to the owner too; the SECURITY DEFINER functions run as the owner.
        op.execute(
            f"CREATE POLICY {table}_owner ON {table} TO opendong_owner "
            "USING (true) WITH CHECK (true)"
        )
        event = "id" if table == "events" else "event_id"
        member = "group_id = app_current_group_id() AND app_is_group_member()"
        visible = f"{member} AND app_can_see_event({event})"
        # A new event has no row yet that the visibility test could find, and an organizer
        # transfer must pass its own check: the events checks do not repeat visibility.
        insert_check = member if table == "events" else visible
        delete = f"{visible} AND status = 'draft'" if table == "events" else visible
        op.execute(
            f"CREATE POLICY {table}_select ON {table} FOR SELECT TO opendong_app USING ({visible})"
        )
        op.execute(
            f"CREATE POLICY {table}_insert ON {table} FOR INSERT TO opendong_app "
            f"WITH CHECK ({insert_check})"
        )
        op.execute(
            f"CREATE POLICY {table}_update ON {table} FOR UPDATE TO opendong_app "
            f"USING ({visible}) WITH CHECK ({member})"
        )
        op.execute(
            f"CREATE POLICY {table}_delete ON {table} FOR DELETE TO opendong_app USING ({delete})"
        )
        op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON {table} TO opendong_app")


def upgrade() -> None:
    _create_tables()
    _create_triggers()
    _create_functions()
    _create_policies()


def downgrade() -> None:
    # Tables first: their policies and triggers depend on the functions.
    op.execute("DROP TABLE event_guests, event_attendees, events")
    for signature in FUNCTIONS + TRIGGER_FUNCTIONS:
        op.execute(f"DROP FUNCTION {signature}")
    op.execute("ALTER TABLE groups DROP COLUMN open_events")
