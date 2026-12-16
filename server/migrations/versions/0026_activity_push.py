"""Push notices for new chat messages and new shared files.

Design: docs/adr/0008-push-notifications.md. Run as ``opendong_owner``. It follows
``0024_gift_codes``: the number 0025 belongs to a branch that is not merged yet.

- ``push_outbox.kind`` also allows ``chat_message`` and ``event_files``; the object of both is
  the event.
- The two enqueue functions take only the id of the new row and act only on a row of the caller
  that was made in the current transaction. They tell ``chat_audience``, that is whoever sees
  the event, except the caller.
- Activity is merged, never dropped: a queued row is left alone and a sent one is queued again,
  not before its gap has passed.
- ``push_claim`` also drops the queued rows of the two kinds that have nothing left to say.
- ``event_visible_to`` reads the group of the request and the sender has none, so
  ``push_event_visible`` binds the group of the notice for that one call. Only ``push_claim``
  uses it; the application cannot execute it.

The downgrade drops the queued and sent rows of the two kinds and restores 0016.

Revision ID: 0026_activity_push
Revises: 0024_gift_codes
"""

# ruff: noqa: S608 - every statement is built only from the constants of this file.

from alembic import op

revision = "0026_activity_push"
down_revision = "0024_gift_codes"
branch_labels = None
depends_on = None

# (signature, executable by the application)
NEW_FUNCTIONS = (
    ("push_enqueue_chat_message(uuid)", True),
    ("push_enqueue_event_file(uuid)", True),
    ("push_event_visible(uuid, uuid, uuid)", False),
)

_DEFINER = "SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp"
# For the enqueue functions, which run inside the request of a change.
_LOCK_TIMEOUT = "SET lock_timeout = '2s'"

_KINDS_0016 = "'event_finalized', 'transfer_pending', 'transfer_confirmed', 'transfer_rejected'"
_KINDS_0026 = f"{_KINDS_0016}, 'chat_message', 'event_files'"


def _replace_kind_check(kinds: str) -> None:
    op.execute(
        "ALTER TABLE push_outbox DROP CONSTRAINT push_outbox_kind_check, "
        f"ADD CONSTRAINT push_outbox_kind_check CHECK (kind IN ({kinds}))"
    )


def _create_function(
    signature: str, returns: str, language: str, body: str, settings: str = ""
) -> None:
    op.execute(
        f"CREATE FUNCTION public.{signature} RETURNS {returns} "
        f"LANGUAGE {language} {_DEFINER} {settings} AS $$ {body} $$"
    )


def _queue(kind: str, delay: str, gap: str) -> str:
    """The insert of 0016 for the audience of ``v_event``, with another rule for a row that
    exists: a queued one stays as it is, a sent one is queued again for after the gap."""
    return f"""  v_users := ARRAY(SELECT DISTINCT a.user_id
      FROM public.chat_audience('event', v_event) a
      WHERE a.user_id IS DISTINCT FROM v_user);
  WITH target AS (
    SELECT s.session_id FROM public.push_subscriptions s
      WHERE s.user_id = ANY(v_users) ORDER BY s.session_id FOR KEY SHARE SKIP LOCKED)
  INSERT INTO public.push_outbox AS o (session_id, kind, group_id, object_id, next_attempt_at)
    SELECT t.session_id, '{kind}', v_group, v_event, now() + interval '{delay}'
      FROM target t ORDER BY t.session_id
    ON CONFLICT (session_id, kind, group_id, object_id) DO UPDATE
      SET sent_at = NULL, attempts = 0, created_at = now(),
        next_attempt_at = GREATEST(now() + interval '{delay}', o.sent_at + interval '{gap}')
      WHERE o.sent_at IS NOT NULL;"""


def _create_enqueue_functions() -> None:
    # created_at = now(): only the transaction that stored the message queues anything.
    _create_function(
        "push_enqueue_chat_message(p_message uuid)",
        "void",
        "plpgsql",
        f"""
DECLARE
  v_group uuid := public.app_current_group_id();
  v_user uuid := public.app_current_user_id();
  v_event uuid;
  v_users uuid[];
BEGIN
  IF v_group IS NULL OR v_user IS NULL THEN
    RETURN;
  END IF;
  SELECT c.subject_id INTO v_event
    FROM public.chat_messages m
    JOIN public.chat_conversations c ON c.group_id = m.group_id AND c.id = m.conversation_id
    WHERE m.id = p_message AND m.group_id = v_group AND m.sender_user_id = v_user
    AND m.created_at = now() AND m.deleted_at IS NULL AND c.kind = 'event';
  IF NOT FOUND THEN
    RETURN;
  END IF;
{_queue("chat_message", "5 seconds", "1 minute")}
END""",
        _LOCK_TIMEOUT,
    )
    _create_function(
        "push_enqueue_event_file(p_file uuid)",
        "void",
        "plpgsql",
        f"""
DECLARE
  v_group uuid := public.app_current_group_id();
  v_user uuid := public.app_current_user_id();
  v_me uuid := public.app_current_person_id();
  v_event uuid;
  v_users uuid[];
BEGIN
  IF v_group IS NULL OR v_user IS NULL OR v_me IS NULL THEN
    RETURN;
  END IF;
  SELECT f.event_id INTO v_event FROM public.event_files f
    WHERE f.id = p_file AND f.group_id = v_group AND f.uploaded_by_person_id = v_me
    AND f.created_at = now();
  IF NOT FOUND THEN
    RETURN;
  END IF;
{_queue("event_files", "30 seconds", "10 minutes")}
END""",
        _LOCK_TIMEOUT,
    )


def _create_visibility_helper() -> None:
    # The setting is put back: the rest of the transaction sees what it had.
    _create_function(
        "push_event_visible(p_group uuid, p_event uuid, p_user uuid)",
        "boolean",
        "plpgsql",
        """
DECLARE
  v_before text := pg_catalog.current_setting('app.group_id', true);
  v_visible boolean;
BEGIN
  PERFORM pg_catalog.set_config('app.group_id', p_group::text, true);
  v_visible := public.event_visible_to(p_event, p_user);
  PERFORM pg_catalog.set_config('app.group_id', COALESCE(v_before, ''), true);
  RETURN COALESCE(v_visible, false);
END""",
    )


# Further reasons to drop a queued notice. Unread is what chat_summaries() counts. A file counts
# from the second before the notice was queued; an older one is not what it announces.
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


def _replace_claim(more: str) -> None:
    """The body of 0016 with ``more`` among the reasons to drop a queued notice; without it,
    that body character for character. CREATE OR REPLACE keeps the owner and the grants."""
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
    _replace_kind_check(_KINDS_0026)
    _create_visibility_helper()
    _create_enqueue_functions()
    _replace_claim(_CLAIM_0026)
    for signature, for_app in NEW_FUNCTIONS:
        op.execute(f"REVOKE ALL ON FUNCTION public.{signature} FROM PUBLIC")
        if for_app:
            op.execute(f"GRANT EXECUTE ON FUNCTION public.{signature} TO opendong_app")


def downgrade() -> None:
    op.execute("DELETE FROM push_outbox WHERE kind IN ('chat_message', 'event_files')")
    _replace_kind_check(_KINDS_0016)
    _replace_claim("")
    for signature, _ in NEW_FUNCTIONS:
        op.execute(f"DROP FUNCTION public.{signature}")
