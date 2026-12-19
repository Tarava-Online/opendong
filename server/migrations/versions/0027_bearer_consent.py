"""Consent before someone pays another person's share.

Design: docs/adr/0017-bearer-consent.md. Run as ``opendong_owner``. It follows
``0026_activity_push``: the number 0025 belongs to a branch that is not merged yet.

``group_people.bearer_person_id`` stays the only value that decides who pays and who sees an
event. This migration decides when that value, and a dependent's guardian, may change.

- ``bearer_consents`` holds the requests and the consents. The application role reads the rows
  in which the caller asked or is asked and writes none: every write is one of the
  ``SECURITY DEFINER`` functions below or the trigger on ``group_people``. The functions read
  the caller from ``app_current_person_id()``, lock the group row first and the request row
  second, and judge everything after those locks.
- ``group_people_bearer_consent`` is an AFTER row trigger on INSERT and UPDATE. AFTER, for three
  reasons: the foreign keys are checked first, so a reference into another group keeps its old
  error; it judges the row as it will be stored, whatever a BEFORE trigger did to it; and it
  fires at the end of the statement, so a statement that moves a member and their dependents
  together is judged on its result. It judges only columns that changed, so stored values from
  before this migration stay. It also does what a change implies: it ends the consent that no
  longer holds, closes the pending requests concerned and clears the bearer overrides of open
  events that name the former bearer. It is a definer function, because those events include
  ones the caller cannot see.
- ``event_attendees_bearer_override`` judges an override that changes. It is a BEFORE trigger
  and compares with the stored row: the upsert of the attendee list fires the INSERT trigger
  before it finds the conflict, and an unchanged override must save.
- Four push kinds. The enqueue functions take one id, read the recipients from the stored rows
  and queue only for a row changed in the current transaction. ``push_claim`` keeps the body of
  0026 and also drops an unsent request notice whose request is no longer pending.
- Members who have another bearer today get an accepted row with basis ``before_consent``.
  ``group_people`` is not changed.

The downgrade drops the table with all requests and consents, the triggers and the functions,
deletes the queued rows of the four kinds and restores ``push_claim`` and the kind check of 0026.

Revision ID: 0027_bearer_consent
Revises: 0026_activity_push
"""

# ruff: noqa: S608 - every statement is built only from the constants of this file.

from alembic import op

revision = "0027_bearer_consent"
down_revision = "0026_activity_push"
branch_labels = None
depends_on = None

# (signature, executable by the application). Trigger functions fire without EXECUTE.
NEW_FUNCTIONS = (
    ("bearer_request_create(text, uuid, uuid)", True),
    ("bearer_request_accept(uuid)", True),
    ("bearer_request_decline(uuid)", True),
    ("bearer_request_cancel(uuid)", True),
    ("bearer_withdraw(uuid)", True),
    ("my_bearer_request_export()", True),
    ("push_enqueue_bearer_request(uuid)", True),
    ("push_enqueue_bearer_ended(uuid)", True),
    ("push_enqueue_bearer_added(uuid)", True),
    ("bearer_consent_people_guard()", False),
    ("bearer_consent_override_guard()", False),
)

_PATH = "SET search_path = pg_catalog, public, pg_temp"
_DEFINER = f"SECURITY DEFINER {_PATH}"
_LOCK_TIMEOUT = "SET lock_timeout = '2s'"
_OPEN = "('draft', 'scheduled')"

REQUEST_DAYS = 14
DECLINE_WAIT_DAYS = 7

# What is judged after a lock must be read after it, which needs a snapshot per statement.
_READ_COMMITTED = """  IF current_setting('transaction_isolation') <> 'read committed' THEN
    RAISE EXCEPTION 'this write needs the read committed isolation level';
  END IF;"""


def _check(name: str) -> str:
    """The ``USING`` of a named check violation; app/errors.py maps the name to an API error."""
    return f"USING ERRCODE = 'check_violation', CONSTRAINT = '{name}'"


def _raise_bearer() -> str:
    return f"""RAISE EXCEPTION 'this bearer needs consent' {_check("opendong_bearer_consent")};"""


def _raise_guardian() -> str:
    return (
        f"""RAISE EXCEPTION 'this guardian needs consent' {_check("opendong_guardian_consent")};"""
    )


def _create_function(
    signature: str, returns: str, body: str, language: str = "plpgsql", options: str = _DEFINER
) -> None:
    op.execute(
        f"CREATE FUNCTION public.{signature} RETURNS {returns} "
        f"LANGUAGE {language} {options} AS $$ {body} $$"
    )


def _create_table() -> None:
    person = "REFERENCES group_people (group_id, id)"
    op.execute(
        "CREATE TABLE bearer_consents ("
        "id uuid PRIMARY KEY DEFAULT gen_random_uuid(), "
        "group_id uuid NOT NULL REFERENCES groups (id), "
        "kind text NOT NULL CHECK (kind IN ('bearer', 'guardian')), "
        "person_id uuid NOT NULL, "
        "to_person_id uuid NOT NULL, "
        "requested_by_person_id uuid NOT NULL, "
        "status text NOT NULL "
        "CHECK (status IN ('pending', 'accepted', 'declined', 'cancelled', 'ended')), "
        "basis text NOT NULL DEFAULT 'accepted' CHECK (basis IN ('accepted', 'before_consent')), "
        "created_at timestamptz NOT NULL DEFAULT now(), "
        "expires_at timestamptz NOT NULL, "
        "decided_at timestamptz, "
        "ended_at timestamptz, "
        "ended_by_person_id uuid, "
        "CONSTRAINT bearer_consents_person FOREIGN KEY (group_id, person_id) "
        f"{person}, "
        "CONSTRAINT bearer_consents_to FOREIGN KEY (group_id, to_person_id) "
        f"{person}, "
        "CONSTRAINT bearer_consents_requester FOREIGN KEY (group_id, requested_by_person_id) "
        f"{person}, "
        "CONSTRAINT bearer_consents_ended_by FOREIGN KEY (group_id, ended_by_person_id) "
        f"{person}, "
        "CONSTRAINT bearer_consents_two_people CHECK (person_id <> to_person_id), "
        # A member asks for themself.
        "CONSTRAINT bearer_consents_asker CHECK "
        "(kind <> 'bearer' OR requested_by_person_id = person_id), "
        "CONSTRAINT bearer_consents_decided CHECK "
        "((status = 'pending') = (decided_at IS NULL)), "
        "CONSTRAINT bearer_consents_ended CHECK ((status = 'ended') = (ended_at IS NOT NULL)))"
    )
    op.execute(
        "CREATE UNIQUE INDEX bearer_consents_one_pending ON bearer_consents (person_id, kind) "
        "WHERE status = 'pending'"
    )
    op.execute(
        "CREATE UNIQUE INDEX bearer_consents_one_accepted ON bearer_consents (person_id, kind) "
        "WHERE status = 'accepted'"
    )
    op.execute("CREATE INDEX bearer_consents_group ON bearer_consents (group_id, person_id)")
    op.execute("CREATE INDEX bearer_consents_to_person ON bearer_consents (group_id, to_person_id)")
    op.execute("ALTER TABLE bearer_consents ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE bearer_consents FORCE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY bearer_consents_owner ON bearer_consents TO opendong_owner "
        "USING (true) WITH CHECK (true)"
    )
    op.execute(
        "CREATE POLICY bearer_consents_app ON bearer_consents FOR SELECT TO opendong_app "
        "USING (group_id = app_current_group_id() AND app_is_group_member() "
        "AND (requested_by_person_id = app_current_person_id() "
        "OR to_person_id = app_current_person_id()))"
    )
    op.execute("GRANT SELECT ON bearer_consents TO opendong_app")


def _backfill() -> None:
    op.execute(
        "INSERT INTO bearer_consents (group_id, kind, person_id, to_person_id, "
        "requested_by_person_id, status, basis, expires_at, decided_at) "
        "SELECT p.group_id, 'bearer', p.id, p.bearer_person_id, p.id, 'accepted', "
        "'before_consent', now(), now() FROM group_people p "
        "WHERE p.kind = 'member' AND p.left_at IS NULL AND p.bearer_person_id <> p.id"
    )


def _clear_overrides(former: str, people: str) -> str:
    return f"""UPDATE public.event_attendees a SET bearer_override_person_id = NULL
        FROM public.events e
        WHERE e.group_id = a.group_id AND e.id = a.event_id
        AND a.group_id = NEW.group_id AND e.status IN {_OPEN}
        AND a.bearer_override_person_id = {former} AND {people};"""


def _create_people_guard() -> None:
    member_people = """a.person_id IN (SELECT q.id FROM public.group_people q
          WHERE q.group_id = NEW.group_id AND (q.id = NEW.id OR q.guardian_person_id = NEW.id))"""
    ended = """SET status = 'ended', ended_at = now(), ended_by_person_id = v_actor"""
    closed = """SET status = 'cancelled', decided_at = now()"""
    _create_function(
        "bearer_consent_people_guard()",
        "trigger",
        f"""
DECLARE
  v_bearer_changed boolean;
  v_guardian_changed boolean;
  v_left boolean;
  v_actor uuid;
BEGIN
  IF TG_OP = 'INSERT' THEN
    IF NEW.kind = 'member' THEN
      IF NEW.bearer_person_id <> NEW.id THEN
        {_raise_bearer()}
      END IF;
      RETURN NULL;
    END IF;
    -- A write of the application is known by the user its transaction is bound to, whatever
    -- role connected: the API may log in as another role and SET ROLE opendong_app.
    -- current_user cannot tell, this function runs as the owner; and pg_has_role() is true for
    -- every superuser and for any member that is not acting as the application. The login
    -- role itself stays in, so that the application without a bound user is refused too.
    IF (public.app_current_user_id() IS NOT NULL OR session_user = 'opendong_app')
        AND NEW.guardian_person_id IS DISTINCT FROM public.app_current_person_id() THEN
      {_raise_guardian()}
    END IF;
    IF NOT EXISTS (SELECT 1 FROM public.group_people g
        WHERE g.group_id = NEW.group_id AND g.id = NEW.guardian_person_id AND g.kind = 'member'
        AND NEW.bearer_person_id IN (g.id, g.bearer_person_id)) THEN
      {_raise_bearer()}
    END IF;
    RETURN NULL;
  END IF;

  v_bearer_changed := NEW.bearer_person_id IS DISTINCT FROM OLD.bearer_person_id;
  v_guardian_changed := NEW.guardian_person_id IS DISTINCT FROM OLD.guardian_person_id;
  v_left := OLD.left_at IS NULL AND NEW.left_at IS NOT NULL;
  IF NOT (v_bearer_changed OR v_guardian_changed OR v_left) THEN
    RETURN NULL;
  END IF;
  -- The service holds it already. A writer that does not waits for the others here before a
  -- consent is read. A plain departure only ends and closes rows and takes no lock: the guard
  -- of 0013 locks the group for it at commit, and locking here would block that writer while
  -- its statement runs.
  IF v_bearer_changed OR v_guardian_changed THEN
    PERFORM 1 FROM public.groups g WHERE g.id = NEW.group_id FOR NO KEY UPDATE;
  END IF;

  IF NEW.kind = 'member' THEN
    IF v_bearer_changed AND NEW.bearer_person_id <> NEW.id AND NOT EXISTS (
        SELECT 1 FROM public.bearer_consents c
        WHERE c.group_id = NEW.group_id AND c.kind = 'bearer' AND c.person_id = NEW.id
        AND c.to_person_id = NEW.bearer_person_id AND c.status = 'accepted') THEN
      {_raise_bearer()}
    END IF;
  ELSE
    IF v_guardian_changed AND NOT EXISTS (SELECT 1 FROM public.bearer_consents c
        WHERE c.group_id = NEW.group_id AND c.kind = 'guardian' AND c.person_id = NEW.id
        AND c.to_person_id = NEW.guardian_person_id AND c.status = 'accepted'
        AND c.decided_at = now()) THEN
      {_raise_guardian()}
    END IF;
    IF (v_bearer_changed OR v_guardian_changed) AND NOT EXISTS (
        SELECT 1 FROM public.group_people g
        WHERE g.group_id = NEW.group_id AND g.id = NEW.guardian_person_id AND g.kind = 'member'
        AND NEW.bearer_person_id IN (g.id, g.bearer_person_id)) THEN
      {_raise_bearer()}
    END IF;
  END IF;

  -- Who did it. A member who is leaving has their left_at set by now.
  SELECT p.id INTO v_actor FROM public.group_people p
    WHERE p.group_id = NEW.group_id AND p.user_id = public.app_current_user_id()
    AND p.kind = 'member' ORDER BY p.left_at DESC NULLS FIRST LIMIT 1;

  IF NEW.kind = 'member' THEN
    IF v_bearer_changed OR v_left THEN
      UPDATE public.bearer_consents c {ended}
        WHERE c.group_id = NEW.group_id AND c.kind = 'bearer' AND c.status = 'accepted'
        AND c.person_id = NEW.id AND (v_left OR c.to_person_id <> NEW.bearer_person_id);
      UPDATE public.bearer_consents c {closed}
        WHERE c.group_id = NEW.group_id AND c.kind = 'bearer' AND c.status = 'pending'
        AND c.person_id = NEW.id;
    END IF;
    IF v_left OR (v_bearer_changed AND NEW.bearer_person_id <> NEW.id) THEN
      UPDATE public.bearer_consents c {closed}
        WHERE c.group_id = NEW.group_id AND c.status = 'pending' AND c.to_person_id = NEW.id;
    END IF;
    IF v_left THEN
      UPDATE public.bearer_consents c {ended}
        WHERE c.group_id = NEW.group_id AND c.kind = 'bearer' AND c.status = 'accepted'
        AND c.to_person_id = NEW.id;
      UPDATE public.bearer_consents c {closed}
        WHERE c.group_id = NEW.group_id AND c.status = 'pending'
        AND c.requested_by_person_id = NEW.id;
    END IF;
    IF v_bearer_changed THEN
      {_clear_overrides("OLD.bearer_person_id", member_people)}
    END IF;
  ELSE
    IF v_guardian_changed OR v_left THEN
      UPDATE public.bearer_consents c {closed}
        WHERE c.group_id = NEW.group_id AND c.kind = 'guardian' AND c.status = 'pending'
        AND c.person_id = NEW.id;
    END IF;
    IF v_bearer_changed THEN
      {_clear_overrides("OLD.bearer_person_id", "a.person_id = NEW.id")}
    END IF;
    IF v_guardian_changed AND OLD.guardian_person_id <> NEW.bearer_person_id THEN
      {_clear_overrides("OLD.guardian_person_id", "a.person_id = NEW.id")}
    END IF;
  END IF;
  RETURN NULL;
END""",
    )
    op.execute(
        "CREATE TRIGGER group_people_bearer_consent AFTER INSERT OR UPDATE ON group_people "
        "FOR EACH ROW EXECUTE FUNCTION public.bearer_consent_people_guard()"
    )


def _create_override_guard() -> None:
    _create_function(
        "bearer_consent_override_guard()",
        "trigger",
        f"""
BEGIN
  IF NEW.bearer_override_person_id IS NULL THEN
    RETURN NEW;
  END IF;
  IF TG_OP = 'UPDATE' THEN
    IF NEW.bearer_override_person_id IS NOT DISTINCT FROM OLD.bearer_override_person_id
        AND NEW.person_id = OLD.person_id THEN
      RETURN NEW;
    END IF;
  ELSIF EXISTS (SELECT 1 FROM public.event_attendees a
      WHERE a.group_id = NEW.group_id AND a.event_id = NEW.event_id
      AND a.person_id = NEW.person_id
      AND a.bearer_override_person_id = NEW.bearer_override_person_id) THEN
    RETURN NEW;
  END IF;
  IF NEW.bearer_override_person_id = NEW.person_id
      OR NEW.bearer_override_person_id = public.app_current_person_id()
      OR EXISTS (SELECT 1 FROM public.group_people p
        WHERE p.group_id = NEW.group_id AND p.id = NEW.person_id
        AND NEW.bearer_override_person_id IN (p.bearer_person_id, p.guardian_person_id)) THEN
    RETURN NEW;
  END IF;
  -- Someone who is not of the group at all is for the foreign key to refuse.
  IF NOT EXISTS (SELECT 1 FROM public.group_people p
      WHERE p.group_id = NEW.group_id AND p.id = NEW.bearer_override_person_id) THEN
    RETURN NEW;
  END IF;
  RAISE EXCEPTION 'this person cannot be named to pay for the attendee'
    {_check("opendong_override_bearer")};
END""",
    )
    op.execute(
        "CREATE TRIGGER event_attendees_bearer_override "
        "BEFORE INSERT OR UPDATE OF bearer_override_person_id, person_id ON event_attendees "
        "FOR EACH ROW EXECUTE FUNCTION public.bearer_consent_override_guard()"
    )


def _chain(person: str) -> str:
    """Someone would still be paid by ``person`` after they and their household moved."""
    return f"""EXISTS (SELECT 1 FROM public.group_people k
        WHERE k.group_id = v_group AND k.left_at IS NULL AND k.bearer_person_id = {person}
        AND k.id <> {person}
        AND NOT (k.kind = 'dependent' AND k.guardian_person_id = {person}))"""


def _locked(refusal: str) -> str:
    """The group lock and the caller, read again after it."""
    return f"""{_READ_COMMITTED}
  IF v_group IS NULL OR public.app_current_person_id() IS NULL THEN
    {refusal}
  END IF;
  PERFORM 1 FROM public.groups g WHERE g.id = v_group FOR NO KEY UPDATE;
  v_me := public.app_current_person_id();
  IF v_me IS NULL THEN
    {refusal}
  END IF;"""


def _create_request_function() -> None:
    def answer(outcome: str) -> str:
        return f"RETURN QUERY SELECT '{outcome}'::text, NULL::uuid; RETURN;"

    _create_function(
        "bearer_request_create(p_kind text, p_person_id uuid, p_to_person_id uuid)",
        "TABLE (outcome text, request_id uuid)",
        f"""
DECLARE
  v_group uuid := public.app_current_group_id();
  v_me uuid;
  v_person public.group_people%ROWTYPE;
  v_to public.group_people%ROWTYPE;
  v_id uuid;
BEGIN
{_locked(answer("not_found"))}
  SELECT * INTO v_person FROM public.group_people p
    WHERE p.group_id = v_group AND p.id = p_person_id AND p.left_at IS NULL;
  IF NOT FOUND THEN
    {answer("not_found")}
  END IF;
  SELECT p.* INTO v_to FROM public.group_people p JOIN public.users u ON u.id = p.user_id
    WHERE p.group_id = v_group AND p.id = p_to_person_id AND p.kind = 'member'
    AND p.left_at IS NULL AND u.deleted_at IS NULL;
  IF NOT FOUND THEN
    {answer("invalid")}
  END IF;
  IF p_kind = 'bearer' THEN
    IF v_person.kind <> 'member' OR v_person.id <> v_me OR v_to.id = v_me THEN
      {answer("bearer_not_allowed")}
    END IF;
    IF v_person.bearer_person_id = v_to.id THEN
      {answer("holds")}
    END IF;
    IF v_to.bearer_person_id <> v_to.id OR {_chain("v_me")} THEN
      {answer("chain")}
    END IF;
  ELSIF p_kind = 'guardian' THEN
    IF v_person.kind <> 'dependent' THEN
      {answer("invalid")}
    END IF;
    IF v_person.guardian_person_id <> v_me AND NOT EXISTS (SELECT 1 FROM public.group_people a
        WHERE a.group_id = v_group AND a.id = v_me AND a.role = 'admin') THEN
      {answer("not_admin")}
    END IF;
    IF v_person.guardian_person_id = v_to.id THEN
      {answer("holds")}
    END IF;
    -- R8 and R9 of ADR-0004.
    IF v_person.guardian_person_id <> v_me AND v_me IN (v_to.id, v_to.bearer_person_id) THEN
      {answer("guardian_not_allowed")}
    END IF;
  ELSE
    {answer("invalid")}
  END IF;
  IF EXISTS (SELECT 1 FROM public.bearer_consents c
      WHERE c.group_id = v_group AND c.kind = p_kind AND c.person_id = p_person_id
      AND c.to_person_id = p_to_person_id AND c.status = 'declined'
      AND c.decided_at > now() - interval '{DECLINE_WAIT_DAYS} days') THEN
    {answer("declined")}
  END IF;
  SELECT c.id INTO v_id FROM public.bearer_consents c
    WHERE c.group_id = v_group AND c.kind = p_kind AND c.person_id = p_person_id
    AND c.to_person_id = p_to_person_id AND c.requested_by_person_id = v_me
    AND c.status = 'pending' AND c.expires_at > now() FOR UPDATE;
  IF FOUND THEN
    RETURN QUERY SELECT 'exists'::text, v_id;
    RETURN;
  END IF;
  UPDATE public.bearer_consents c SET status = 'cancelled', decided_at = now()
    WHERE c.group_id = v_group AND c.kind = p_kind AND c.person_id = p_person_id
    AND c.status = 'pending';
  INSERT INTO public.bearer_consents
    (group_id, kind, person_id, to_person_id, requested_by_person_id, status, expires_at)
    VALUES (v_group, p_kind, p_person_id, p_to_person_id, v_me, 'pending',
      now() + interval '{REQUEST_DAYS} days')
    RETURNING id INTO v_id;
  RETURN QUERY SELECT 'created'::text, v_id;
END""",
    )


def _create_answer_functions() -> None:
    close = """UPDATE public.bearer_consents c SET status = 'cancelled', decided_at = now()
      WHERE c.id = v_req.id;
    RETURN 'closed';"""
    _create_function(
        "bearer_request_accept(p_request_id uuid)",
        "text",
        f"""
DECLARE
  v_group uuid := public.app_current_group_id();
  v_me uuid;
  v_req public.bearer_consents%ROWTYPE;
  v_person public.group_people%ROWTYPE;
  v_to public.group_people%ROWTYPE;
  v_asker public.group_people%ROWTYPE;
BEGIN
{_locked("RETURN 'not_found';")}
  SELECT * INTO v_req FROM public.bearer_consents c
    WHERE c.group_id = v_group AND c.id = p_request_id AND c.to_person_id = v_me FOR UPDATE;
  IF NOT FOUND THEN
    RETURN 'not_found';
  END IF;
  IF v_req.status <> 'pending' OR v_req.expires_at <= now() THEN
    RETURN 'closed';
  END IF;
  SELECT * INTO v_to FROM public.group_people p WHERE p.group_id = v_group AND p.id = v_me;
  SELECT p.* INTO v_person FROM public.group_people p
    LEFT JOIN public.users u ON u.id = p.user_id
    WHERE p.group_id = v_group AND p.id = v_req.person_id AND p.left_at IS NULL
    AND u.deleted_at IS NULL;
  IF NOT FOUND THEN
    {close}
  END IF;
  SELECT p.* INTO v_asker FROM public.group_people p JOIN public.users u ON u.id = p.user_id
    WHERE p.group_id = v_group AND p.id = v_req.requested_by_person_id AND p.kind = 'member'
    AND p.left_at IS NULL AND u.deleted_at IS NULL;
  IF NOT FOUND THEN
    {close}
  END IF;

  IF v_req.kind = 'bearer' THEN
    IF v_person.kind <> 'member' OR v_person.bearer_person_id = v_me THEN
      {close}
    END IF;
    IF v_to.bearer_person_id <> v_me OR {_chain("v_person.id")} THEN
      RETURN 'chain';
    END IF;
    -- The household with the previous payer ends by the member's own request.
    UPDATE public.bearer_consents c
      SET status = 'ended', ended_at = now(), ended_by_person_id = v_person.id
      WHERE c.group_id = v_group AND c.kind = 'bearer' AND c.person_id = v_person.id
      AND c.status = 'accepted';
    UPDATE public.bearer_consents c SET status = 'accepted', decided_at = now()
      WHERE c.id = v_req.id;
    UPDATE public.group_people p SET bearer_person_id = v_me
      WHERE p.group_id = v_group AND p.id = v_person.id;
    -- R6: the dependents that are paid by the member or by the previous payer come along.
    UPDATE public.group_people d SET bearer_person_id = v_me
      WHERE d.group_id = v_group AND d.left_at IS NULL AND d.kind = 'dependent'
      AND d.guardian_person_id = v_person.id AND d.bearer_person_id <> v_me
      AND d.bearer_person_id IN (v_person.id, v_person.bearer_person_id);
    RETURN 'accepted';
  END IF;

  IF v_person.kind <> 'dependent' OR v_person.guardian_person_id = v_me THEN
    {close}
  END IF;
  -- R8 and R9 again, for the person who asked and with the state of now.
  IF v_person.guardian_person_id <> v_asker.id AND (v_asker.role <> 'admin'
      OR v_asker.id IN (v_me, v_to.bearer_person_id)) THEN
    {close}
  END IF;
  UPDATE public.bearer_consents c SET status = 'accepted', decided_at = now()
    WHERE c.id = v_req.id;
  UPDATE public.group_people d
    SET guardian_person_id = v_me, bearer_person_id = v_to.bearer_person_id
    WHERE d.group_id = v_group AND d.id = v_person.id;
  -- Spent: the hand-over is done and nothing later depends on this row.
  UPDATE public.bearer_consents c
    SET status = 'ended', ended_at = now(), ended_by_person_id = v_me
    WHERE c.id = v_req.id;
  RETURN 'accepted';
END""",
    )

    def answer_function(name: str, mine: str, status: str) -> None:
        _create_function(
            f"{name}(p_request_id uuid)",
            "text",
            f"""
DECLARE
  v_group uuid := public.app_current_group_id();
  v_me uuid;
  v_req public.bearer_consents%ROWTYPE;
BEGIN
{_locked("RETURN 'not_found';")}
  SELECT * INTO v_req FROM public.bearer_consents c
    WHERE c.group_id = v_group AND c.id = p_request_id AND c.{mine} = v_me FOR UPDATE;
  IF NOT FOUND THEN
    RETURN 'not_found';
  END IF;
  IF v_req.status <> 'pending' OR v_req.expires_at <= now() THEN
    RETURN 'closed';
  END IF;
  UPDATE public.bearer_consents c SET status = '{status}', decided_at = now()
    WHERE c.id = v_req.id;
  RETURN '{status}';
END""",
        )

    answer_function("bearer_request_decline", "to_person_id", "declined")
    answer_function("bearer_request_cancel", "requested_by_person_id", "cancelled")

    _create_function(
        "bearer_withdraw(p_person_id uuid)",
        "text",
        f"""
DECLARE
  v_group uuid := public.app_current_group_id();
  v_me uuid;
  v_person public.group_people%ROWTYPE;
BEGIN
{_locked("RETURN 'not_found';")}
  SELECT * INTO v_person FROM public.group_people p
    WHERE p.group_id = v_group AND p.id = p_person_id AND p.kind = 'member'
    AND p.left_at IS NULL FOR NO KEY UPDATE;
  IF NOT FOUND THEN
    RETURN 'not_found';
  END IF;
  IF v_person.bearer_person_id = v_person.id THEN
    RETURN 'unchanged';
  END IF;
  IF v_me NOT IN (v_person.id, v_person.bearer_person_id) AND NOT EXISTS (
      SELECT 1 FROM public.group_people a
      WHERE a.group_id = v_group AND a.id = v_me AND a.role = 'admin') THEN
    RETURN 'not_allowed';
  END IF;
  UPDATE public.group_people p SET bearer_person_id = p.id
    WHERE p.group_id = v_group AND p.id = v_person.id;
  -- R6 and R10: the dependents come back with the member.
  UPDATE public.group_people d SET bearer_person_id = v_person.id
    WHERE d.group_id = v_group AND d.left_at IS NULL AND d.kind = 'dependent'
    AND d.guardian_person_id = v_person.id
    AND d.bearer_person_id = v_person.bearer_person_id;
  RETURN 'withdrawn';
END""",
    )


def _create_export() -> None:
    # The caller's own side in every membership, the left ones too. No other person.
    _create_function(
        "my_bearer_request_export()",
        "TABLE (id uuid, group_id uuid, kind text, direction text, status text, basis text, "
        "created_at timestamptz, expires_at timestamptz, decided_at timestamptz, "
        "ended_at timestamptz)",
        "SELECT c.id, c.group_id, c.kind, "
        "CASE WHEN c.to_person_id = p.id THEN 'received' ELSE 'sent' END, "
        "c.status, c.basis, c.created_at, c.expires_at, c.decided_at, c.ended_at "
        "FROM public.group_people p JOIN public.users u ON u.id = p.user_id "
        "JOIN public.bearer_consents c ON c.group_id = p.group_id "
        "AND (c.requested_by_person_id = p.id OR c.to_person_id = p.id) "
        "WHERE p.user_id = public.app_current_user_id() AND p.kind = 'member' "
        "AND u.deleted_at IS NULL ORDER BY c.created_at, c.id",
        "sql",
        f"STABLE {_DEFINER}",
    )


# ---------------------------------------------------------------- push
_KINDS_0026 = (
    "'event_finalized', 'transfer_pending', 'transfer_confirmed', 'transfer_rejected', "
    "'chat_message', 'event_files'"
)
_KINDS_0027 = f"{_KINDS_0026}, 'bearer_request', 'bearer_accepted', 'bearer_ended', 'bearer_added'"


def _replace_kind_check(kinds: str) -> None:
    op.execute(
        "ALTER TABLE push_outbox DROP CONSTRAINT push_outbox_kind_check, "
        f"ADD CONSTRAINT push_outbox_kind_check CHECK (kind IN ({kinds}))"
    )


def _queue(kind: str, object_id: str) -> str:
    """One row per subscription of the people in ``v_people`` who are active members with a live
    account, never for the caller. A sent row for the same object is queued again."""
    return f"""  WITH target AS (
    SELECT s.session_id FROM public.push_subscriptions s
      WHERE s.user_id IN (SELECT p.user_id FROM public.group_people p
        JOIN public.users u ON u.id = p.user_id
        WHERE p.group_id = v_group AND p.id = ANY(v_people) AND p.kind = 'member'
        AND p.left_at IS NULL AND u.deleted_at IS NULL)
      AND s.user_id IS DISTINCT FROM v_user
      ORDER BY s.session_id FOR KEY SHARE SKIP LOCKED)
  INSERT INTO public.push_outbox AS o (session_id, kind, group_id, object_id)
    SELECT t.session_id, {kind}, v_group, {object_id} FROM target t ORDER BY t.session_id
    ON CONFLICT (session_id, kind, group_id, object_id) DO UPDATE
      SET sent_at = NULL, attempts = 0, created_at = now(), next_attempt_at = now()
      WHERE o.sent_at IS NOT NULL;"""


def _create_enqueue_functions() -> None:
    options = f"{_DEFINER} {_LOCK_TIMEOUT}"
    # A request the caller made in this transaction, or one the caller accepted in it. An
    # accepted hand-over is already spent (ended) when this runs.
    _create_function(
        "push_enqueue_bearer_request(p_request_id uuid)",
        "void",
        f"""
DECLARE
  v_group uuid := public.app_current_group_id();
  v_user uuid := public.app_current_user_id();
  v_me uuid := public.app_current_person_id();
  v_req public.bearer_consents%ROWTYPE;
  v_kind text;
  v_people uuid[];
BEGIN
  IF v_group IS NULL OR v_user IS NULL OR v_me IS NULL THEN
    RETURN;
  END IF;
  SELECT * INTO v_req FROM public.bearer_consents c
    WHERE c.group_id = v_group AND c.id = p_request_id;
  IF NOT FOUND THEN
    RETURN;
  END IF;
  IF v_req.status = 'pending' AND v_req.created_at = now()
      AND v_req.requested_by_person_id = v_me THEN
    v_kind := 'bearer_request';
    v_people := ARRAY[v_req.to_person_id];
  ELSIF v_req.decided_at = now() AND v_req.to_person_id = v_me AND v_req.basis = 'accepted'
      AND (v_req.status = 'accepted' OR (v_req.kind = 'guardian' AND v_req.status = 'ended')) THEN
    v_kind := 'bearer_accepted';
    v_people := ARRAY[v_req.requested_by_person_id];
  ELSE
    RETURN;
  END IF;
{_queue("v_kind", "v_req.id")}
END""",
        options=options,
    )
    # The households of one person that ended in this transaction. The caller may have left
    # in it (leaving, account deletion). A spent hand-over is not a household.
    _create_function(
        "push_enqueue_bearer_ended(p_person_id uuid)",
        "void",
        f"""
DECLARE
  v_group uuid := public.app_current_group_id();
  v_user uuid := public.app_current_user_id();
  v_row record;
  v_people uuid[];
BEGIN
  IF v_group IS NULL OR v_user IS NULL OR NOT EXISTS (SELECT 1 FROM public.group_people p
      WHERE p.group_id = v_group AND p.user_id = v_user AND p.kind = 'member'
      AND (p.left_at IS NULL OR p.left_at = now())) THEN
    RETURN;
  END IF;
  FOR v_row IN SELECT c.id, c.person_id, c.to_person_id, c.ended_by_person_id
      FROM public.bearer_consents c
      WHERE c.group_id = v_group AND c.kind = 'bearer' AND c.status = 'ended'
      AND c.ended_at = now() AND p_person_id IN (c.person_id, c.to_person_id)
      ORDER BY c.id LOOP
    v_people := array_remove(ARRAY[v_row.person_id, v_row.to_person_id],
      v_row.ended_by_person_id);
{_queue("'bearer_ended'", "v_row.id")}
  END LOOP;
END""",
        options=options,
    )
    # A dependent created or handed over in this transaction, whose share is paid by someone
    # who is neither its guardian nor the caller.
    _create_function(
        "push_enqueue_bearer_added(p_dependent_id uuid)",
        "void",
        f"""
DECLARE
  v_group uuid := public.app_current_group_id();
  v_user uuid := public.app_current_user_id();
  v_me uuid := public.app_current_person_id();
  v_people uuid[];
BEGIN
  IF v_group IS NULL OR v_user IS NULL OR v_me IS NULL THEN
    RETURN;
  END IF;
  SELECT ARRAY[d.bearer_person_id] INTO v_people FROM public.group_people d
    WHERE d.group_id = v_group AND d.id = p_dependent_id AND d.kind = 'dependent'
    AND d.left_at IS NULL
    AND d.bearer_person_id <> d.guardian_person_id AND d.bearer_person_id <> v_me
    AND (d.joined_at = now() OR EXISTS (SELECT 1 FROM public.bearer_consents c
      WHERE c.group_id = v_group AND c.kind = 'guardian' AND c.person_id = d.id
      AND c.to_person_id = d.guardian_person_id AND c.status = 'ended'
      AND c.decided_at = now()));
  IF NOT FOUND THEN
    RETURN;
  END IF;
{_queue("'bearer_added'", "p_dependent_id")}
END""",
        options=options,
    )


# The further reasons of 0026 to drop a queued notice, character for character.
_CLAIM_0026 = """
  OR (o.kind IN ('chat_message', 'event_files') AND NOT EXISTS (
      SELECT 1 FROM public.push_subscriptions p
      WHERE p.session_id = o.session_id
      AND public.push_event_visible(o.group_id, o.object_id, p.user_id)))
  OR (o.kind = 'chat_message' AND NOT EXISTS (SELECT 1 FROM public.push_subscriptions p
      JOIN public.chat_conversations c
        ON c.group_id = o.group_id AND c.kind = 'event' AND c.subject_id = o.object_id
      JOIN public.chat_messages m ON m.conversation_id = c.id
      WHERE p.session_id = o.session_id
      AND m.seq > COALESCE((SELECT r.last_read_seq FROM public.chat_reads r
        WHERE r.conversation_id = c.id AND r.user_id = p.user_id), 0)
      AND m.sender_user_id <> p.user_id AND m.deleted_at IS NULL
      AND NOT EXISTS (SELECT 1 FROM public.chat_hidden h
        WHERE h.message_id = m.id AND h.user_id = p.user_id)))
  OR (o.kind = 'event_files' AND NOT EXISTS (SELECT 1 FROM public.push_subscriptions p
      JOIN public.event_files f ON f.group_id = o.group_id AND f.event_id = o.object_id
      JOIN public.group_people g ON g.group_id = f.group_id AND g.id = f.uploaded_by_person_id
      WHERE p.session_id = o.session_id AND g.user_id IS DISTINCT FROM p.user_id
      AND f.created_at >= o.created_at - interval '1 second'))"""

_CLAIM_0027 = (
    _CLAIM_0026
    + """
  OR (o.kind = 'bearer_request' AND NOT EXISTS (SELECT 1 FROM public.bearer_consents b
      WHERE b.group_id = o.group_id AND b.id = o.object_id AND b.status = 'pending'
      AND b.expires_at > now()))"""
)


def _replace_claim(more: str) -> None:
    """``push_claim`` as 0026 writes it, with ``more`` among the reasons to drop a queued
    notice. CREATE OR REPLACE keeps the owner and the grants."""
    body = f"""
DELETE FROM public.push_subscriptions p WHERE NOT EXISTS (
  SELECT 1 FROM public.sessions s JOIN public.users u ON u.id = s.user_id
    WHERE s.id = p.session_id AND s.revoked_at IS NULL AND u.deleted_at IS NULL
    AND (p_max_idle IS NULL OR s.last_seen_at > now() - p_max_idle));
DELETE FROM public.push_outbox o WHERE o.sent_at IS NULL AND (
  NOT EXISTS (SELECT 1 FROM public.push_subscriptions p
      JOIN public.group_people g ON g.user_id = p.user_id
      JOIN public.users u ON u.id = g.user_id
      WHERE p.session_id = o.session_id AND g.group_id = o.group_id AND g.kind = 'member'
      AND g.left_at IS NULL AND u.deleted_at IS NULL)
  OR (o.kind = 'transfer_pending' AND NOT EXISTS (SELECT 1 FROM public.ledger_transfers t
      WHERE t.group_id = o.group_id AND t.id = o.object_id AND t.status = 'pending'))
  OR (o.kind = 'event_finalized' AND NOT EXISTS (SELECT 1 FROM public.events e
      WHERE e.group_id = o.group_id AND e.id = o.object_id AND e.status = 'finalized')){more});
DELETE FROM public.push_outbox o WHERE o.sent_at < now() - interval '24 hours'
  OR (o.sent_at IS NULL AND o.created_at < now() - interval '24 hours');
UPDATE public.push_outbox o SET sent_at = now()
  WHERE o.sent_at IS NULL AND o.attempts >= 5 AND o.next_attempt_at <= now();
WITH due AS MATERIALIZED (
  SELECT q.id FROM public.push_outbox q
    WHERE q.sent_at IS NULL AND q.next_attempt_at <= now()
    ORDER BY q.next_attempt_at, q.id
    LIMIT LEAST(GREATEST(COALESCE(p_limit, 0), 0), 100)
    FOR UPDATE SKIP LOCKED)
UPDATE public.push_outbox o
  SET attempts = o.attempts + 1,
    next_attempt_at = now() + interval '1 minute' * power(5, o.attempts)
  FROM due, public.push_subscriptions p
  WHERE o.id = due.id AND p.session_id = o.session_id
  RETURNING o.id, o.session_id, o.kind, o.group_id, o.object_id, o.attempts, p.endpoint,
    p.p256dh, p.auth"""
    op.execute(
        "CREATE OR REPLACE FUNCTION public.push_claim(p_limit integer, p_max_idle interval) "
        "RETURNS TABLE (id uuid, session_id uuid, kind text, group_id uuid, object_id uuid, "
        "attempts integer, endpoint text, p256dh text, auth text) "
        f"LANGUAGE sql {_DEFINER}  AS $$ {body} $$"
    )


def upgrade() -> None:
    _create_table()
    _backfill()
    _create_request_function()
    _create_answer_functions()
    _create_export()
    _replace_kind_check(_KINDS_0027)
    _create_enqueue_functions()
    _replace_claim(_CLAIM_0027)
    _create_people_guard()
    _create_override_guard()
    for signature, for_app in NEW_FUNCTIONS:
        op.execute(f"REVOKE ALL ON FUNCTION public.{signature} FROM PUBLIC")
        if for_app:
            op.execute(f"GRANT EXECUTE ON FUNCTION public.{signature} TO opendong_app")


def downgrade() -> None:
    op.execute("DROP TRIGGER event_attendees_bearer_override ON event_attendees")
    op.execute("DROP TRIGGER group_people_bearer_consent ON group_people")
    op.execute(
        "DELETE FROM push_outbox WHERE kind IN "
        "('bearer_request', 'bearer_accepted', 'bearer_ended', 'bearer_added')"
    )
    _replace_kind_check(_KINDS_0026)
    _replace_claim(_CLAIM_0026)
    for signature, _ in NEW_FUNCTIONS:
        op.execute(f"DROP FUNCTION public.{signature}")
    op.execute("DROP TABLE bearer_consents")
