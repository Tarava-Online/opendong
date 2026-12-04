-- Chat module, the write functions the application may execute (ADR-0010). Statements are
-- separated by lines that hold only "--@".
--
-- Each starts with chat_open (access, the caller's user row FOR SHARE, the conversation row FOR
-- NO KEY UPDATE, the access again) and returns the changes it made as (rev, type, message_id)
-- rows: none, one, or two (the delete of the pinned message). Every change takes the next rev
-- of the conversation, under that lock, in the same transaction. A refusal is a named check
-- violation (opendong_chat_*) that the host maps to an API error; the messages carry no
-- content.
--
-- Order of the checks, as in the ADR: access, (send: the replay), the posting right, the
-- message, ownership, the state of things.
--@
CREATE FUNCTION public.chat_send(p_kind text, p_subject uuid, p_client_msg_id uuid, p_body text,
  p_reply_to uuid, p_mentions jsonb)
RETURNS TABLE (message_id uuid, created boolean, rev bigint)
LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
#variable_conflict use_column
DECLARE
  v_user uuid := public.app_current_user_id();
  v_mentions jsonb := COALESCE(p_mentions, '[]'::jsonb);
  v_ids uuid[];
  v_open record;
  v_msg public.chat_messages%ROWTYPE;
  v_target public.chat_messages%ROWTYPE;
  v_bad_input boolean;
  v_bad_sender boolean;
  v_sender_gone boolean;
  v_seq bigint;
  v_rev bigint;
  v_id uuid;
BEGIN
  v_ids := ARRAY(SELECT DISTINCT (e ->> 'user_id')::uuid FROM jsonb_array_elements(v_mentions) AS t(e));
  SELECT * INTO v_open FROM public.chat_open(p_kind, p_subject, 'create', v_ids);

  -- The replay comes before the posting right: a retry after a cancel still learns the
  -- message was stored. An edited or deleted message cannot be compared (no old text is kept).
  SELECT m.* INTO v_msg FROM public.chat_messages m
    WHERE m.conversation_id = v_open.o_conversation AND m.sender_user_id = v_user
      AND m.client_msg_id = p_client_msg_id;
  IF FOUND THEN
    IF v_msg.deleted_at IS NULL AND v_msg.edited_at IS NULL AND NOT (
        v_msg.body IS NOT DISTINCT FROM p_body
        AND v_msg.reply_to_id IS NOT DISTINCT FROM p_reply_to
        AND public.chat_mentions_equal(v_msg.id, v_mentions)) THEN
      RAISE EXCEPTION 'opendong_chat_client_msg_id'
        USING ERRCODE = 'check_violation', CONSTRAINT = 'opendong_chat_client_msg_id';
    END IF;
    RETURN QUERY SELECT v_msg.id, false, v_msg.rev;
    RETURN;
  END IF;

  IF NOT v_open.o_can_post THEN
    RAISE EXCEPTION 'opendong_chat_read_only'
      USING ERRCODE = 'check_violation', CONSTRAINT = 'opendong_chat_read_only';
  END IF;

  IF p_reply_to IS NOT NULL THEN
    SELECT t.* INTO v_target FROM public.chat_messages t
      WHERE t.conversation_id = v_open.o_conversation AND t.id = p_reply_to;
    IF NOT FOUND OR EXISTS (SELECT 1 FROM public.chat_hidden h
        WHERE h.message_id = p_reply_to AND h.user_id = v_user) THEN
      RAISE EXCEPTION 'opendong_chat_not_found'
        USING ERRCODE = 'check_violation', CONSTRAINT = 'opendong_chat_not_found';
    END IF;
  END IF;

  -- Every mentioned account must be able to read now. A deleted account that sent a message
  -- here is sender_deleted, any other one that cannot read is invalid_mention.
  IF jsonb_array_length(v_mentions) > 0 THEN
    SELECT COALESCE(bool_or(NOT c.ok AND NOT c.former), false),
           COALESCE(bool_or(NOT c.ok AND c.former), false)
      INTO v_bad_input, v_bad_sender
      FROM (
        SELECT public.chat_user_can_read(p_kind, p_subject, u.id) AS ok,
          (COALESCE(n.deleted, false) AND EXISTS (SELECT 1 FROM public.chat_messages m
            WHERE m.conversation_id = v_open.o_conversation AND m.sender_user_id = u.id)) AS former
        FROM unnest(v_ids) AS u(id)
        LEFT JOIN LATERAL public.chat_user_name(u.id) n ON true) c;
    IF v_bad_input THEN
      RAISE EXCEPTION 'opendong_chat_mention'
        USING ERRCODE = 'check_violation', CONSTRAINT = 'opendong_chat_mention';
    END IF;
    IF v_bad_sender THEN
      RAISE EXCEPTION 'opendong_chat_sender_deleted'
        USING ERRCODE = 'check_violation', CONSTRAINT = 'opendong_chat_sender_deleted';
    END IF;
  END IF;

  IF p_reply_to IS NOT NULL THEN
    IF v_target.deleted_at IS NOT NULL THEN
      RAISE EXCEPTION 'opendong_chat_message_deleted'
        USING ERRCODE = 'check_violation', CONSTRAINT = 'opendong_chat_message_deleted';
    END IF;
    SELECT COALESCE(n.deleted, false) INTO v_sender_gone
      FROM public.chat_user_name(v_target.sender_user_id) n;
    IF COALESCE(v_sender_gone, false) THEN
      RAISE EXCEPTION 'opendong_chat_sender_deleted'
        USING ERRCODE = 'check_violation', CONSTRAINT = 'opendong_chat_sender_deleted';
    END IF;
  END IF;

  UPDATE public.chat_conversations c SET last_seq = c.last_seq + 1, rev = c.rev + 1
    WHERE c.id = v_open.o_conversation
    RETURNING c.last_seq, c.rev INTO v_seq, v_rev;
  v_id := gen_random_uuid();
  INSERT INTO public.chat_messages (id, conversation_id, group_id, seq, rev, sender_user_id,
      client_msg_id, body, reply_to_id)
    VALUES (v_id, v_open.o_conversation, public.app_current_group_id(), v_seq, v_rev, v_user,
      p_client_msg_id, p_body, p_reply_to);
  INSERT INTO public.chat_mentions (message_id, ord, user_id, start_cp, length_cp)
    SELECT v_id, (t.n - 1)::smallint, (t.e ->> 'user_id')::uuid, (t.e ->> 'start_cp')::integer,
      (t.e ->> 'length_cp')::integer
    FROM jsonb_array_elements(v_mentions) WITH ORDINALITY AS t(e, n);
  RETURN QUERY SELECT v_id, true, v_rev;
END $$
--@
CREATE FUNCTION public.chat_edit(p_kind text, p_subject uuid, p_message uuid, p_body text,
  p_mentions jsonb)
RETURNS TABLE (rev bigint, type text, message_id uuid)
LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
#variable_conflict use_column
DECLARE
  v_user uuid := public.app_current_user_id();
  v_mentions jsonb := COALESCE(p_mentions, '[]'::jsonb);
  v_ids uuid[];
  v_open record;
  v_msg public.chat_messages%ROWTYPE;
  v_bad_input boolean;
  v_bad_sender boolean;
  v_rev bigint;
BEGIN
  -- Every mentioned account is locked, not only the new ones: which are new is known only
  -- after the conversation lock, and the extra locks are harmless.
  v_ids := ARRAY(SELECT DISTINCT (e ->> 'user_id')::uuid FROM jsonb_array_elements(v_mentions) AS t(e));
  SELECT * INTO v_open FROM public.chat_open(p_kind, p_subject, 'refuse', v_ids);
  IF NOT v_open.o_can_post THEN
    RAISE EXCEPTION 'opendong_chat_read_only'
      USING ERRCODE = 'check_violation', CONSTRAINT = 'opendong_chat_read_only';
  END IF;
  SELECT m.* INTO v_msg FROM public.chat_messages m
    WHERE m.id = p_message AND m.conversation_id = v_open.o_conversation
    FOR NO KEY UPDATE;
  IF NOT FOUND OR EXISTS (SELECT 1 FROM public.chat_hidden h
      WHERE h.message_id = p_message AND h.user_id = v_user) THEN
    RAISE EXCEPTION 'opendong_chat_not_found'
      USING ERRCODE = 'check_violation', CONSTRAINT = 'opendong_chat_not_found';
  END IF;
  IF v_msg.sender_user_id <> v_user THEN
    RAISE EXCEPTION 'opendong_chat_not_editor'
      USING ERRCODE = 'check_violation', CONSTRAINT = 'opendong_chat_not_editor';
  END IF;
  IF v_msg.deleted_at IS NOT NULL THEN
    RAISE EXCEPTION 'opendong_chat_message_deleted'
      USING ERRCODE = 'check_violation', CONSTRAINT = 'opendong_chat_message_deleted';
  END IF;
  IF now() - v_msg.created_at > interval '48 hours' THEN
    RAISE EXCEPTION 'opendong_chat_edit_window'
      USING ERRCODE = 'check_violation', CONSTRAINT = 'opendong_chat_edit_window';
  END IF;
  IF v_msg.body IS NOT DISTINCT FROM p_body AND public.chat_mentions_equal(v_msg.id, v_mentions) THEN
    RETURN;
  END IF;

  -- A newly added mention must be able to read now. One the stored message already has may
  -- stay even if the account lost access.
  IF jsonb_array_length(v_mentions) > 0 THEN
    SELECT COALESCE(bool_or(NOT c.ok AND NOT c.former), false),
           COALESCE(bool_or(NOT c.ok AND c.former), false)
      INTO v_bad_input, v_bad_sender
      FROM (
        SELECT public.chat_user_can_read(p_kind, p_subject, u.id) AS ok,
          (COALESCE(n.deleted, false) AND EXISTS (SELECT 1 FROM public.chat_messages m
            WHERE m.conversation_id = v_open.o_conversation AND m.sender_user_id = u.id)) AS former
        FROM unnest(v_ids) AS u(id)
        LEFT JOIN LATERAL public.chat_user_name(u.id) n ON true
        WHERE NOT EXISTS (SELECT 1 FROM public.chat_mentions x
          WHERE x.message_id = v_msg.id AND x.user_id = u.id)) c;
    IF v_bad_input THEN
      RAISE EXCEPTION 'opendong_chat_mention'
        USING ERRCODE = 'check_violation', CONSTRAINT = 'opendong_chat_mention';
    END IF;
    IF v_bad_sender THEN
      RAISE EXCEPTION 'opendong_chat_sender_deleted'
        USING ERRCODE = 'check_violation', CONSTRAINT = 'opendong_chat_sender_deleted';
    END IF;
  END IF;

  UPDATE public.chat_conversations c SET rev = c.rev + 1
    WHERE c.id = v_open.o_conversation RETURNING c.rev INTO v_rev;
  UPDATE public.chat_messages m SET body = p_body, edited_at = now(), rev = v_rev
    WHERE m.id = v_msg.id;
  DELETE FROM public.chat_mentions x WHERE x.message_id = v_msg.id;
  INSERT INTO public.chat_mentions (message_id, ord, user_id, start_cp, length_cp)
    SELECT v_msg.id, (t.n - 1)::smallint, (t.e ->> 'user_id')::uuid, (t.e ->> 'start_cp')::integer,
      (t.e ->> 'length_cp')::integer
    FROM jsonb_array_elements(v_mentions) WITH ORDINALITY AS t(e, n);
  RETURN QUERY SELECT v_rev, 'message'::text, v_msg.id;
END $$
--@
-- Delete for everyone: the sender at any time, a moderator for any message, also in a read-only
-- conversation. The row stays as a tombstone. A pinned message is unpinned, which is a second
-- change. A repeat changes nothing.
CREATE FUNCTION public.chat_delete(p_kind text, p_subject uuid, p_message uuid)
RETURNS TABLE (rev bigint, type text, message_id uuid)
LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
#variable_conflict use_column
DECLARE
  v_user uuid := public.app_current_user_id();
  v_open record;
  v_msg public.chat_messages%ROWTYPE;
  v_by text;
  v_pinned uuid;
  v_rev bigint;
BEGIN
  SELECT * INTO v_open FROM public.chat_open(p_kind, p_subject, 'refuse', '{}'::uuid[]);
  SELECT m.* INTO v_msg FROM public.chat_messages m
    WHERE m.id = p_message AND m.conversation_id = v_open.o_conversation
    FOR NO KEY UPDATE;
  IF NOT FOUND THEN
    RAISE EXCEPTION 'opendong_chat_not_found'
      USING ERRCODE = 'check_violation', CONSTRAINT = 'opendong_chat_not_found';
  END IF;
  IF v_msg.sender_user_id = v_user THEN
    v_by := 'self';
  ELSIF v_open.o_can_moderate THEN
    v_by := 'moderator';
  ELSE
    RAISE EXCEPTION 'opendong_chat_not_moderator'
      USING ERRCODE = 'check_violation', CONSTRAINT = 'opendong_chat_not_moderator';
  END IF;
  IF v_msg.deleted_at IS NOT NULL THEN
    RETURN;
  END IF;

  UPDATE public.chat_conversations c SET rev = c.rev + 1
    WHERE c.id = v_open.o_conversation RETURNING c.rev INTO v_rev;
  UPDATE public.chat_messages m
    SET body = NULL, reply_to_id = NULL, edited_at = NULL, deleted_at = now(),
      deleted_by = v_by, rev = v_rev
    WHERE m.id = v_msg.id;
  DELETE FROM public.chat_mentions x WHERE x.message_id = v_msg.id;
  DELETE FROM public.chat_reactions x WHERE x.message_id = v_msg.id;
  RETURN QUERY SELECT v_rev, 'message'::text, v_msg.id;

  SELECT c.pinned_message_id INTO v_pinned FROM public.chat_conversations c
    WHERE c.id = v_open.o_conversation;
  IF v_pinned = v_msg.id THEN
    UPDATE public.chat_conversations c
      SET rev = c.rev + 1, pin_rev = c.rev + 1, pinned_message_id = NULL,
        pinned_by_user_id = NULL, pinned_at = NULL
      WHERE c.id = v_open.o_conversation RETURNING c.rev INTO v_rev;
    RETURN QUERY SELECT v_rev, 'pin'::text, v_msg.id;
  END IF;
END $$
--@
-- Delete for me. Hiding twice, or hiding a tombstone, changes nothing.
CREATE FUNCTION public.chat_hide(p_kind text, p_subject uuid, p_message uuid)
RETURNS TABLE (rev bigint, type text, message_id uuid)
LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
#variable_conflict use_column
DECLARE
  v_user uuid := public.app_current_user_id();
  v_open record;
  v_msg public.chat_messages%ROWTYPE;
  v_rev bigint;
BEGIN
  SELECT * INTO v_open FROM public.chat_open(p_kind, p_subject, 'refuse', '{}'::uuid[]);
  SELECT m.* INTO v_msg FROM public.chat_messages m
    WHERE m.id = p_message AND m.conversation_id = v_open.o_conversation
    FOR SHARE;
  IF NOT FOUND THEN
    RAISE EXCEPTION 'opendong_chat_not_found'
      USING ERRCODE = 'check_violation', CONSTRAINT = 'opendong_chat_not_found';
  END IF;
  IF v_msg.deleted_at IS NOT NULL OR EXISTS (SELECT 1 FROM public.chat_hidden h
      WHERE h.message_id = v_msg.id AND h.user_id = v_user) THEN
    RETURN;
  END IF;
  UPDATE public.chat_conversations c SET rev = c.rev + 1
    WHERE c.id = v_open.o_conversation RETURNING c.rev INTO v_rev;
  INSERT INTO public.chat_hidden (message_id, conversation_id, user_id, rev)
    VALUES (v_msg.id, v_open.o_conversation, v_user, v_rev);
  RETURN QUERY SELECT v_rev, 'hidden'::text, v_msg.id;
END $$
--@
-- Add (p_add) or remove one reaction of the caller. Present or absent: no change, except on a
-- tombstone. Removing stays allowed on the message of a deleted account.
CREATE FUNCTION public.chat_react(p_kind text, p_subject uuid, p_message uuid, p_reaction text,
  p_add boolean)
RETURNS TABLE (rev bigint, type text, message_id uuid)
LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
#variable_conflict use_column
DECLARE
  v_user uuid := public.app_current_user_id();
  v_open record;
  v_msg public.chat_messages%ROWTYPE;
  v_sender_gone boolean;
  v_rev bigint;
BEGIN
  SELECT * INTO v_open FROM public.chat_open(p_kind, p_subject, 'refuse', '{}'::uuid[]);
  IF NOT v_open.o_can_post THEN
    RAISE EXCEPTION 'opendong_chat_read_only'
      USING ERRCODE = 'check_violation', CONSTRAINT = 'opendong_chat_read_only';
  END IF;
  SELECT m.* INTO v_msg FROM public.chat_messages m
    WHERE m.id = p_message AND m.conversation_id = v_open.o_conversation
    FOR NO KEY UPDATE;
  IF NOT FOUND OR EXISTS (SELECT 1 FROM public.chat_hidden h
      WHERE h.message_id = p_message AND h.user_id = v_user) THEN
    RAISE EXCEPTION 'opendong_chat_not_found'
      USING ERRCODE = 'check_violation', CONSTRAINT = 'opendong_chat_not_found';
  END IF;
  IF v_msg.deleted_at IS NOT NULL THEN
    RAISE EXCEPTION 'opendong_chat_message_deleted'
      USING ERRCODE = 'check_violation', CONSTRAINT = 'opendong_chat_message_deleted';
  END IF;

  IF p_add THEN
    SELECT COALESCE(n.deleted, false) INTO v_sender_gone
      FROM public.chat_user_name(v_msg.sender_user_id) n;
    IF COALESCE(v_sender_gone, false) THEN
      RAISE EXCEPTION 'opendong_chat_sender_deleted'
        USING ERRCODE = 'check_violation', CONSTRAINT = 'opendong_chat_sender_deleted';
    END IF;
    IF EXISTS (SELECT 1 FROM public.chat_reactions x
        WHERE x.message_id = v_msg.id AND x.user_id = v_user AND x.reaction = p_reaction) THEN
      RETURN;
    END IF;
    IF (SELECT count(*) FROM public.chat_reactions x
        WHERE x.message_id = v_msg.id AND x.user_id = v_user) >= 3 THEN
      RAISE EXCEPTION 'opendong_chat_reaction_limit'
        USING ERRCODE = 'check_violation', CONSTRAINT = 'opendong_chat_reaction_limit';
    END IF;
    UPDATE public.chat_conversations c SET rev = c.rev + 1
      WHERE c.id = v_open.o_conversation RETURNING c.rev INTO v_rev;
    INSERT INTO public.chat_reactions (message_id, user_id, reaction)
      VALUES (v_msg.id, v_user, p_reaction);
  ELSE
    IF NOT EXISTS (SELECT 1 FROM public.chat_reactions x
        WHERE x.message_id = v_msg.id AND x.user_id = v_user AND x.reaction = p_reaction) THEN
      RETURN;
    END IF;
    UPDATE public.chat_conversations c SET rev = c.rev + 1
      WHERE c.id = v_open.o_conversation RETURNING c.rev INTO v_rev;
    DELETE FROM public.chat_reactions x
      WHERE x.message_id = v_msg.id AND x.user_id = v_user AND x.reaction = p_reaction;
  END IF;
  UPDATE public.chat_messages m SET rev = v_rev WHERE m.id = v_msg.id;
  RETURN QUERY SELECT v_rev, 'message'::text, v_msg.id;
END $$
--@
-- Pin a message (replacing the pin) or, with a NULL message, remove the pin. Moderators only.
CREATE FUNCTION public.chat_pin(p_kind text, p_subject uuid, p_message uuid)
RETURNS TABLE (rev bigint, type text, message_id uuid)
LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
#variable_conflict use_column
DECLARE
  v_user uuid := public.app_current_user_id();
  v_open record;
  v_msg public.chat_messages%ROWTYPE;
  v_pinned uuid;
  v_rev bigint;
BEGIN
  SELECT * INTO v_open FROM public.chat_open(p_kind, p_subject, 'refuse', '{}'::uuid[]);
  IF NOT v_open.o_can_post THEN
    RAISE EXCEPTION 'opendong_chat_read_only'
      USING ERRCODE = 'check_violation', CONSTRAINT = 'opendong_chat_read_only';
  END IF;
  IF p_message IS NOT NULL THEN
    SELECT m.* INTO v_msg FROM public.chat_messages m
      WHERE m.id = p_message AND m.conversation_id = v_open.o_conversation
      FOR SHARE;
    IF NOT FOUND OR EXISTS (SELECT 1 FROM public.chat_hidden h
        WHERE h.message_id = p_message AND h.user_id = v_user) THEN
      RAISE EXCEPTION 'opendong_chat_not_found'
        USING ERRCODE = 'check_violation', CONSTRAINT = 'opendong_chat_not_found';
    END IF;
  END IF;
  IF NOT v_open.o_can_moderate THEN
    RAISE EXCEPTION 'opendong_chat_not_moderator'
      USING ERRCODE = 'check_violation', CONSTRAINT = 'opendong_chat_not_moderator';
  END IF;
  SELECT c.pinned_message_id INTO v_pinned FROM public.chat_conversations c
    WHERE c.id = v_open.o_conversation;

  IF p_message IS NULL THEN
    IF v_pinned IS NULL THEN
      RETURN;
    END IF;
    UPDATE public.chat_conversations c
      SET rev = c.rev + 1, pin_rev = c.rev + 1, pinned_message_id = NULL,
        pinned_by_user_id = NULL, pinned_at = NULL
      WHERE c.id = v_open.o_conversation RETURNING c.rev INTO v_rev;
    RETURN QUERY SELECT v_rev, 'pin'::text, v_pinned;
    RETURN;
  END IF;

  IF v_msg.deleted_at IS NOT NULL THEN
    RAISE EXCEPTION 'opendong_chat_message_deleted'
      USING ERRCODE = 'check_violation', CONSTRAINT = 'opendong_chat_message_deleted';
  END IF;
  IF v_pinned = v_msg.id THEN
    RAISE EXCEPTION 'opendong_chat_already_pinned'
      USING ERRCODE = 'check_violation', CONSTRAINT = 'opendong_chat_already_pinned';
  END IF;
  UPDATE public.chat_conversations c
    SET rev = c.rev + 1, pin_rev = c.rev + 1, pinned_message_id = v_msg.id,
      pinned_by_user_id = v_user, pinned_at = now()
    WHERE c.id = v_open.o_conversation RETURNING c.rev INTO v_rev;
  RETURN QUERY SELECT v_rev, 'pin'::text, v_msg.id;
END $$
--@
-- Moves the caller's read position forward to min(p_seq, last_seq). It takes no rev: the
-- values only grow. True when the position grew. Before the first message it stores nothing.
CREATE FUNCTION public.chat_mark_read(p_kind text, p_subject uuid, p_seq bigint) RETURNS boolean
LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE
  v_user uuid := public.app_current_user_id();
  v_open record;
  v_last bigint;
  v_current bigint;
  v_position bigint;
BEGIN
  SELECT * INTO v_open FROM public.chat_open(p_kind, p_subject, 'empty', '{}'::uuid[]);
  IF v_open.o_conversation IS NULL THEN
    RETURN false;
  END IF;
  SELECT c.last_seq INTO v_last FROM public.chat_conversations c WHERE c.id = v_open.o_conversation;
  SELECT r.last_read_seq INTO v_current FROM public.chat_reads r
    WHERE r.conversation_id = v_open.o_conversation AND r.user_id = v_user;
  v_position := LEAST(GREATEST(COALESCE(p_seq, 0), 0), v_last);
  IF v_position <= COALESCE(v_current, 0) THEN
    RETURN false;
  END IF;
  INSERT INTO public.chat_reads (conversation_id, user_id, last_read_seq)
    VALUES (v_open.o_conversation, v_user, v_position)
    ON CONFLICT (conversation_id, user_id) DO UPDATE
      SET last_read_seq = GREATEST(chat_reads.last_read_seq, EXCLUDED.last_read_seq),
        updated_at = now()
      WHERE chat_reads.last_read_seq < EXCLUDED.last_read_seq;
  RETURN true;
END $$
