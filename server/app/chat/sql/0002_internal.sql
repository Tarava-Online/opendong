-- Chat module, internal helpers (ADR-0010). Statements are separated by lines that hold only
-- "--@". Nobody but the other functions of the module may execute these: the grants file
-- revokes them from PUBLIC and gives the application role nothing.
--
-- They build the wire shape of a message once, for one viewer. A NULL viewer hides nothing.
-- Every function pins its search path with pg_temp last.
--@
CREATE FUNCTION public.chat_ts(p_ts timestamptz) RETURNS text
LANGUAGE sql IMMUTABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
  SELECT to_char(p_ts AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.US"Z"')
$$
--@
-- The sender of a message, a reaction or a pin: a deleted account has no id and keeps the name
-- it had when it was deleted.
CREATE FUNCTION public.chat_sender_json(p_conversation uuid, p_user uuid) RETURNS jsonb
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
  SELECT CASE WHEN n.deleted
    THEN jsonb_build_object('user_id', NULL::uuid, 'name', COALESCE(f.name, ''), 'deleted', true)
    ELSE jsonb_build_object('user_id', p_user, 'name', COALESCE(n.name, ''), 'deleted', false)
  END
  FROM public.chat_user_name(p_user) n
  LEFT JOIN public.chat_former_senders f
    ON f.conversation_id = p_conversation AND f.user_id = p_user
$$
--@
-- The preview of a reply target, computed on every read and never stored.
CREATE FUNCTION public.chat_reply_json(p_viewer uuid, p_conversation uuid, p_target uuid)
RETURNS jsonb
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
  SELECT CASE
    WHEN h.user_id IS NOT NULL THEN jsonb_build_object(
      'message_id', t.id, 'seq', t.seq, 'state', 'hidden',
      'sender', NULL::jsonb, 'excerpt', NULL::text)
    WHEN t.deleted_at IS NOT NULL THEN jsonb_build_object(
      'message_id', t.id, 'seq', t.seq, 'state', 'deleted',
      'sender', public.chat_sender_json(p_conversation, t.sender_user_id),
      'excerpt', NULL::text)
    ELSE jsonb_build_object(
      'message_id', t.id, 'seq', t.seq, 'state', 'visible',
      'sender', public.chat_sender_json(p_conversation, t.sender_user_id),
      'excerpt', left(t.body, 120))
  END
  FROM public.chat_messages t
  LEFT JOIN public.chat_hidden h ON h.message_id = t.id AND h.user_id = p_viewer
  WHERE t.conversation_id = p_conversation AND t.id = p_target
$$
--@
-- One message as the wire shows it (schema ChatMessage). A tombstone has no body, mentions,
-- reactions or reply because the rows are gone.
CREATE FUNCTION public.chat_message_json(p_viewer uuid, p_message uuid) RETURNS jsonb
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
  SELECT jsonb_build_object(
    'id', m.id,
    'seq', m.seq,
    'rev', m.rev,
    'client_msg_id', m.client_msg_id,
    'sender', public.chat_sender_json(m.conversation_id, m.sender_user_id),
    'body', m.body,
    'mentions', COALESCE((
      SELECT jsonb_agg(jsonb_build_object(
          'user_id', CASE WHEN COALESCE(n.deleted, false) THEN NULL::uuid ELSE x.user_id END,
          'offset', x.start_cp,
          'length', x.length_cp) ORDER BY x.ord)
      FROM public.chat_mentions x
      LEFT JOIN LATERAL public.chat_user_name(x.user_id) n ON true
      WHERE x.message_id = m.id), '[]'::jsonb),
    'reply_to', CASE WHEN m.reply_to_id IS NULL THEN NULL::jsonb
      ELSE public.chat_reply_json(p_viewer, m.conversation_id, m.reply_to_id) END,
    'reactions', COALESCE((
      SELECT jsonb_agg(jsonb_build_object(
          'reaction', g.reaction, 'count', g.n, 'user_ids', g.ids) ORDER BY g.slot)
      FROM (
        SELECT x.reaction,
          count(*) AS n,
          COALESCE(jsonb_agg(x.user_id ORDER BY x.created_at, x.user_id)
            FILTER (WHERE NOT COALESCE(u.deleted, false)), '[]'::jsonb) AS ids,
          array_position(ARRAY['thumbs_up', 'thumbs_down', 'heart', 'joy', 'wow', 'sad',
            'angry', 'party', 'pray', 'clap', 'fire', 'check']::text[], x.reaction) AS slot
        FROM public.chat_reactions x
        LEFT JOIN LATERAL public.chat_user_name(x.user_id) u ON true
        WHERE x.message_id = m.id
        GROUP BY x.reaction) g), '[]'::jsonb),
    'attachment', NULL::jsonb,
    'created_at', public.chat_ts(m.created_at),
    'edited_at', public.chat_ts(m.edited_at),
    'deleted_at', public.chat_ts(m.deleted_at),
    'deleted_by', m.deleted_by)
  FROM public.chat_messages m
  WHERE m.id = p_message
$$
--@
-- The pin of a conversation for one viewer: NULL when nothing is pinned or the viewer hid it.
CREATE FUNCTION public.chat_pin_json(p_viewer uuid, p_conversation uuid) RETURNS jsonb
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
  SELECT jsonb_build_object(
    'message', public.chat_message_json(p_viewer, c.pinned_message_id),
    'pinned_at', public.chat_ts(c.pinned_at),
    'pinned_by_user_id', c.pinned_by_user_id)
  FROM public.chat_conversations c
  WHERE c.id = p_conversation AND c.pinned_message_id IS NOT NULL
    AND NOT EXISTS (SELECT 1 FROM public.chat_hidden h
      WHERE h.message_id = c.pinned_message_id AND h.user_id = p_viewer)
$$
--@
-- Whether the stored mentions of a message are exactly the given ones (a jsonb array of
-- {user_id, start_cp, length_cp}), in the same order.
CREATE FUNCTION public.chat_mentions_equal(p_message uuid, p_mentions jsonb) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
  SELECT NOT EXISTS (
    (SELECT x.ord::integer, x.user_id, x.start_cp, x.length_cp
       FROM public.chat_mentions x WHERE x.message_id = p_message
     EXCEPT
     SELECT (t.n - 1)::integer, (t.e ->> 'user_id')::uuid, (t.e ->> 'start_cp')::integer,
       (t.e ->> 'length_cp')::integer
       FROM jsonb_array_elements(p_mentions) WITH ORDINALITY AS t(e, n))
    UNION ALL
    (SELECT (t.n - 1)::integer, (t.e ->> 'user_id')::uuid, (t.e ->> 'start_cp')::integer,
       (t.e ->> 'length_cp')::integer
       FROM jsonb_array_elements(p_mentions) WITH ORDINALITY AS t(e, n)
     EXCEPT
     SELECT x.ord::integer, x.user_id, x.start_cp, x.length_cp
       FROM public.chat_mentions x WHERE x.message_id = p_message))
$$
--@
-- The start of every write, in the order of the ADR: access, the caller's row (and the rows of
-- the accounts the request mentions) FOR SHARE in id order, the conversation row FOR NO KEY
-- UPDATE, then the access again in a new statement. p_missing says what a missing
-- conversation means: 'create' makes it (a send), 'refuse' is not found, 'empty' returns a
-- NULL conversation (a read position before the first message).
CREATE FUNCTION public.chat_open(p_kind text, p_subject uuid, p_missing text, p_users uuid[])
RETURNS TABLE (o_conversation uuid, o_can_post boolean, o_can_moderate boolean, o_reason text)
LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
#variable_conflict use_column
DECLARE
  v_user uuid := public.app_current_user_id();
  v_group uuid := public.app_current_group_id();
  v_ids uuid[];
  v_deleted timestamptz;
  v_conv uuid;
  v_can_read boolean;
  v_can_post boolean;
  v_can_moderate boolean;
  v_reason text;
BEGIN
  IF pg_catalog.current_setting('transaction_isolation') <> 'read committed' THEN
    RAISE EXCEPTION 'chat writes need read committed' USING ERRCODE = 'invalid_transaction_state';
  END IF;
  IF v_user IS NULL OR v_group IS NULL THEN
    RAISE EXCEPTION 'opendong_chat_not_found'
      USING ERRCODE = 'check_violation', CONSTRAINT = 'opendong_chat_not_found';
  END IF;
  SELECT a.can_read INTO v_can_read FROM public.chat_access(p_kind, p_subject) a;
  IF NOT COALESCE(v_can_read, false) THEN
    RAISE EXCEPTION 'opendong_chat_not_found'
      USING ERRCODE = 'check_violation', CONSTRAINT = 'opendong_chat_not_found';
  END IF;
  -- Step 1: the caller and the mentioned accounts, in id order, so that an account deletion
  -- (which holds the user row) either commits first or waits for this transaction.
  v_ids := ARRAY(SELECT DISTINCT x FROM unnest(array_append(COALESCE(p_users, '{}'::uuid[]), v_user)) AS t(x));
  PERFORM u.id FROM public.users u WHERE u.id = ANY (v_ids) ORDER BY u.id FOR SHARE;
  -- A later statement: it sees the deletion that the lock waited for.
  SELECT u.deleted_at INTO v_deleted FROM public.users u WHERE u.id = v_user;
  IF NOT FOUND OR v_deleted IS NOT NULL THEN
    RAISE EXCEPTION 'opendong_chat_not_found'
      USING ERRCODE = 'check_violation', CONSTRAINT = 'opendong_chat_not_found';
  END IF;
  IF p_missing = 'create' THEN
    BEGIN
      INSERT INTO public.chat_conversations (group_id, kind, subject_id)
        VALUES (v_group, p_kind, p_subject)
        ON CONFLICT (group_id, kind, subject_id) DO NOTHING;
    EXCEPTION WHEN foreign_key_violation THEN
      -- The event row disappeared between the check and the insert.
      RAISE EXCEPTION 'opendong_chat_not_found'
        USING ERRCODE = 'check_violation', CONSTRAINT = 'opendong_chat_not_found';
    END;
  END IF;
  -- Step 2: before any other chat row is read for a decision or written.
  SELECT c.id INTO v_conv FROM public.chat_conversations c
    WHERE c.group_id = v_group AND c.kind = p_kind AND c.subject_id = p_subject
    FOR NO KEY UPDATE;
  IF v_conv IS NULL AND p_missing NOT IN ('empty') THEN
    RAISE EXCEPTION 'opendong_chat_not_found'
      USING ERRCODE = 'check_violation', CONSTRAINT = 'opendong_chat_not_found';
  END IF;
  -- Again, in a new statement, now that nothing can change the conversation under us.
  SELECT a.can_read, a.can_post, a.can_moderate, a.read_only_reason
    INTO v_can_read, v_can_post, v_can_moderate, v_reason
    FROM public.chat_access(p_kind, p_subject) a;
  IF NOT COALESCE(v_can_read, false) THEN
    RAISE EXCEPTION 'opendong_chat_not_found'
      USING ERRCODE = 'check_violation', CONSTRAINT = 'opendong_chat_not_found';
  END IF;
  RETURN QUERY SELECT v_conv, v_can_post, v_can_moderate, v_reason;
END $$
