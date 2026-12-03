"""Push notifications over UnifiedPush: subscriptions, the notice outbox and their functions.

Design: docs/adr/0008-push-notifications.md. Run as ``opendong_owner``.

- ``push_subscriptions`` (one row per session) and ``push_outbox`` (one row per subscription
  and notice) have forced RLS, one policy for the owner and **no policy and no grant for the
  application role**. It reaches them only through the SECURITY DEFINER functions below.
- The enqueue functions take only the object's id, derive recipients and kind from stored rows
  and act only on a row that changed in the current transaction.
- ``push_claim``, ``push_done`` and ``push_gone`` are for the background sender, which sets no
  user. Endpoints and keys leave the database through ``push_claim`` alone.
- A trigger on ``sessions`` removes the subscription of a revoked session.
- The foreign keys cascade, so removing a session never fails on a subscription or a notice.

``push_subscribe`` takes two transaction advisory locks, always the user first: one makes the
cap of subscriptions per user hold under concurrent calls, the one on the endpoint makes two
sessions that send the same endpoint queue up instead of failing on the unique constraint.

An enqueue runs inside the request of a change: it skips a locked subscription and waits at most
two seconds for any other lock.

The downgrade drops the two tables: every device then has to subscribe again.

Revision ID: 0016_push
Revises: 0015_transfer_receipts
"""

# ruff: noqa: S608 - every statement is built only from the constants of this file.

from alembic import op

revision = "0016_push"
down_revision = "0015_transfer_receipts"
branch_labels = None
depends_on = None

TABLES = ("push_subscriptions", "push_outbox")

# (signature, executable by the application)
NEW_FUNCTIONS = (
    ("push_subscribe(uuid, text, text, text)", True),
    ("push_unsubscribe(uuid)", True),
    ("push_status(uuid)", True),
    ("push_enqueue_event_finalized(uuid)", True),
    ("push_enqueue_transfer(uuid)", True),
    ("push_claim(integer, interval)", True),
    ("push_done(uuid)", True),
    ("push_gone(uuid, text)", True),
    ("push_session_revoked()", False),
)

_DEFINER = "SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp"

MAX_ATTEMPTS = 5
MAX_PER_USER = 10
# For the enqueue functions, which run inside the request of a change.
_LOCK_TIMEOUT = "SET lock_timeout = '2s'"


def _create_tables() -> None:
    op.execute(
        "CREATE TABLE push_subscriptions ("
        "session_id uuid PRIMARY KEY REFERENCES sessions (id) ON DELETE CASCADE, "
        "user_id uuid NOT NULL, "
        "endpoint text NOT NULL CONSTRAINT push_subscriptions_endpoint UNIQUE, "
        "p256dh text NOT NULL, "
        "auth text NOT NULL, "
        "created_at timestamptz NOT NULL DEFAULT now(), "
        "updated_at timestamptz NOT NULL DEFAULT now())"
    )
    op.execute("CREATE INDEX push_subscriptions_user ON push_subscriptions (user_id)")
    op.execute(
        "CREATE TABLE push_outbox ("
        "id uuid PRIMARY KEY DEFAULT gen_random_uuid(), "
        "session_id uuid NOT NULL "
        "REFERENCES push_subscriptions (session_id) ON DELETE CASCADE, "
        "kind text NOT NULL CHECK (kind IN ('event_finalized', 'transfer_pending', "
        "'transfer_confirmed', 'transfer_rejected')), "
        "group_id uuid NOT NULL, "
        "object_id uuid NOT NULL, "
        "created_at timestamptz NOT NULL DEFAULT now(), "
        "sent_at timestamptz, "
        "attempts integer NOT NULL DEFAULT 0, "
        "next_attempt_at timestamptz NOT NULL DEFAULT now(), "
        # Transfer ids are unique only inside a group.
        "CONSTRAINT push_outbox_notice UNIQUE (session_id, kind, group_id, object_id))"
    )
    op.execute(
        "CREATE INDEX push_outbox_due ON push_outbox (next_attempt_at) WHERE sent_at IS NULL"
    )
    for table in TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        # FORCE applies RLS to the owner too; the SECURITY DEFINER functions run as the owner.
        op.execute(
            f"CREATE POLICY {table}_owner ON {table} TO opendong_owner "
            "USING (true) WITH CHECK (true)"
        )


def _create_function(
    signature: str, returns: str, language: str, body: str, settings: str = ""
) -> None:
    op.execute(
        f"CREATE FUNCTION public.{signature} RETURNS {returns} "
        f"LANGUAGE {language} {_DEFINER} {settings} AS $$ {body} $$"
    )


# The caller's own session: an unset or empty app.user_id is NULL and matches nothing.
def _own_session(session: str) -> str:
    return f"""EXISTS (SELECT 1 FROM public.sessions s
      WHERE s.id = {session} AND s.user_id = public.app_current_user_id())"""


def _create_subscription_functions() -> None:
    # false: the session is not the caller's own live one; nothing is written. FOR SHARE: a
    # revocation waits for this transaction and its trigger then removes the new row.
    _create_function(
        "push_subscribe(p_session uuid, p_endpoint text, p_p256dh text, p_auth text)",
        "boolean",
        "plpgsql",
        f"""
DECLARE
  v_user uuid := public.app_current_user_id();
BEGIN
  PERFORM 1 FROM public.sessions s
    WHERE s.id = p_session AND s.user_id = v_user AND s.revoked_at IS NULL FOR SHARE;
  IF NOT FOUND THEN
    RETURN false;
  END IF;
  -- One order everywhere: the user, then the endpoint. Different seeds, different keys.
  PERFORM pg_catalog.pg_advisory_xact_lock(pg_catalog.hashtextextended(v_user::text, 1));
  PERFORM pg_catalog.pg_advisory_xact_lock(pg_catalog.hashtextextended(p_endpoint, 0));
  DELETE FROM public.push_subscriptions p
    WHERE p.endpoint = p_endpoint AND p.session_id <> p_session;
  -- In place: a delete and insert would take the queued rows' parent away under a sender.
  INSERT INTO public.push_subscriptions (session_id, user_id, endpoint, p256dh, auth)
    VALUES (p_session, v_user, p_endpoint, p_p256dh, p_auth)
    ON CONFLICT (session_id) DO UPDATE SET endpoint = EXCLUDED.endpoint,
      p256dh = EXCLUDED.p256dh, auth = EXCLUDED.auth, updated_at = now();
  -- The cap: this row and the newest of the others stay.
  DELETE FROM public.push_subscriptions p
    WHERE p.user_id = v_user AND p.session_id <> p_session AND p.session_id NOT IN (
      SELECT k.session_id FROM public.push_subscriptions k
        WHERE k.user_id = v_user AND k.session_id <> p_session
        ORDER BY k.updated_at DESC, k.session_id LIMIT {MAX_PER_USER - 1});
  -- Queued only: a sent row still holds back an identical notice.
  DELETE FROM public.push_outbox o WHERE o.session_id = p_session AND o.sent_at IS NULL;
  RETURN true;
END""",
    )
    _create_function(
        "push_unsubscribe(p_session uuid)",
        "void",
        "sql",
        f"DELETE FROM public.push_subscriptions p WHERE p.session_id = p_session "
        f"AND {_own_session('p.session_id')}",
    )
    _create_function(
        "push_status(p_session uuid)",
        "boolean",
        "sql",
        f"SELECT EXISTS (SELECT 1 FROM public.push_subscriptions p "
        f"WHERE p.session_id = p_session AND {_own_session('p.session_id')})",
    )


# The active members among v_people, except the caller, whose action caused the notice.
_RECIPIENTS = """  v_users := ARRAY(SELECT DISTINCT p.user_id FROM public.group_people p
      JOIN public.users u ON u.id = p.user_id
      WHERE p.group_id = v_group AND p.id = ANY(v_people) AND p.kind = 'member'
      AND p.left_at IS NULL AND u.deleted_at IS NULL
      AND p.user_id IS DISTINCT FROM public.app_current_user_id());"""


def _queue(kind: str, object_id: str) -> str:
    """Lock the target subscriptions, then insert for the locked rows only, so that a
    concurrent unsubscribe cannot raise a foreign-key error. A row somebody else has locked
    for removal or a new endpoint is skipped, not waited for. ``created_at`` restarts with a
    reused row: the 24 hours of the sender count from the new notice."""
    return f"""  WITH target AS (
    SELECT s.session_id FROM public.push_subscriptions s
      WHERE s.user_id = ANY(v_users) ORDER BY s.session_id FOR KEY SHARE SKIP LOCKED)
  INSERT INTO public.push_outbox AS o (session_id, kind, group_id, object_id)
    SELECT t.session_id, {kind}, v_group, {object_id} FROM target t ORDER BY t.session_id
    ON CONFLICT (session_id, kind, group_id, object_id) DO UPDATE
      SET sent_at = NULL, attempts = 0, created_at = now(), next_attempt_at = now()
      WHERE o.sent_at < now() - interval '10 minutes';"""


def _create_enqueue_functions() -> None:
    # finalized_at = now(): only the transaction that finalized the event queues anything.
    _create_function(
        "push_enqueue_event_finalized(p_event uuid)",
        "void",
        "plpgsql",
        f"""
DECLARE
  v_group uuid := public.app_current_group_id();
  v_people uuid[];
  v_users uuid[];
BEGIN
  IF NOT public.app_is_group_member() THEN
    RETURN;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM public.events e WHERE e.group_id = v_group AND e.id = p_event
      AND e.status = 'finalized' AND e.finalized_at = now()) THEN
    RETURN;
  END IF;
  -- As app_event_posted_lines() reads them; cover entries do not count.
  v_people := ARRAY(SELECT DISTINCT l.person_id
      FROM public.ledger_entries t JOIN public.ledger_lines l ON l.entry_id = t.id
      WHERE t.group_id = v_group AND t.event_id = p_event AND t.kind = 'event'
      AND NOT EXISTS (SELECT 1 FROM public.ledger_entries r WHERE r.reverses_entry_id = t.id)
      AND l.account = 'member');
{_RECIPIENTS}
{_queue("'event_finalized'", "p_event")}
END""",
        _LOCK_TIMEOUT,
    )
    _create_function(
        "push_enqueue_transfer(p_transfer uuid)",
        "void",
        "plpgsql",
        f"""
DECLARE
  v_group uuid := public.app_current_group_id();
  v_me uuid := public.app_current_person_id();
  v_transfer public.ledger_transfers%ROWTYPE;
  v_kind text;
  v_people uuid[];
  v_users uuid[];
BEGIN
  IF v_me IS NULL THEN
    RETURN;
  END IF;
  SELECT * INTO v_transfer FROM public.ledger_transfers t
    WHERE t.group_id = v_group AND t.id = p_transfer;
  IF NOT FOUND OR NOT (v_me IS NOT DISTINCT FROM v_transfer.from_person_id
      OR v_me IS NOT DISTINCT FROM v_transfer.to_person_id
      OR v_me IS NOT DISTINCT FROM v_transfer.custodian_person_id) THEN
    RETURN;
  END IF;
  IF v_transfer.status = 'pending' AND v_transfer.created_at = now() THEN
    v_kind := 'transfer_pending';
    -- The one who can confirm.
    IF v_transfer.kind = 'deposit' THEN
      v_people := ARRAY(SELECT g.custodian_person_id FROM public.groups g
          WHERE g.id = v_group AND g.custodian_person_id = v_transfer.custodian_person_id);
    ELSE
      v_people := ARRAY[v_transfer.to_person_id];
    END IF;
  ELSIF v_transfer.status IN ('confirmed', 'rejected') AND v_transfer.decided_at = now() THEN
    v_kind := 'transfer_' || v_transfer.status;
    -- The paying side, the receiving side and the creator.
    v_people := ARRAY[
      CASE WHEN v_transfer.kind IN ('payment', 'deposit') THEN v_transfer.from_person_id
        ELSE v_transfer.custodian_person_id END,
      CASE WHEN v_transfer.kind = 'deposit' THEN v_transfer.custodian_person_id
        ELSE v_transfer.to_person_id END,
      v_transfer.created_by_person_id];
  ELSE
    RETURN;
  END IF;
{_RECIPIENTS}
{_queue("v_kind", "p_transfer")}
END""",
        _LOCK_TIMEOUT,
    )


def _create_sender_functions() -> None:
    # Several statements, each with a snapshot of its own: clean up, then claim. The delay to
    # the next attempt grows 1, 5, 25 and 125 minutes; the first one is longer than a batch
    # takes to send.
    _create_function(
        "push_claim(p_limit integer, p_max_idle interval)",
        "TABLE (id uuid, session_id uuid, kind text, group_id uuid, object_id uuid, "
        "attempts integer, endpoint text, p256dh text, auth text)",
        "sql",
        f"""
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
      WHERE e.group_id = o.group_id AND e.id = o.object_id AND e.status = 'finalized')));
DELETE FROM public.push_outbox o WHERE o.sent_at < now() - interval '24 hours'
  OR (o.sent_at IS NULL AND o.created_at < now() - interval '24 hours');
UPDATE public.push_outbox o SET sent_at = now()
  WHERE o.sent_at IS NULL AND o.attempts >= {MAX_ATTEMPTS} AND o.next_attempt_at <= now();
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
    p.p256dh, p.auth""",
    )
    _create_function(
        "push_done(p_id uuid)",
        "void",
        "sql",
        "UPDATE public.push_outbox SET sent_at = now() WHERE id = p_id AND sent_at IS NULL",
    )
    # Only while the subscription still has the endpoint that was answered as gone: the device
    # may have sent a new one meanwhile.
    _create_function(
        "push_gone(p_session uuid, p_endpoint text)",
        "void",
        "sql",
        "DELETE FROM public.push_subscriptions "
        "WHERE session_id = p_session AND endpoint = p_endpoint",
    )


def _create_revoke_trigger() -> None:
    # Definer: the application, which revokes sessions, cannot delete a subscription.
    _create_function(
        "push_session_revoked()",
        "trigger",
        "plpgsql",
        """
BEGIN
  DELETE FROM public.push_subscriptions p WHERE p.session_id = NEW.id;
  RETURN NULL;
END""",
    )
    op.execute(
        "CREATE TRIGGER sessions_drop_push_subscription AFTER UPDATE OF revoked_at ON sessions "
        "FOR EACH ROW WHEN (OLD.revoked_at IS NULL AND NEW.revoked_at IS NOT NULL) "
        "EXECUTE FUNCTION push_session_revoked()"
    )


def upgrade() -> None:
    _create_tables()
    _create_subscription_functions()
    _create_enqueue_functions()
    _create_sender_functions()
    _create_revoke_trigger()
    # A trigger fires without EXECUTE.
    for signature, for_app in NEW_FUNCTIONS:
        op.execute(f"REVOKE ALL ON FUNCTION public.{signature} FROM PUBLIC")
        if for_app:
            op.execute(f"GRANT EXECUTE ON FUNCTION public.{signature} TO opendong_app")


def downgrade() -> None:
    op.execute("DROP TRIGGER sessions_drop_push_subscription ON sessions")
    # With the tables go their policies and indexes.
    op.execute("DROP TABLE push_outbox")
    op.execute("DROP TABLE push_subscriptions")
    for signature, _ in NEW_FUNCTIONS:
        op.execute(f"DROP FUNCTION public.{signature}")
