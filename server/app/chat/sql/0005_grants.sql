-- Chat module, privileges (ADR-0010). Statements are separated by lines that hold only "--@".
--
-- Every function of the module is revoked from PUBLIC. Only the functions the application
-- calls are granted to the application role; the helpers (chat_ts, chat_sender_json,
-- chat_reply_json, chat_message_json, chat_pin_json, chat_mentions_equal, chat_open) are
-- reached only through them. Nothing is granted on a table.
--@
REVOKE ALL ON FUNCTION public.chat_ts(timestamptz) FROM PUBLIC
--@
REVOKE ALL ON FUNCTION public.chat_sender_json(uuid, uuid) FROM PUBLIC
--@
REVOKE ALL ON FUNCTION public.chat_reply_json(uuid, uuid, uuid) FROM PUBLIC
--@
REVOKE ALL ON FUNCTION public.chat_message_json(uuid, uuid) FROM PUBLIC
--@
REVOKE ALL ON FUNCTION public.chat_pin_json(uuid, uuid) FROM PUBLIC
--@
REVOKE ALL ON FUNCTION public.chat_mentions_equal(uuid, jsonb) FROM PUBLIC
--@
REVOKE ALL ON FUNCTION public.chat_open(text, uuid, text, uuid[]) FROM PUBLIC
--@
REVOKE ALL ON FUNCTION public.chat_state(text, uuid) FROM PUBLIC
--@
REVOKE ALL ON FUNCTION public.chat_history(text, uuid, bigint, integer) FROM PUBLIC
--@
REVOKE ALL ON FUNCTION public.chat_changes(text, uuid, bigint, integer) FROM PUBLIC
--@
REVOKE ALL ON FUNCTION public.chat_message(text, uuid, uuid) FROM PUBLIC
--@
REVOKE ALL ON FUNCTION public.chat_members(text, uuid) FROM PUBLIC
--@
REVOKE ALL ON FUNCTION public.chat_summaries() FROM PUBLIC
--@
REVOKE ALL ON FUNCTION public.chat_publish_view(text, uuid, text, uuid) FROM PUBLIC
--@
REVOKE ALL ON FUNCTION public.chat_export() FROM PUBLIC
--@
REVOKE ALL ON FUNCTION public.chat_send(text, uuid, uuid, text, uuid, jsonb) FROM PUBLIC
--@
REVOKE ALL ON FUNCTION public.chat_edit(text, uuid, uuid, text, jsonb) FROM PUBLIC
--@
REVOKE ALL ON FUNCTION public.chat_delete(text, uuid, uuid) FROM PUBLIC
--@
REVOKE ALL ON FUNCTION public.chat_hide(text, uuid, uuid) FROM PUBLIC
--@
REVOKE ALL ON FUNCTION public.chat_react(text, uuid, uuid, text, boolean) FROM PUBLIC
--@
REVOKE ALL ON FUNCTION public.chat_pin(text, uuid, uuid) FROM PUBLIC
--@
REVOKE ALL ON FUNCTION public.chat_mark_read(text, uuid, bigint) FROM PUBLIC
--@
GRANT EXECUTE ON FUNCTION public.chat_state(text, uuid) TO @APP@
--@
GRANT EXECUTE ON FUNCTION public.chat_history(text, uuid, bigint, integer) TO @APP@
--@
GRANT EXECUTE ON FUNCTION public.chat_changes(text, uuid, bigint, integer) TO @APP@
--@
GRANT EXECUTE ON FUNCTION public.chat_message(text, uuid, uuid) TO @APP@
--@
GRANT EXECUTE ON FUNCTION public.chat_members(text, uuid) TO @APP@
--@
GRANT EXECUTE ON FUNCTION public.chat_summaries() TO @APP@
--@
GRANT EXECUTE ON FUNCTION public.chat_publish_view(text, uuid, text, uuid) TO @APP@
--@
GRANT EXECUTE ON FUNCTION public.chat_export() TO @APP@
--@
GRANT EXECUTE ON FUNCTION public.chat_send(text, uuid, uuid, text, uuid, jsonb) TO @APP@
--@
GRANT EXECUTE ON FUNCTION public.chat_edit(text, uuid, uuid, text, jsonb) TO @APP@
--@
GRANT EXECUTE ON FUNCTION public.chat_delete(text, uuid, uuid) TO @APP@
--@
GRANT EXECUTE ON FUNCTION public.chat_hide(text, uuid, uuid) TO @APP@
--@
GRANT EXECUTE ON FUNCTION public.chat_react(text, uuid, uuid, text, boolean) TO @APP@
--@
GRANT EXECUTE ON FUNCTION public.chat_pin(text, uuid, uuid) TO @APP@
--@
GRANT EXECUTE ON FUNCTION public.chat_mark_read(text, uuid, bigint) TO @APP@
