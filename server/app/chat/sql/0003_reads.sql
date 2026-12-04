-- Chat module, the read functions the application may execute (ADR-0010). Statements are
-- separated by lines that hold only "--@".
--
-- All are STABLE definers. Each starts with chat_access: a caller who cannot read gets no rows,
-- also for a conversation of another group. The caller comes only from app_current_user_id()
-- and app_current_group_id(). The ones that return one answer from several tables (state,
-- history, changes) are one statement, so the parts agree with each other.
--@
CREATE FUNCTION public.chat_state(p_kind text, p_subject uuid)
RETURNS TABLE (rev bigint, last_seq bigint, my_read_seq bigint, others_read_seq bigint,
  unread bigint, can_post boolean, can_moderate boolean, read_only_reason text, pin jsonb)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
  SELECT COALESCE(c.rev, 0), COALESCE(c.last_seq, 0),
    COALESCE(mine.last_read_seq, 0), COALESCE(others.pos, 0), COALESCE(unr.n, 0),
    a.can_post, a.can_moderate, a.read_only_reason,
    public.chat_pin_json(public.app_current_user_id(), c.id)
  FROM public.chat_access(p_kind, p_subject) a
  LEFT JOIN public.chat_conversations c
    ON c.group_id = public.app_current_group_id() AND c.kind = p_kind AND c.subject_id = p_subject
  LEFT JOIN public.chat_reads mine
    ON mine.conversation_id = c.id AND mine.user_id = public.app_current_user_id()
  LEFT JOIN LATERAL (
    SELECT max(r.last_read_seq) AS pos FROM public.chat_reads r
    WHERE r.conversation_id = c.id AND r.user_id <> public.app_current_user_id()) others ON true
  LEFT JOIN LATERAL (
    SELECT count(*) AS n FROM public.chat_messages m
    WHERE m.conversation_id = c.id AND m.seq > COALESCE(mine.last_read_seq, 0)
      AND m.sender_user_id <> public.app_current_user_id() AND m.deleted_at IS NULL
      AND NOT EXISTS (SELECT 1 FROM public.chat_hidden h
        WHERE h.message_id = m.id AND h.user_id = public.app_current_user_id())) unr ON true
  WHERE a.can_read
$$
--@
-- The limit messages below before_seq (the newest without it), ascending by seq, without the
-- ones the caller hid. Tombstones are included.
CREATE FUNCTION public.chat_history(p_kind text, p_subject uuid, p_before_seq bigint, p_limit integer)
RETURNS TABLE (rev bigint, has_more boolean, messages jsonb)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
  WITH ok AS (
    SELECT 1 AS one FROM public.chat_access(p_kind, p_subject) a WHERE a.can_read),
  cv AS (
    SELECT c.id, c.rev FROM public.chat_conversations c
    WHERE c.group_id = public.app_current_group_id() AND c.kind = p_kind
      AND c.subject_id = p_subject),
  pg AS (
    SELECT m.id, m.seq FROM public.chat_messages m JOIN cv ON m.conversation_id = cv.id
    WHERE (p_before_seq IS NULL OR m.seq < p_before_seq)
      AND NOT EXISTS (SELECT 1 FROM public.chat_hidden h
        WHERE h.message_id = m.id AND h.user_id = public.app_current_user_id())
    ORDER BY m.seq DESC LIMIT LEAST(GREATEST(COALESCE(p_limit, 50), 1), 100) + 1),
  sh AS (
    SELECT pg.id, pg.seq FROM pg ORDER BY pg.seq DESC
    LIMIT LEAST(GREATEST(COALESCE(p_limit, 50), 1), 100))
  SELECT COALESCE((SELECT cv.rev FROM cv), 0),
    (SELECT count(*) FROM pg) > LEAST(GREATEST(COALESCE(p_limit, 50), 1), 100),
    COALESCE((SELECT jsonb_agg(public.chat_message_json(public.app_current_user_id(), sh.id)
      ORDER BY sh.seq) FROM sh), '[]'::jsonb)
  FROM ok
$$
--@
-- The current state of everything with a rev above p_after, ascending by rev, at most p_limit.
-- A message that changed five times is one item at its latest rev. The caller's own hides are
-- items; a message the caller hid is never a message item; nobody else's hides appear.
CREATE FUNCTION public.chat_changes(p_kind text, p_subject uuid, p_after bigint, p_limit integer)
RETURNS TABLE (rev bigint, next_rev bigint, has_more boolean, my_read_seq bigint,
  others_read_seq bigint, changes jsonb)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
  WITH ok AS (
    SELECT 1 AS one FROM public.chat_access(p_kind, p_subject) a WHERE a.can_read),
  cv AS (
    SELECT c.id, c.rev, c.pin_rev FROM public.chat_conversations c
    WHERE c.group_id = public.app_current_group_id() AND c.kind = p_kind
      AND c.subject_id = p_subject),
  raw AS (
    SELECT m.rev AS r, 'message'::text AS t, m.id AS ref, NULL::uuid AS uid
      FROM public.chat_messages m JOIN cv ON m.conversation_id = cv.id
      WHERE m.rev > p_after AND NOT EXISTS (SELECT 1 FROM public.chat_hidden h
        WHERE h.message_id = m.id AND h.user_id = public.app_current_user_id())
    UNION ALL
    SELECT h.rev, 'hidden', h.message_id, NULL::uuid
      FROM public.chat_hidden h JOIN cv ON h.conversation_id = cv.id
      WHERE h.user_id = public.app_current_user_id() AND h.rev > p_after
    UNION ALL
    SELECT cv.pin_rev, 'pin', NULL::uuid, NULL::uuid FROM cv WHERE cv.pin_rev > p_after
    UNION ALL
    SELECT f.rev, 'sender_deleted', NULL::uuid, f.user_id
      FROM public.chat_former_senders f JOIN cv ON f.conversation_id = cv.id
      WHERE f.rev > p_after),
  pg AS (
    SELECT raw.r, raw.t, raw.ref, raw.uid FROM raw
    ORDER BY raw.r LIMIT LEAST(GREATEST(COALESCE(p_limit, 100), 1), 200) + 1),
  sh AS (
    SELECT pg.r, pg.t, pg.ref, pg.uid FROM pg ORDER BY pg.r
    LIMIT LEAST(GREATEST(COALESCE(p_limit, 100), 1), 200)),
  head AS (
    SELECT COALESCE((SELECT cv.rev FROM cv), 0) AS rev,
      (SELECT count(*) FROM pg) > LEAST(GREATEST(COALESCE(p_limit, 100), 1), 200) AS more)
  SELECT head.rev,
    CASE WHEN head.more THEN (SELECT max(sh.r) FROM sh) ELSE head.rev END,
    head.more,
    COALESCE((SELECT r.last_read_seq FROM public.chat_reads r JOIN cv ON r.conversation_id = cv.id
      WHERE r.user_id = public.app_current_user_id()), 0),
    COALESCE((SELECT max(r.last_read_seq) FROM public.chat_reads r JOIN cv ON r.conversation_id = cv.id
      WHERE r.user_id <> public.app_current_user_id()), 0),
    COALESCE((SELECT jsonb_agg(CASE sh.t
        WHEN 'message' THEN jsonb_build_object('type', 'message', 'rev', sh.r,
          'message', public.chat_message_json(public.app_current_user_id(), sh.ref))
        WHEN 'hidden' THEN jsonb_build_object('type', 'hidden', 'rev', sh.r,
          'message_id', sh.ref,
          'seq', (SELECT m.seq FROM public.chat_messages m WHERE m.id = sh.ref))
        WHEN 'pin' THEN jsonb_build_object('type', 'pin', 'rev', sh.r,
          'pin', public.chat_pin_json(public.app_current_user_id(), (SELECT cv.id FROM cv)))
        ELSE jsonb_build_object('type', 'sender_deleted', 'rev', sh.r, 'user_id', sh.uid,
          'name', (SELECT f.name FROM public.chat_former_senders f JOIN cv ON f.conversation_id = cv.id
            WHERE f.user_id = sh.uid))
      END ORDER BY sh.r) FROM sh), '[]'::jsonb)
  FROM ok CROSS JOIN head
$$
--@
-- One message by id, for the answer of a write. It does not filter the caller's hides: a
-- message that was hidden and then deleted still answers with its tombstone.
CREATE FUNCTION public.chat_message(p_kind text, p_subject uuid, p_message uuid)
RETURNS TABLE (message jsonb)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
  SELECT public.chat_message_json(public.app_current_user_id(), m.id)
  FROM public.chat_access(p_kind, p_subject) a
  JOIN public.chat_conversations c
    ON c.group_id = public.app_current_group_id() AND c.kind = p_kind AND c.subject_id = p_subject
  JOIN public.chat_messages m ON m.conversation_id = c.id AND m.id = p_message
  WHERE a.can_read
$$
--@
CREATE FUNCTION public.chat_members(p_kind text, p_subject uuid)
RETURNS TABLE (user_id uuid, name text, can_post boolean)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
  SELECT aud.user_id, COALESCE(n.name, ''), aud.can_post
  FROM public.chat_access(p_kind, p_subject) a
  CROSS JOIN LATERAL public.chat_audience(p_kind, p_subject) aud
  LEFT JOIN LATERAL public.chat_user_name(aud.user_id) n ON true
  WHERE a.can_read
  ORDER BY aud.user_id
$$
--@
-- The conversations of the current group that have a row and that the caller can read, newest
-- message first, at most 100. chat_access is applied per row.
CREATE FUNCTION public.chat_summaries()
RETURNS TABLE (kind text, subject_id uuid, rev bigint, last_seq bigint, unread bigint,
  last_message jsonb)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
  SELECT q.kind, q.subject_id, q.rev, q.last_seq,
    (SELECT count(*) FROM public.chat_messages m
      WHERE m.conversation_id = q.id
        AND m.seq > COALESCE((SELECT r.last_read_seq FROM public.chat_reads r
          WHERE r.conversation_id = q.id AND r.user_id = public.app_current_user_id()), 0)
        AND m.sender_user_id <> public.app_current_user_id() AND m.deleted_at IS NULL
        AND NOT EXISTS (SELECT 1 FROM public.chat_hidden h
          WHERE h.message_id = m.id AND h.user_id = public.app_current_user_id())),
    (SELECT public.chat_message_json(public.app_current_user_id(), m.id)
      FROM public.chat_messages m
      WHERE m.conversation_id = q.id
        AND NOT EXISTS (SELECT 1 FROM public.chat_hidden h
          WHERE h.message_id = m.id AND h.user_id = public.app_current_user_id())
      ORDER BY m.seq DESC LIMIT 1)
  FROM (
    SELECT c.id, c.kind, c.subject_id, c.rev, c.last_seq,
      (SELECT max(m.created_at) FROM public.chat_messages m WHERE m.conversation_id = c.id) AS last_at
    FROM public.chat_conversations c
    WHERE c.group_id = public.app_current_group_id()
      AND public.app_current_user_id() IS NOT NULL) q
  CROSS JOIN LATERAL public.chat_access(q.kind, q.subject_id) a
  WHERE a.can_read
  ORDER BY q.last_at DESC NULLS LAST, q.id
  LIMIT 100
$$
--@
-- What the gateway needs to publish one change after its transaction committed: the current
-- state of the item (without a rev: the caller has the rev of the write), and who gets it.
-- p_type is message, hidden, pin or read. The item is built for no viewer, so nothing is
-- hidden in it; hidden_for lists the users who must not receive it. private_to is the one user
-- who may receive a hidden item. For read, reads is the position of every audience member
-- (0 if none) and top_reads the two highest positions of all users with their users.
CREATE FUNCTION public.chat_publish_view(p_kind text, p_subject uuid, p_type text, p_message uuid)
RETURNS TABLE (item jsonb, audience uuid[], hidden_for uuid[], private_to uuid, reads jsonb,
  top_reads jsonb)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
  SELECT
    CASE p_type
      WHEN 'message' THEN jsonb_build_object('type', 'message',
        'message', public.chat_message_json(NULL::uuid, p_message))
      WHEN 'hidden' THEN jsonb_build_object('type', 'hidden', 'message_id', p_message,
        'seq', (SELECT m.seq FROM public.chat_messages m WHERE m.id = p_message))
      WHEN 'pin' THEN jsonb_build_object('type', 'pin',
        'pin', public.chat_pin_json(NULL::uuid, c.id))
    END,
    aud.ids,
    CASE p_type
      WHEN 'message' THEN ARRAY(SELECT h.user_id FROM public.chat_hidden h
        WHERE h.message_id = p_message ORDER BY h.user_id)
      WHEN 'pin' THEN ARRAY(SELECT h.user_id FROM public.chat_hidden h
        JOIN public.chat_conversations cc ON cc.id = c.id AND h.message_id = cc.pinned_message_id
        ORDER BY h.user_id)
      ELSE '{}'::uuid[]
    END,
    CASE p_type WHEN 'hidden' THEN public.app_current_user_id() END,
    CASE p_type WHEN 'read' THEN (
      SELECT COALESCE(jsonb_object_agg(x.user_id::text, COALESCE(r.last_read_seq, 0)), '{}'::jsonb)
      FROM public.chat_audience(p_kind, p_subject) x
      LEFT JOIN public.chat_reads r ON r.conversation_id = c.id AND r.user_id = x.user_id) END,
    CASE p_type WHEN 'read' THEN (
      SELECT COALESCE(jsonb_agg(jsonb_build_object('user_id', t.user_id, 'pos', t.last_read_seq)
        ORDER BY t.last_read_seq DESC, t.user_id), '[]'::jsonb)
      FROM (SELECT r.user_id, r.last_read_seq FROM public.chat_reads r
        WHERE r.conversation_id = c.id ORDER BY r.last_read_seq DESC, r.user_id LIMIT 2) t) END
  FROM public.chat_access(p_kind, p_subject) a
  JOIN public.chat_conversations c
    ON c.group_id = public.app_current_group_id() AND c.kind = p_kind AND c.subject_id = p_subject
  CROSS JOIN LATERAL (
    SELECT COALESCE(array_agg(x.user_id ORDER BY x.user_id), '{}'::uuid[]) AS ids
    FROM public.chat_audience(p_kind, p_subject) x) aud
  WHERE a.can_read AND p_type IN ('message', 'hidden', 'pin', 'read')
    AND (p_type NOT IN ('message', 'hidden') OR EXISTS (SELECT 1 FROM public.chat_messages m
      WHERE m.id = p_message AND m.conversation_id = c.id))
$$
--@
-- The caller's own messages, also from groups that the caller has left. It needs no group and
-- reads nobody else's.
CREATE FUNCTION public.chat_export()
RETURNS TABLE (group_id uuid, kind text, subject_id uuid, body text, created_at timestamptz,
  edited_at timestamptz, deleted_at timestamptz)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
  SELECT c.group_id, c.kind, c.subject_id, m.body, m.created_at, m.edited_at, m.deleted_at
  FROM public.chat_messages m
  JOIN public.chat_conversations c ON c.id = m.conversation_id
  WHERE m.sender_user_id = public.app_current_user_id()
  ORDER BY m.created_at, m.id
$$
