-- Chat module, tables (ADR-0010). Loaded by a migration of the host; statements are separated by
-- lines that hold only "--@". The tokens @OWNER@ and @APP@ are the schema owner role and the
-- application role. A released file is never edited: a change adds a new file.
--
-- Nothing here refers to users, groups or events: the host adds the foreign keys to them, the
-- kind check and the generated event_id column.
--
-- All tables belong to @OWNER@, have forced row level security with one policy for @OWNER@, and
-- no policy and no grant for @APP@. The application reaches them only through the SECURITY
-- DEFINER functions of the next files.
--@
CREATE TABLE public.chat_conversations (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  group_id uuid NOT NULL,
  kind text NOT NULL,
  subject_id uuid NOT NULL,
  rev bigint NOT NULL DEFAULT 0,
  last_seq bigint NOT NULL DEFAULT 0,
  pinned_message_id uuid,
  pinned_by_user_id uuid,
  pinned_at timestamptz,
  pin_rev bigint,
  created_at timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT chat_conversations_subject UNIQUE (group_id, kind, subject_id),
  CONSTRAINT chat_conversations_in_group UNIQUE (group_id, id),
  CONSTRAINT chat_conversations_counters CHECK (rev >= 0 AND last_seq >= 0),
  CONSTRAINT chat_conversations_pin_shape CHECK (
    (pinned_message_id IS NULL) = (pinned_at IS NULL)
    AND (pinned_message_id IS NOT NULL OR pinned_by_user_id IS NULL))
)
--@
CREATE INDEX chat_conversations_pinned_by ON public.chat_conversations (pinned_by_user_id)
--@
CREATE TABLE public.chat_messages (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  conversation_id uuid NOT NULL,
  group_id uuid NOT NULL,
  seq bigint NOT NULL,
  rev bigint NOT NULL,
  sender_user_id uuid NOT NULL,
  client_msg_id uuid NOT NULL,
  body text CONSTRAINT chat_messages_body_length CHECK (char_length(body) BETWEEN 1 AND 4000),
  reply_to_id uuid,
  created_at timestamptz NOT NULL DEFAULT now(),
  edited_at timestamptz,
  deleted_at timestamptz,
  deleted_by text CONSTRAINT chat_messages_deleted_by_value CHECK (deleted_by IN ('self', 'moderator')),
  CONSTRAINT chat_messages_conversation FOREIGN KEY (group_id, conversation_id)
    REFERENCES public.chat_conversations (group_id, id) ON DELETE CASCADE,
  CONSTRAINT chat_messages_tombstone CHECK ((deleted_at IS NULL) = (body IS NOT NULL)),
  CONSTRAINT chat_messages_deleted_by CHECK ((deleted_at IS NULL) = (deleted_by IS NULL)),
  CONSTRAINT chat_messages_in_conversation UNIQUE (conversation_id, id),
  CONSTRAINT chat_messages_seq UNIQUE (conversation_id, seq),
  CONSTRAINT chat_messages_rev UNIQUE (conversation_id, rev),
  CONSTRAINT chat_messages_client UNIQUE (conversation_id, sender_user_id, client_msg_id),
  CONSTRAINT chat_messages_reply FOREIGN KEY (conversation_id, reply_to_id)
    REFERENCES public.chat_messages (conversation_id, id)
)
--@
CREATE INDEX chat_messages_sender ON public.chat_messages (sender_user_id)
--@
-- The pin: deferred, so a conversation row can be written before or after the message row.
ALTER TABLE public.chat_conversations ADD CONSTRAINT chat_conversations_pin
  FOREIGN KEY (id, pinned_message_id) REFERENCES public.chat_messages (conversation_id, id)
  DEFERRABLE INITIALLY DEFERRED
--@
CREATE TABLE public.chat_mentions (
  message_id uuid NOT NULL REFERENCES public.chat_messages (id) ON DELETE CASCADE,
  ord smallint NOT NULL CONSTRAINT chat_mentions_ord CHECK (ord BETWEEN 0 AND 19),
  user_id uuid NOT NULL,
  start_cp integer NOT NULL CONSTRAINT chat_mentions_start CHECK (start_cp >= 0),
  length_cp integer NOT NULL CONSTRAINT chat_mentions_length CHECK (length_cp BETWEEN 2 AND 65),
  PRIMARY KEY (message_id, ord)
)
--@
CREATE INDEX chat_mentions_user ON public.chat_mentions (user_id)
--@
CREATE TABLE public.chat_reactions (
  message_id uuid NOT NULL REFERENCES public.chat_messages (id) ON DELETE CASCADE,
  user_id uuid NOT NULL,
  reaction text NOT NULL CONSTRAINT chat_reactions_key CHECK (reaction IN (
    'thumbs_up', 'thumbs_down', 'heart', 'joy', 'wow', 'sad', 'angry', 'party', 'pray',
    'clap', 'fire', 'check')),
  created_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (message_id, user_id, reaction)
)
--@
CREATE INDEX chat_reactions_user ON public.chat_reactions (user_id)
--@
CREATE TABLE public.chat_hidden (
  message_id uuid NOT NULL REFERENCES public.chat_messages (id) ON DELETE CASCADE,
  conversation_id uuid NOT NULL REFERENCES public.chat_conversations (id) ON DELETE CASCADE,
  user_id uuid NOT NULL,
  rev bigint NOT NULL,
  PRIMARY KEY (message_id, user_id),
  CONSTRAINT chat_hidden_rev UNIQUE (conversation_id, rev)
)
--@
CREATE INDEX chat_hidden_user ON public.chat_hidden (user_id)
--@
CREATE TABLE public.chat_reads (
  conversation_id uuid NOT NULL REFERENCES public.chat_conversations (id) ON DELETE CASCADE,
  user_id uuid NOT NULL,
  last_read_seq bigint NOT NULL DEFAULT 0 CONSTRAINT chat_reads_position CHECK (last_read_seq >= 0),
  updated_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (conversation_id, user_id)
)
--@
CREATE INDEX chat_reads_user ON public.chat_reads (user_id)
--@
-- One row per conversation in which the account sent, reacted, was mentioned or set the pin.
-- name is NULL where the account has no message row here.
CREATE TABLE public.chat_former_senders (
  conversation_id uuid NOT NULL REFERENCES public.chat_conversations (id) ON DELETE CASCADE,
  user_id uuid NOT NULL,
  name text CONSTRAINT chat_former_senders_name CHECK (char_length(name) BETWEEN 1 AND 64),
  rev bigint NOT NULL,
  PRIMARY KEY (conversation_id, user_id),
  CONSTRAINT chat_former_senders_rev UNIQUE (conversation_id, rev)
)
--@
ALTER TABLE public.chat_conversations ENABLE ROW LEVEL SECURITY
--@
ALTER TABLE public.chat_conversations FORCE ROW LEVEL SECURITY
--@
CREATE POLICY chat_conversations_owner ON public.chat_conversations TO @OWNER@ USING (true) WITH CHECK (true)
--@
ALTER TABLE public.chat_messages ENABLE ROW LEVEL SECURITY
--@
ALTER TABLE public.chat_messages FORCE ROW LEVEL SECURITY
--@
CREATE POLICY chat_messages_owner ON public.chat_messages TO @OWNER@ USING (true) WITH CHECK (true)
--@
ALTER TABLE public.chat_mentions ENABLE ROW LEVEL SECURITY
--@
ALTER TABLE public.chat_mentions FORCE ROW LEVEL SECURITY
--@
CREATE POLICY chat_mentions_owner ON public.chat_mentions TO @OWNER@ USING (true) WITH CHECK (true)
--@
ALTER TABLE public.chat_reactions ENABLE ROW LEVEL SECURITY
--@
ALTER TABLE public.chat_reactions FORCE ROW LEVEL SECURITY
--@
CREATE POLICY chat_reactions_owner ON public.chat_reactions TO @OWNER@ USING (true) WITH CHECK (true)
--@
ALTER TABLE public.chat_hidden ENABLE ROW LEVEL SECURITY
--@
ALTER TABLE public.chat_hidden FORCE ROW LEVEL SECURITY
--@
CREATE POLICY chat_hidden_owner ON public.chat_hidden TO @OWNER@ USING (true) WITH CHECK (true)
--@
ALTER TABLE public.chat_reads ENABLE ROW LEVEL SECURITY
--@
ALTER TABLE public.chat_reads FORCE ROW LEVEL SECURITY
--@
CREATE POLICY chat_reads_owner ON public.chat_reads TO @OWNER@ USING (true) WITH CHECK (true)
--@
ALTER TABLE public.chat_former_senders ENABLE ROW LEVEL SECURITY
--@
ALTER TABLE public.chat_former_senders FORCE ROW LEVEL SECURITY
--@
CREATE POLICY chat_former_senders_owner ON public.chat_former_senders TO @OWNER@ USING (true) WITH CHECK (true)
