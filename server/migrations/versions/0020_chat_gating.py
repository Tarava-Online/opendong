"""Chat gating by entitlements (ADR-0011, "Chat rules"): the database half.

Design: docs/adr/0011-paid-modules-bazaar.md. Run as ``opendong_owner``. The number is
provisional: the event files migration will move to 0021 and the commander renumbers at merge
time if another migration lands first.

**One copy of the rule, in SQL.** ``chat_gate_reason(event, user)`` answers whether ``user`` may
post in the conversation of ``event`` as far as money goes: NULL (no objection), ``locked`` (the
conversation is not unlocked) or ``not_paid`` (it is unlocked, the user has no entitlement of
their own). ``chat_access`` (``can_post`` and ``read_only_reason``) and ``chat_audience``
(``can_post`` of every member) both call it, and so do all the functions of the chat module that
ask ``chat_access`` (``chat_open`` and with it every write, ``chat_state``, ``chat_members``,
``chat_summaries``, ``chat_publish_view``). ``can_read``, ``can_moderate`` and the visibility of
ADR-0005 do not change. The Python adapters only call these functions.

**Who has paid is private.** ``chat_access`` answers ``not_paid`` to the member it is asked for,
which is their own answer. ``chat_audience`` (the members list, which every member reads) takes
only the event status and the ``locked`` state into account, never ``not_paid``: it must not show
who has paid. In an unlocked conversation every member of the list therefore has the same
``can_post``; what a member may do is in their own ``chat_access``.

**The switch is in the database.** ``billing_config`` has one row (a CHECK on its key keeps it
one), forced row level security, an owner-only policy for SELECT, INSERT and UPDATE (no DELETE:
a missing row would read as "off") and no privilege for ``opendong_app``. ``billing_enforced()``
reads it. A per-session setting would fail open and the application role could flip it. The
owner CLI (``python -m app.billing.cli enforce on|off|status``) writes it. Off (the default)
makes ``chat_gate_reason`` answer NULL, so ``chat_access`` and ``chat_audience`` answer exactly
as ``0018_chat`` made them. The SQL gate reads the row on every call, so a flip counts at once
for every process; only the ``enforced`` flag that ``/billing/products``, ``/billing/entitlements``
and the Python helper report is cached in the process for a few seconds. A BEFORE TRUNCATE trigger
on ``billing_config`` and on ``event_chat_unlocks`` raises, so enforcement cannot be turned off by
emptying the table (the owner has no DELETE policy either).

**The stored unlock.** ``event_chat_unlocks`` (one row per event: who unlocked, by which purchase
or which grant) is written by ``chat_unlock_store(event, user)``, a VOLATILE function with the one
copy of the source order (the user's active chat purchase, else a chat grant of theirs or of the
event's group that covers them; no row when they hold none; a valid row is kept, an invalid one is
replaced). Three callers: ``chat_unlock_event(event)``, which the send path calls in its own
transaction before ``chat_send`` (the user is the organizer); a BEFORE UPDATE OF
``organizer_person_id`` trigger on ``events`` (the user is the *outgoing* organizer); and a BEFORE
UPDATE OF ``left_at, kind`` trigger on ``group_people`` for a member who stops being an active
member (the user is that member, for every event of theirs that is not cancelled). The unlock is
therefore stored **at the change**: an organizer who bought the module and hands the role over, or
leaves, before anyone posted does not take the unlock with them. The triggers write nothing when
the switch is off, never raise, take no lock on the account row (see ``_UNLOCK_STORE``) and so
cannot block the change or deadlock with an account deletion. ``chat_access`` is STABLE and may
run in a read only transaction, so it never writes: it answers "unlocked" when a *valid* stored
row exists **or** the current organizer holds a chat entitlement now. Until a write path has run,
a reader therefore sees the same answer the writer will store.

*When is a stored unlock valid* (``chat_unlock_valid``): while its source is. A purchase source
is valid while the purchase is ``active`` (not ``refunded``); a grant source is valid while it is
not revoked and not expired. The organizer leaving, being replaced or losing the role changes
nothing: the row does not depend on who the organizer is now. **The deletion of the account that
holds the source also ends the unlock.** 0019 releases a deleted account's purchases, intents and
user grants (it deletes the rows, so the person can bind the token again to a new account), and
both keys of ``event_chat_unlocks`` are ``ON DELETE CASCADE``: the deletion neither fails nor
leaves a conversation unlocked by a purchase that no longer exists, and the same token can then
not unlock conversations for two accounts. The conversation is locked again and unlocks anew at
the next post of a member whose organizer holds an entitlement. Reading is unaffected.
The reasoning and the alternative are in ADR-0011.

**Group grants** count for the chat only inside their own group:
``entitlement_active_in(user, kind, group)`` is ``entitlement_active`` with the group grants cut
to ``group``. ``entitlement_active`` itself is unchanged (the billing views use it).

Every new function that reads or writes a table is SECURITY DEFINER with
``search_path = pg_catalog, public, pg_temp`` and no PUBLIC execution (``gating_no_truncate``
writes nothing and is an invoker trigger function with the same path, as the journal guard of
0010). The application role may run only ``billing_enforced`` and ``chat_unlock_event``; the rest
are helpers of other definer functions and the trigger functions (owner only; a trigger fires
without EXECUTE).

The event guest exception of ADR-0011 (DONG-113) will go into ``chat_gate_reason``: an account
invited to this one event without joining the group is not ``not_paid`` there. Nothing exists
for it yet, so there is no code.

The downgrade puts the bodies of ``0018_chat`` back, byte for byte, and drops the triggers, the
tables and the functions. Dropping ``billing_config`` turns enforcement off for the older code.
Unlock rows that outlived a change of organizer cannot be rebuilt: a new upgrade stores an unlock
only from the organizer of the moment, so downgrade, then upgrade, re-locks those conversations
until their organizer holds an entitlement (ADR-0011).

Revision ID: 0020_chat_gating
Revises: 0019_billing
"""

# ruff: noqa: S608 - every statement is built only from the constants of this file.

from alembic import op

revision = "0020_chat_gating"
down_revision = "0019_billing"
branch_labels = None
depends_on = None

APP = "opendong_app"
OWNER = "opendong_owner"

_DEFINER = "SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp"

# (signature, executable by the application), in the order of creation.
FUNCTIONS = (
    ("billing_enforced()", True),
    ("entitlement_active_in(uuid, text, uuid)", False),
    ("chat_unlock_valid(uuid)", False),
    ("chat_gate_reason(uuid, uuid)", False),
    ("chat_unlock_store(uuid, uuid)", False),
    ("chat_unlock_event(uuid)", True),
    ("chat_unlock_organizer_changed()", False),
    ("chat_unlock_member_left()", False),
    ("gating_no_truncate()", False),
)

TABLES = ("event_chat_unlocks", "billing_config")


def _run(statement: str) -> None:
    op.execute(statement)


def _create_tables() -> None:
    _run(
        "CREATE TABLE billing_config ("
        # The key is always true and the primary key: the table cannot hold a second row.
        "singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton), "
        "enforced boolean NOT NULL DEFAULT false, "
        "changed_at timestamptz NOT NULL DEFAULT now(), "
        "changed_by text NOT NULL DEFAULT 'migration')"
    )
    _run(
        "CREATE TABLE event_chat_unlocks ("
        "event_id uuid PRIMARY KEY REFERENCES events (id) ON DELETE CASCADE, "
        "unlocked_by uuid NOT NULL REFERENCES users (id), "
        # Both keys cascade: the deletion of an account deletes its purchases and grants (0019),
        # which ends the unlock. See the docstring.
        "purchase_id uuid REFERENCES billing_purchases (id) ON DELETE CASCADE, "
        "grant_id uuid REFERENCES entitlement_grants (id) ON DELETE CASCADE, "
        "unlocked_at timestamptz NOT NULL DEFAULT now(), "
        "CONSTRAINT event_chat_unlocks_source CHECK (num_nonnulls(purchase_id, grant_id) = 1))"
    )
    _run(
        "CREATE INDEX event_chat_unlocks_purchase ON event_chat_unlocks (purchase_id) "
        "WHERE purchase_id IS NOT NULL"
    )
    _run(
        "CREATE INDEX event_chat_unlocks_grant ON event_chat_unlocks (grant_id) "
        "WHERE grant_id IS NOT NULL"
    )
    for table in TABLES:
        _run(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        _run(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
    # Nothing is granted on a table (as in 0019): the application role has neither a privilege
    # nor a policy. The owner (the definer functions and the CLI) is the only way in.
    _run(
        f"CREATE POLICY event_chat_unlocks_owner ON event_chat_unlocks TO {OWNER} "
        "USING (true) WITH CHECK (true)"
    )
    # No DELETE policy: with forced row level security the row cannot be deleted, so "no row"
    # (which reads as off) cannot be made by accident.
    _run(
        f"CREATE POLICY billing_config_select ON billing_config FOR SELECT TO {OWNER} USING (true)"
    )
    _run(
        f"CREATE POLICY billing_config_insert ON billing_config FOR INSERT TO {OWNER} "
        "WITH CHECK (true)"
    )
    _run(
        f"CREATE POLICY billing_config_update ON billing_config FOR UPDATE TO {OWNER} "
        "USING (true) WITH CHECK (true)"
    )
    _run("INSERT INTO billing_config (singleton, enforced) VALUES (true, false)")


# Enforcement: one boolean. No row (impossible by the policies) would read as off.
_BILLING_ENFORCED = """
  SELECT COALESCE((SELECT c.enforced FROM public.billing_config c), false)"""

# ``entitlement_active`` of 0019 with one change: a group grant counts only when it is a grant of
# p_group. A user purchase and a grant of the user count everywhere. A deleted account never.
_ENTITLEMENT_ACTIVE_IN = """
  SELECT COALESCE(
    EXISTS (SELECT 1 FROM public.users u WHERE u.id = p_user AND u.deleted_at IS NULL)
    AND (
      EXISTS (SELECT 1 FROM public.billing_purchases b
        WHERE b.user_id = p_user AND b.kind = p_kind AND b.state = 'active'
          AND (b.valid_until IS NULL OR now() < b.valid_until))
      OR EXISTS (SELECT 1 FROM public.entitlement_grants g
        WHERE g.kind = p_kind AND g.revoked_at IS NULL
          AND (g.valid_until IS NULL OR now() < g.valid_until)
          AND (g.user_id = p_user
            OR (g.group_id = p_group AND EXISTS (SELECT 1 FROM public.group_people m
              WHERE m.group_id = g.group_id AND m.user_id = p_user AND m.kind = 'member'
                AND m.left_at IS NULL))))),
    false)"""

# The validity rule of a stored unlock, once: the account that unlocked it, or NULL when there is
# no row or its source is no longer good. A purchase that was released with its account is gone
# (the key cascades), so it needs no case. Only a chat purchase can unlock.
_UNLOCK_VALID = """
  SELECT u.unlocked_by FROM public.event_chat_unlocks u
  WHERE u.event_id = p_event AND (
    EXISTS (SELECT 1 FROM public.billing_purchases b
      WHERE b.id = u.purchase_id AND b.kind = 'chat' AND b.state = 'active'
        AND (b.valid_until IS NULL OR now() < b.valid_until))
    OR EXISTS (SELECT 1 FROM public.entitlement_grants g
      WHERE g.id = u.grant_id AND g.kind = 'chat' AND g.revoked_at IS NULL
        AND (g.valid_until IS NULL OR now() < g.valid_until)))"""

# THE rule. NULL: money does not stop p_user from posting (also with enforcement off). 'locked':
# the conversation is not unlocked (no valid stored unlock and the organizer holds no chat
# entitlement now; also an event that does not exist). 'not_paid': unlocked, but p_user holds no
# entitlement of their own and did not unlock it. The organizer who unlocked the conversation
# counts as holding one even if the source is a grant of a group they have left.
# Guest exception (DONG-113): an account invited to this one event without joining the group
# will be exempt from 'not_paid' here, and only here.
_GATE_REASON = """
  SELECT CASE
    WHEN NOT public.billing_enforced() THEN NULL
    WHEN NOT COALESCE(x.unlocked, false) THEN 'locked'
    WHEN NOT COALESCE(x.paid, false) THEN 'not_paid'
  END
  FROM (SELECT 1) one
  LEFT JOIN LATERAL (
    SELECT (public.chat_unlock_valid(e.id) IS NOT NULL
        OR public.entitlement_active_in(org.user_id, 'chat', e.group_id)) AS unlocked,
      (public.entitlement_active_in(p_user, 'chat', e.group_id)
        OR public.chat_unlock_valid(e.id) = p_user) AS paid
    FROM public.events e
    LEFT JOIN public.group_people org
      ON org.group_id = e.group_id AND org.id = e.organizer_person_id
    WHERE e.id = p_event
  ) x ON true"""

# THE one place that stores an unlock. ``p_user`` is the account whose entitlement unlocks the
# conversation: the organizer who posts (``chat_unlock_event``), or the *outgoing* organizer of an
# event whose organizer changes or leaves (the two triggers below). The source is their purchase,
# then their own grant, then a grant of the event's group that covers them (an active member). No
# row when they hold none; a valid row is kept; an invalid one (refunded purchase, revoked or
# expired grant) is replaced. Returns whether the conversation is unlocked afterwards. With
# enforcement off it does nothing and answers true. A lost race with an account deletion (the
# source was released at the same moment) answers false: there is nothing left to store, and the
# caller goes on. It takes no lock on the account row: a trigger runs inside the transaction of an
# organizer change, which may already hold the event, and the deletion holds the account row
# first and then the events, so such a lock could close a cycle.
_UNLOCK_STORE = """
#variable_conflict use_column
DECLARE
  v_group uuid;
  v_purchase uuid;
  v_grant uuid;
BEGIN
  IF NOT public.billing_enforced() THEN
    RETURN true;
  END IF;
  SELECT e.group_id INTO v_group FROM public.events e WHERE e.id = p_event;
  IF v_group IS NULL OR p_user IS NULL THEN
    RETURN false;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM public.users u WHERE u.id = p_user AND u.deleted_at IS NULL) THEN
    RETURN false;
  END IF;
  IF public.chat_unlock_valid(p_event) IS NOT NULL THEN
    RETURN true;
  END IF;
  SELECT b.id INTO v_purchase FROM public.billing_purchases b
    WHERE b.user_id = p_user AND b.kind = 'chat' AND b.state = 'active'
      AND (b.valid_until IS NULL OR now() < b.valid_until)
    ORDER BY b.created_at, b.id LIMIT 1;
  IF v_purchase IS NULL THEN
    SELECT g.id INTO v_grant FROM public.entitlement_grants g
      WHERE g.kind = 'chat' AND g.revoked_at IS NULL
        AND (g.valid_until IS NULL OR now() < g.valid_until)
        AND (g.user_id = p_user
          OR (g.group_id = v_group AND EXISTS (SELECT 1 FROM public.group_people m
            WHERE m.group_id = g.group_id AND m.user_id = p_user AND m.kind = 'member'
              AND m.left_at IS NULL)))
      ORDER BY (g.user_id IS NULL), g.created_at, g.id LIMIT 1;
  END IF;
  IF v_purchase IS NULL AND v_grant IS NULL THEN
    RETURN false;
  END IF;
  -- Only an invalid row can be here (checked above): replace it. A concurrent writer that wins
  -- the insert leaves a row that is just as good.
  BEGIN
    DELETE FROM public.event_chat_unlocks c WHERE c.event_id = p_event;
    INSERT INTO public.event_chat_unlocks (event_id, unlocked_by, purchase_id, grant_id)
      VALUES (p_event, p_user, v_purchase, v_grant)
      ON CONFLICT (event_id) DO NOTHING;
  EXCEPTION WHEN foreign_key_violation THEN
    -- The purchase or the grant went with the deletion of its account while this ran.
    RETURN false;
  END;
  RETURN public.chat_unlock_valid(p_event) IS NOT NULL;
END"""

# Stores the unlock from the send path. The caller must be able to read the conversation (so a
# member of another group cannot provoke a row); the unlocking account is the event's organizer.
# Called before chat_open.
_UNLOCK_EVENT = """
#variable_conflict use_column
DECLARE
  v_group uuid := public.app_current_group_id();
  v_org uuid;
BEGIN
  IF NOT public.billing_enforced() THEN
    RETURN true;
  END IF;
  IF public.app_current_user_id() IS NULL OR v_group IS NULL THEN
    RETURN false;
  END IF;
  IF NOT COALESCE((SELECT a.can_read FROM public.chat_access('event', p_event) a), false) THEN
    RETURN false;
  END IF;
  SELECT org.user_id INTO v_org FROM public.events e
    JOIN public.group_people org ON org.group_id = e.group_id AND org.id = e.organizer_person_id
    WHERE e.id = p_event AND e.group_id = v_group;
  IF v_org IS NULL THEN
    RETURN false;
  END IF;
  -- The organizer's account row FOR SHARE until the end of the transaction: the deletion of the
  -- account (an UPDATE of users) either finished before (no live row, no unlock) or waits, and
  -- then its trigger releases the purchase, which deletes the unlock with it. Only here, where the
  -- transaction holds nothing else: the triggers below must not take this lock.
  PERFORM 1 FROM public.users u WHERE u.id = v_org AND u.deleted_at IS NULL FOR SHARE;
  IF NOT FOUND THEN
    RETURN false;
  END IF;
  RETURN public.chat_unlock_store(p_event, v_org);
END"""

# BEFORE UPDATE OF organizer_person_id ON events: the entitlement of the outgoing organizer is
# stored as the unlock before the role moves, so the move cannot lose it. Nothing is raised here:
# the change goes on whatever the answer is.
_ORGANIZER_CHANGED = """
BEGIN
  IF NOT public.billing_enforced() THEN
    RETURN NEW;
  END IF;
  PERFORM public.chat_unlock_store(OLD.id, o.user_id)
    FROM public.group_people o
    WHERE o.group_id = OLD.group_id AND o.id = OLD.organizer_person_id;
  RETURN NEW;
END"""

# BEFORE UPDATE OF left_at, kind ON group_people, for a member who stops being an active member
# (left, was removed, or became a dependent): the unlock of every event they organize, stored
# while their group grant still covers them. Cancelled events are skipped; every other status
# counts, because a finalized or settled event keeps its organizer (ADR-0005 replaces the
# organizer of an open event only) and its conversation stays open for posts. The events come in
# id order, so two of these cannot wait for each other on the unlock rows.
_MEMBER_LEFT = """
DECLARE
  v_event uuid;
BEGIN
  IF NOT public.billing_enforced() THEN
    RETURN NEW;
  END IF;
  FOR v_event IN
    SELECT e.id FROM public.events e
    WHERE e.group_id = OLD.group_id AND e.organizer_person_id = OLD.id
      AND e.status <> 'cancelled'
    ORDER BY e.id
  LOOP
    PERFORM public.chat_unlock_store(v_event, OLD.user_id);
  END LOOP;
  RETURN NEW;
END"""

# The switch and the unlocks cannot be emptied: a TRUNCATE needs no DELETE policy and fires no row
# trigger, and a missing row would read as off.
_NO_TRUNCATE = """
BEGIN
  RAISE EXCEPTION 'billing_config and event_chat_unlocks cannot be truncated'
    USING ERRCODE = 'insufficient_privilege';
END"""

# chat_access as 0018 wrote it, with the money rule in can_post and read_only_reason. Draft and
# cancelled keep their reasons first; locked and not_paid only for an event that is open for posts.
_CHAT_ACCESS_NEW = """
  SELECT COALESCE(x.visible, false),
    COALESCE(x.visible AND x.status IN ('scheduled', 'finalized', 'settled')
      AND x.gate IS NULL, false),
    COALESCE(x.visible AND x.moderator, false),
    CASE WHEN COALESCE(x.visible, false) THEN
      CASE WHEN x.status = 'draft' THEN 'draft'
        WHEN x.status = 'cancelled' THEN 'cancelled'
        WHEN x.status IN ('scheduled', 'finalized', 'settled') THEN x.gate
      END
    END
  FROM (SELECT 1) one
  LEFT JOIN LATERAL (
    SELECT e.status,
      (e.organizer_person_id = me.id OR me.role = 'admin') AS moderator,
      public.event_visible_to(e.id, me.user_id) AS visible,
      public.chat_gate_reason(e.id, me.user_id) AS gate
    FROM public.events e
    JOIN public.group_people me ON me.group_id = e.group_id
      AND me.user_id = public.app_current_user_id() AND me.kind = 'member'
      AND me.left_at IS NULL
    WHERE p_kind = 'event' AND e.id = p_subject AND e.group_id = public.app_current_group_id()
  ) x ON true
"""

_CHAT_AUDIENCE_NEW = """
  SELECT me.user_id, (e.status IN ('scheduled', 'finalized', 'settled')
    AND public.chat_gate_reason(e.id, me.user_id) IS DISTINCT FROM 'locked')
  FROM public.events e
  JOIN public.group_people me ON me.group_id = e.group_id AND me.kind = 'member'
    AND me.left_at IS NULL
  JOIN public.users u ON u.id = me.user_id AND u.deleted_at IS NULL
  WHERE p_kind = 'event' AND e.id = p_subject AND e.group_id = public.app_current_group_id()
    AND public.event_visible_to(e.id, me.user_id)
"""

# The bodies of 0018_chat, character for character (the downgrade puts them back).
_CHAT_ACCESS_0018 = """
  SELECT COALESCE(x.visible, false),
    COALESCE(x.visible AND x.status IN ('scheduled', 'finalized', 'settled'), false),
    COALESCE(x.visible AND x.moderator, false),
    CASE WHEN COALESCE(x.visible, false) THEN
      CASE x.status WHEN 'draft' THEN 'draft' WHEN 'cancelled' THEN 'cancelled' END
    END
  FROM (SELECT 1) one
  LEFT JOIN LATERAL (
    SELECT e.status,
      (e.organizer_person_id = me.id OR me.role = 'admin') AS moderator,
      public.event_visible_to(e.id, me.user_id) AS visible
    FROM public.events e
    JOIN public.group_people me ON me.group_id = e.group_id
      AND me.user_id = public.app_current_user_id() AND me.kind = 'member'
      AND me.left_at IS NULL
    WHERE p_kind = 'event' AND e.id = p_subject AND e.group_id = public.app_current_group_id()
  ) x ON true
"""

_CHAT_AUDIENCE_0018 = """
  SELECT me.user_id, (e.status IN ('scheduled', 'finalized', 'settled'))
  FROM public.events e
  JOIN public.group_people me ON me.group_id = e.group_id AND me.kind = 'member'
    AND me.left_at IS NULL
  JOIN public.users u ON u.id = me.user_id AND u.deleted_at IS NULL
  WHERE p_kind = 'event' AND e.id = p_subject AND e.group_id = public.app_current_group_id()
    AND public.event_visible_to(e.id, me.user_id)
"""

_ACCESS_RETURNS = (
    "TABLE (can_read boolean, can_post boolean, can_moderate boolean, read_only_reason text)"
)
_AUDIENCE_RETURNS = "TABLE (user_id uuid, can_post boolean)"


def _replace_access(body: str) -> None:
    """CREATE OR REPLACE keeps the owner and the grants of the function."""
    _run(
        "CREATE OR REPLACE FUNCTION public.chat_access(p_kind text, p_subject uuid) "
        f"RETURNS {_ACCESS_RETURNS} LANGUAGE sql STABLE {_DEFINER} AS $${body}$$"
    )


def _replace_audience(body: str) -> None:
    _run(
        "CREATE OR REPLACE FUNCTION public.chat_audience(p_kind text, p_subject uuid) "
        f"RETURNS {_AUDIENCE_RETURNS} LANGUAGE sql STABLE {_DEFINER} AS $${body}$$"
    )


def _create_functions() -> None:
    _run(
        "CREATE FUNCTION public.billing_enforced() RETURNS boolean "
        f"LANGUAGE sql STABLE {_DEFINER} AS $fn${_BILLING_ENFORCED}$fn$"
    )
    _run(
        "CREATE FUNCTION public.entitlement_active_in(p_user uuid, p_kind text, p_group uuid) "
        f"RETURNS boolean LANGUAGE sql STABLE {_DEFINER} AS $fn${_ENTITLEMENT_ACTIVE_IN}$fn$"
    )
    _run(
        "CREATE FUNCTION public.chat_unlock_valid(p_event uuid) RETURNS uuid "
        f"LANGUAGE sql STABLE {_DEFINER} AS $fn${_UNLOCK_VALID}$fn$"
    )
    _run(
        "CREATE FUNCTION public.chat_gate_reason(p_event uuid, p_user uuid) RETURNS text "
        f"LANGUAGE sql STABLE {_DEFINER} AS $fn${_GATE_REASON}$fn$"
    )
    _run(
        "CREATE FUNCTION public.chat_unlock_store(p_event uuid, p_user uuid) RETURNS boolean "
        f"LANGUAGE plpgsql VOLATILE {_DEFINER} AS $fn${_UNLOCK_STORE}$fn$"
    )
    _run(
        "CREATE FUNCTION public.chat_unlock_event(p_event uuid) RETURNS boolean "
        f"LANGUAGE plpgsql VOLATILE {_DEFINER} AS $fn${_UNLOCK_EVENT}$fn$"
    )
    for name, body in (
        ("chat_unlock_organizer_changed", _ORGANIZER_CHANGED),
        ("chat_unlock_member_left", _MEMBER_LEFT),
    ):
        _run(
            f"CREATE FUNCTION public.{name}() RETURNS trigger "
            f"LANGUAGE plpgsql VOLATILE {_DEFINER} AS $fn${body}$fn$"
        )
    # Writes nothing: invoker, with the path of the journal guard of 0010.
    _run(
        "CREATE FUNCTION public.gating_no_truncate() RETURNS trigger LANGUAGE plpgsql "
        f"SET search_path = pg_catalog, public, pg_temp AS $fn${_NO_TRUNCATE}$fn$"
    )


def _create_triggers() -> None:
    _run(
        "CREATE TRIGGER events_chat_unlock_keep BEFORE UPDATE OF organizer_person_id "
        "ON public.events FOR EACH ROW "
        "WHEN (OLD.organizer_person_id IS DISTINCT FROM NEW.organizer_person_id) "
        "EXECUTE FUNCTION public.chat_unlock_organizer_changed()"
    )
    _run(
        "CREATE TRIGGER group_people_chat_unlock_keep BEFORE UPDATE OF left_at, kind "
        "ON public.group_people FOR EACH ROW "
        "WHEN (OLD.kind = 'member' AND OLD.left_at IS NULL "
        "AND (NEW.left_at IS NOT NULL OR NEW.kind <> 'member')) "
        "EXECUTE FUNCTION public.chat_unlock_member_left()"
    )
    for table in TABLES:
        _run(
            f"CREATE TRIGGER {table}_no_truncate BEFORE TRUNCATE ON public.{table} "
            "FOR EACH STATEMENT EXECUTE FUNCTION public.gating_no_truncate()"
        )


def upgrade() -> None:
    _create_tables()
    _create_functions()
    _create_triggers()
    for signature, for_app in FUNCTIONS:
        _run(f"REVOKE ALL ON FUNCTION public.{signature} FROM PUBLIC")
        if for_app:
            _run(f"GRANT EXECUTE ON FUNCTION public.{signature} TO {APP}")
        else:
            _run(f"REVOKE ALL ON FUNCTION public.{signature} FROM {APP}")
        _run(f"GRANT EXECUTE ON FUNCTION public.{signature} TO {OWNER}")
    _replace_access(_CHAT_ACCESS_NEW)
    _replace_audience(_CHAT_AUDIENCE_NEW)


def downgrade() -> None:
    # The old bodies first: nothing may call a function that is about to go.
    _replace_access(_CHAT_ACCESS_0018)
    _replace_audience(_CHAT_AUDIENCE_0018)
    # The triggers first: a function cannot go while a trigger uses it.
    _run("DROP TRIGGER events_chat_unlock_keep ON public.events")
    _run("DROP TRIGGER group_people_chat_unlock_keep ON public.group_people")
    # With the tables go their keys, policies, indexes and truncate triggers. The unlocks are
    # derived data, but not all of it can be rebuilt: a row that outlived a change of organizer
    # or the organizer leaving (the triggers stored it) belongs to an account that is not the
    # organizer any more, and a new upgrade stores an unlock only from the organizer of the
    # moment. Downgrade, then upgrade again, re-locks those conversations until their organizer
    # holds an entitlement. Between the two the code has no gate at all (0018 as it was).
    _run("DROP TABLE " + ", ".join(f"public.{table}" for table in TABLES))
    for signature, _ in reversed(FUNCTIONS):
        _run(f"DROP FUNCTION public.{signature}")
