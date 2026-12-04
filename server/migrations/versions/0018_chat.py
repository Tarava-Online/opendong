"""Chat as a module, with the event adapter's database half (ADR-0010).

Design: docs/adr/0010-chat-module.md. Run as ``opendong_owner``. The number is provisional: the
commander renumbers this revision at merge time if another migration lands first.

The migration is the host file of the two-part split in the ADR:

- the **module SQL** (``app/chat/sql``) holds the chat tables with their keys among each other,
  indexes and row level security, and every function the application executes. It knows
  nothing of events;
- the **host SQL** here adds the ``kind`` check, the generated ``event_id`` column, every
  foreign key to ``users``, ``groups`` and ``events``, the host functions of the adapter
  (``chat_access``, ``chat_user_can_read``, ``chat_audience``, ``chat_user_name``,
  ``event_visible_to``), the ``app_can_see_event`` wrapper, and the account deletion trigger on
  ``users``.

``app_can_see_event()`` keeps its name, parameter name, grants and policies and becomes a wrapper
around ``event_visible_to()``, whose body is the 0006 body with the user as a parameter. It is
behaviour preserving. Both pin ``pg_temp`` last.

The downgrade refuses while a chat message exists (the messages would be lost). It restores the
0006 body of ``app_can_see_event`` with the ``pg_temp`` path that 0007 gave it.

Revision ID: 0018_chat
Revises: 0017_event_cover
"""

# ruff: noqa: S608 - every statement is built only from the constants of this file.

from alembic import op

from app.chat import loader

revision = "0018_chat"
down_revision = "0017_event_cover"
branch_labels = None
depends_on = None

OWNER = "opendong_owner"
APP = "opendong_app"

_DEFINER = "SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp"

CHAT_TABLES = (
    "chat_former_senders",
    "chat_reads",
    "chat_hidden",
    "chat_reactions",
    "chat_mentions",
    "chat_messages",
    "chat_conversations",
)

# Module functions (the application executes some, the others are helpers) and host functions.
MODULE_FUNCTIONS = (
    "chat_ts(timestamptz)",
    "chat_sender_json(uuid, uuid)",
    "chat_reply_json(uuid, uuid, uuid)",
    "chat_message_json(uuid, uuid)",
    "chat_pin_json(uuid, uuid)",
    "chat_mentions_equal(uuid, jsonb)",
    "chat_open(text, uuid, text, uuid[])",
    "chat_state(text, uuid)",
    "chat_history(text, uuid, bigint, integer)",
    "chat_changes(text, uuid, bigint, integer)",
    "chat_message(text, uuid, uuid)",
    "chat_members(text, uuid)",
    "chat_summaries()",
    "chat_publish_view(text, uuid, text, uuid)",
    "chat_export()",
    "chat_send(text, uuid, uuid, text, uuid, jsonb)",
    "chat_edit(text, uuid, uuid, text, jsonb)",
    "chat_delete(text, uuid, uuid)",
    "chat_hide(text, uuid, uuid)",
    "chat_react(text, uuid, uuid, text, boolean)",
    "chat_pin(text, uuid, uuid)",
    "chat_mark_read(text, uuid, bigint)",
)
# (signature, executable by the application)
HOST_FUNCTIONS = (
    ("chat_access(text, uuid)", True),
    ("chat_user_can_read(text, uuid, uuid)", False),
    ("chat_audience(text, uuid)", False),
    ("chat_user_name(uuid)", False),
    ("event_visible_to(uuid, uuid)", False),
    ("chat_user_deleted()", False),
)

# The rules 2 and 3 of ADR-0005 for one attendance, as 0006 has them.
_ANY_BEARER = (
    "(a.person_id = me.id "
    "OR COALESCE(a.bearer_person_id_snapshot, a.bearer_override_person_id, "
    "p.bearer_person_id) = me.id)"
)

_VISIBLE_TO = f"""
  SELECT EXISTS (SELECT 1 FROM public.events e
    JOIN public.group_people me ON me.group_id = e.group_id
      AND me.user_id = p_user AND me.kind = 'member' AND me.left_at IS NULL
    WHERE e.id = p_event AND e.group_id = public.app_current_group_id()
      AND (e.organizer_person_id = me.id OR (e.published_at IS NOT NULL AND EXISTS (
        SELECT 1 FROM public.event_attendees a
        JOIN public.group_people p ON p.group_id = a.group_id AND p.id = a.person_id
        WHERE a.event_id = e.id AND {_ANY_BEARER}))))
"""


def _run(statement: str) -> None:
    # One statement per call: the asyncpg adapter prepares each, and a prepared statement
    # cannot hold several commands. exec_driver_sql leaves the text alone (no bind parsing).
    op.get_bind().exec_driver_sql(statement)


def _module(name: str) -> None:
    for statement in loader.statements(name, owner=OWNER, app=APP):
        _run(statement)


def _host_tables() -> None:
    _run(
        "ALTER TABLE public.chat_conversations ADD CONSTRAINT chat_conversations_kind "
        "CHECK (kind IN ('event'))"
    )
    _run(
        "ALTER TABLE public.chat_conversations ADD COLUMN event_id uuid "
        "GENERATED ALWAYS AS (CASE WHEN kind = 'event' THEN subject_id END) STORED"
    )
    # A NULL event_id (another kind later) is not checked; a deleted draft takes its chat along.
    _run(
        "ALTER TABLE public.chat_conversations ADD CONSTRAINT chat_conversations_event "
        "FOREIGN KEY (group_id, event_id) REFERENCES public.events (group_id, id) "
        "ON DELETE CASCADE"
    )
    _run(
        "CREATE INDEX chat_conversations_event_idx "
        "ON public.chat_conversations (group_id, event_id)"
    )
    _run(
        "ALTER TABLE public.chat_conversations ADD CONSTRAINT chat_conversations_group "
        "FOREIGN KEY (group_id) REFERENCES public.groups (id)"
    )
    for table, column in (
        ("chat_conversations", "pinned_by_user_id"),
        ("chat_messages", "sender_user_id"),
        ("chat_mentions", "user_id"),
        ("chat_reactions", "user_id"),
        ("chat_hidden", "user_id"),
        ("chat_reads", "user_id"),
        ("chat_former_senders", "user_id"),
    ):
        _run(
            f"ALTER TABLE public.{table} ADD CONSTRAINT {table}_{column}_fkey "
            f"FOREIGN KEY ({column}) REFERENCES public.users (id)"
        )


def _replace_visibility(body: str, settings: str) -> None:
    """``app_can_see_event`` keeps its owner and grants (CREATE OR REPLACE)."""
    _run(
        "CREATE OR REPLACE FUNCTION public.app_can_see_event(p_event_id uuid) RETURNS boolean "
        f"LANGUAGE sql STABLE SECURITY DEFINER {settings} AS $$ {body} $$"
    )


def _host_functions() -> None:
    _run(
        "CREATE FUNCTION public.event_visible_to(p_event uuid, p_user uuid) RETURNS boolean "
        f"LANGUAGE sql STABLE {_DEFINER} AS $${_VISIBLE_TO}$$"
    )
    _replace_visibility(
        "SELECT public.event_visible_to(p_event_id, public.app_current_user_id())",
        "SET search_path = pg_catalog, public, pg_temp",
    )
    # One row always. An unknown kind, an unknown subject and a caller who cannot see the event
    # answer all false. A draft or a cancelled event is read-only; organizer and group admin
    # moderate. Attending is not needed for anything.
    _run(
        "CREATE FUNCTION public.chat_access(p_kind text, p_subject uuid) "
        "RETURNS TABLE (can_read boolean, can_post boolean, can_moderate boolean, "
        "read_only_reason text) "
        f"LANGUAGE sql STABLE {_DEFINER} AS $$"
        """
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
$$"""
    )
    _run(
        "CREATE FUNCTION public.chat_user_can_read(p_kind text, p_subject uuid, p_user uuid) "
        f"RETURNS boolean LANGUAGE sql STABLE {_DEFINER} AS $$"
        """
  SELECT COALESCE(p_kind = 'event' AND public.event_visible_to(p_subject, p_user)
    AND EXISTS (SELECT 1 FROM public.users u WHERE u.id = p_user AND u.deleted_at IS NULL), false)
$$"""
    )
    _run(
        "CREATE FUNCTION public.chat_audience(p_kind text, p_subject uuid) "
        "RETURNS TABLE (user_id uuid, can_post boolean) "
        f"LANGUAGE sql STABLE {_DEFINER} AS $$"
        """
  SELECT me.user_id, (e.status IN ('scheduled', 'finalized', 'settled'))
  FROM public.events e
  JOIN public.group_people me ON me.group_id = e.group_id AND me.kind = 'member'
    AND me.left_at IS NULL
  JOIN public.users u ON u.id = me.user_id AND u.deleted_at IS NULL
  WHERE p_kind = 'event' AND e.id = p_subject AND e.group_id = public.app_current_group_id()
    AND public.event_visible_to(e.id, me.user_id)
$$"""
    )
    _run(
        "CREATE FUNCTION public.chat_user_name(p_user uuid) "
        "RETURNS TABLE (name text, deleted boolean) "
        f"LANGUAGE sql STABLE {_DEFINER} AS $$"
        "  SELECT u.display_name, (u.deleted_at IS NOT NULL) FROM public.users u "
        "WHERE u.id = p_user $$"
    )


# After the account's deletion statement. OLD is the row before it, so OLD.display_name is still
# the name: ProfileService.delete_account erases the personal columns and sets deleted_at in one
# UPDATE. A sender without a name here means an earlier statement cleared it: refuse, the
# deletion rolls back.
_USER_DELETED = """
DECLARE
  v_conv record;
  v_rev bigint;
  v_sent boolean;
BEGIN
  FOR v_conv IN
    SELECT c.id FROM public.chat_conversations c
    WHERE c.id IN (
      SELECT m.conversation_id FROM public.chat_messages m WHERE m.sender_user_id = OLD.id
      UNION
      SELECT m.conversation_id FROM public.chat_reactions x
        JOIN public.chat_messages m ON m.id = x.message_id WHERE x.user_id = OLD.id
      UNION
      SELECT m.conversation_id FROM public.chat_mentions x
        JOIN public.chat_messages m ON m.id = x.message_id WHERE x.user_id = OLD.id
      UNION
      SELECT p.id FROM public.chat_conversations p WHERE p.pinned_by_user_id = OLD.id)
    ORDER BY c.id
    FOR NO KEY UPDATE
  LOOP
    SELECT EXISTS (SELECT 1 FROM public.chat_messages m
      WHERE m.conversation_id = v_conv.id AND m.sender_user_id = OLD.id) INTO v_sent;
    IF v_sent AND OLD.display_name IS NULL THEN
      RAISE EXCEPTION 'chat: the name of a deleted sender was lost'
        USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    UPDATE public.chat_conversations c SET rev = c.rev + 1
      WHERE c.id = v_conv.id RETURNING c.rev INTO v_rev;
    INSERT INTO public.chat_former_senders (conversation_id, user_id, name, rev)
      VALUES (v_conv.id, OLD.id, CASE WHEN v_sent THEN OLD.display_name END, v_rev);
    UPDATE public.chat_conversations c SET pinned_by_user_id = NULL
      WHERE c.id = v_conv.id AND c.pinned_by_user_id = OLD.id;
  END LOOP;
  DELETE FROM public.chat_reads r WHERE r.user_id = OLD.id;
  DELETE FROM public.chat_hidden h WHERE h.user_id = OLD.id;
  RETURN NULL;
END"""


def _deletion_trigger() -> None:
    _run(
        "CREATE FUNCTION public.chat_user_deleted() RETURNS trigger "
        f"LANGUAGE plpgsql {_DEFINER} AS $${_USER_DELETED}$$"
    )
    _run(
        "CREATE TRIGGER users_chat_deleted AFTER UPDATE OF deleted_at ON public.users "
        "FOR EACH ROW WHEN (OLD.deleted_at IS NULL AND NEW.deleted_at IS NOT NULL) "
        "EXECUTE FUNCTION public.chat_user_deleted()"
    )


def upgrade() -> None:
    _module(loader.TABLES)
    _host_tables()
    _host_functions()
    _module(loader.HELPERS)
    _module(loader.READS)
    _module(loader.WRITES)
    _deletion_trigger()
    _module(loader.GRANTS)
    # A trigger fires without EXECUTE.
    for signature, for_app in HOST_FUNCTIONS:
        _run(f"REVOKE ALL ON FUNCTION public.{signature} FROM PUBLIC")
        if for_app:
            _run(f"GRANT EXECUTE ON FUNCTION public.{signature} TO {APP}")


_REFUSE_WITH_MESSAGES = """
DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM public.chat_messages) THEN
    RAISE EXCEPTION 'cannot downgrade 0018_chat: chat_messages is not empty. '
      'The messages would be lost. Nothing was changed.';
  END IF;
END $$"""

# The body of app_can_see_event as 0006 wrote it, character for character.
_BODY_0006 = (
    "SELECT EXISTS (SELECT 1 FROM public.events e "
    "JOIN public.group_people me ON me.group_id = e.group_id "
    "AND me.user_id = public.app_current_user_id() "
    "AND me.kind = 'member' AND me.left_at IS NULL "
    "WHERE e.id = p_event_id AND e.group_id = public.app_current_group_id() "
    "AND public.app_is_group_member() "
    "AND (e.organizer_person_id = me.id OR (e.published_at IS NOT NULL AND EXISTS ("
    "SELECT 1 FROM public.event_attendees a "
    "JOIN public.group_people p ON p.group_id = a.group_id AND p.id = a.person_id "
    f"WHERE a.event_id = e.id AND {_ANY_BEARER}))))"
)


def downgrade() -> None:
    # No message may appear between the check and the end of the transaction.
    _run("LOCK TABLE public.chat_messages IN ACCESS EXCLUSIVE MODE")
    _run(_REFUSE_WITH_MESSAGES)
    _run("DROP TRIGGER users_chat_deleted ON public.users")
    # With the tables go their keys, policies and indexes (the two key each other: one command).
    _run("DROP TABLE " + ", ".join(f"public.{table}" for table in CHAT_TABLES))
    for signature in MODULE_FUNCTIONS:
        _run(f"DROP FUNCTION public.{signature}")
    # The previous body first: the wrapper is replaced before event_visible_to goes.
    # The path is the one 0007 gave the function.
    _replace_visibility(_BODY_0006, "SET search_path = pg_catalog, public, pg_temp")
    for signature, _ in HOST_FUNCTIONS:
        _run(f"DROP FUNCTION public.{signature}")
